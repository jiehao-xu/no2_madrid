"""Contratos HTTP, seguridad y repositorios reales sin red ni reentrenamiento."""

from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from fastapi.testclient import TestClient
import pandas as pd
from pydantic import ValidationError

from no2_madrid.api.config import Settings
from no2_madrid.api.dependencies import get_forecast_repository, get_observation_repository, get_now
from no2_madrid.api.main import create_app
from no2_madrid.api.repositories.memory import InMemoryForecastRepository, InMemoryObservationRepository
from no2_madrid.api.schemas.forecast import ForecastRecord
from no2_madrid.api.schemas.observations import Observation
from no2_madrid.modeling.ledger import record_forecast
from no2_madrid.processing.schemas import AIR_QUALITY_COLUMNS


NOW = datetime(2026, 12, 6, 17, 20, tzinfo=timezone.utc)


def forecast_fixture(origin=None):
    origin = origin or NOW.replace(minute=0)
    values = dict(forecast_id=hashlib.sha256(origin.isoformat().encode()).hexdigest(),
                  issued_at=origin+timedelta(minutes=16), origin_timestamp=origin,
                  target_timestamp=origin+timedelta(hours=24), horizon_hours=24, availability_delay_hours=1,
                  model_version="a"*64, model_name="xgboost", prediction=23.3, persistence=11.2,
                  predictor_count=61, latest_observation_timestamp=origin-timedelta(hours=1), input_sha256="b"*64,
                  quality=dict(no2_history_fraction=.99, no2_coverage=.92, no2_valid_stations=22,
                               weather_missing_fraction=0., missing_predictors=0, required_history_hours=169))
    return ForecastRecord.model_validate(values)


class APITests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.settings = Settings(_env_file=None, environment="test", processed_dir=self.root)
        self.record = forecast_fixture()
        self.forecasts = InMemoryForecastRepository([self.record])
        self.observations = InMemoryObservationRepository([
            Observation(timestamp=NOW.replace(hour=14, minute=0), no2_mean=10., no2_coverage=1., no2_valid_stations=24),
            Observation(timestamp=NOW.replace(hour=15, minute=0), no2_mean=None, no2_coverage=0., no2_valid_stations=0),
            Observation(timestamp=NOW.replace(hour=16, minute=0), no2_mean=12., no2_coverage=.92, no2_valid_stations=22),
            Observation(timestamp=NOW.replace(hour=17, minute=0), no2_mean=999., no2_coverage=1.)])
        self.app = create_app(self.settings)
        self.app.dependency_overrides[get_forecast_repository] = lambda: self.forecasts
        self.app.dependency_overrides[get_observation_repository] = lambda: self.observations
        self.app.dependency_overrides[get_now] = lambda: NOW
        self.client = TestClient(self.app, raise_server_exceptions=False)
        self.addCleanup(self.client.close)

    def test_latest_is_one_real_24h_prediction_and_has_timezone(self):
        response = self.client.get("/forecast")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["prediction"], self.record.prediction)
        self.assertEqual(data["horizon_hours"], 24)
        self.assertEqual(data["predictor_count"], 61)
        self.assertEqual(datetime.fromisoformat(data["target_timestamp"])-datetime.fromisoformat(data["origin_timestamp"]), timedelta(hours=24))
        self.assertTrue(data["target_madrid"].endswith("+01:00"))
        self.assertFalse(data["is_stale"])
        self.assertNotIn("predictions", data)
        self.assertEqual(self.client.get("/forecast?hours=24").status_code, 200)

    def test_rejects_untrained_horizons_and_naive_dates(self):
        for path in ["/forecast?hours=1", "/forecast/history?start=2026-12-01T00:00:00", "/observations?limit=1001"]:
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 422)
                self.assertEqual(response.json()["code"], "validation_error")

    def test_history_paginates_and_filters_by_target(self):
        previous = forecast_fixture(self.record.origin_timestamp-timedelta(hours=1))
        self.forecasts = InMemoryForecastRepository([previous, self.record])
        page = self.client.get("/forecast/history?limit=1&offset=1").json()
        self.assertEqual(page["total"], 2)
        self.assertEqual(len(page["items"]), 1)
        self.assertEqual(page["items"][0]["forecast_id"], previous.forecast_id)
        filtered = self.client.get("/forecast/history", params={"start": self.record.target_timestamp.isoformat()}).json()
        self.assertEqual(filtered["total"], 1)

    def test_by_id_and_missing_forecast(self):
        self.assertEqual(self.client.get("/forecast/"+self.record.forecast_id).json()["prediction"], 23.3)
        self.assertEqual(self.client.get("/forecast/"+"0"*64).status_code, 404)
        self.forecasts = InMemoryForecastRepository()
        self.assertEqual(self.client.get("/forecast/latest").status_code, 404)

    def test_future_issue_is_not_exposed(self):
        self.forecasts = InMemoryForecastRepository([forecast_fixture(self.record.origin_timestamp+timedelta(hours=1))])
        self.assertEqual(self.client.get("/forecast/latest").status_code, 404)

    def test_observations_exclude_hours_after_availability_cutoff(self):
        latest = self.client.get("/observations/latest").json()
        self.assertEqual(latest["no2_mean"], 12.)
        response = self.client.get("/observations").json()
        self.assertEqual(response["total"], 3)
        self.assertIsNone(response["items"][1]["no2_mean"])
        self.assertNotIn(999., [item["no2_mean"] for item in response["items"]])

    def test_invalid_or_too_large_time_ranges(self):
        for path in ["/observations?start=2026-01-01T00:00:00Z&end=2026-12-01T00:00:00Z",
                     "/observations?start=2026-12-07T00:00:00Z&end=2026-12-01T00:00:00Z",
                     "/forecast/history?start=2026-12-07T00:00:00Z&end=2026-12-01T00:00:00Z"]:
            response = self.client.get(path)
            self.assertEqual(response.status_code, 422)
            self.assertEqual(response.json()["code"], "invalid_time_range")

    def test_health_readiness_and_stale_forecasts(self):
        self.assertEqual(self.client.get("/health").status_code, 200)
        self.assertEqual(self.client.get("/health/ready").status_code, 200)
        self.forecasts = InMemoryForecastRepository([forecast_fixture(self.record.origin_timestamp-timedelta(hours=25))])
        self.assertTrue(self.client.get("/forecast").json()["is_stale"])
        self.assertEqual(self.client.get("/health/ready").status_code, 503)
        self.assertEqual(self.client.get("/health").status_code, 200)

    def test_api_key_protects_data_but_not_liveness(self):
        self.settings.public_access = False
        self.settings.api_key = Settings(_env_file=None, api_key="test-key").api_key
        for path in ["/forecast", "/observations", "/pipeline/status"]:
            self.assertEqual(self.client.get(path).status_code, 401)
            self.assertEqual(self.client.get(path, headers={"X-API-Key": "wrong"}).status_code, 401)
        self.assertEqual(self.client.get("/forecast", headers={"X-API-Key": "test-key"}).status_code, 200)
        self.assertEqual(self.client.get("/health").status_code, 200)

    def test_errors_have_request_id_and_no_internal_paths(self):
        class BrokenRepository:
            def get_latest(self, now):
                raise RuntimeError("private/path/database-password")
        self.forecasts = BrokenRepository()
        response = self.client.get("/forecast")
        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.json()["code"], "internal_error")
        self.assertNotIn("password", response.text)
        self.assertEqual(response.headers["x-request-id"], response.json()["request_id"])

    def test_headers_and_unknown_route(self):
        response = self.client.get("/forecast")
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(response.headers["x-content-type-options"], "nosniff")
        self.assertEqual(len(response.headers["x-request-id"]), 32)
        missing = self.client.get("/not-a-route")
        self.assertEqual(missing.status_code, 404)
        self.assertIn("request_id", missing.json())

    def test_openapi_documents_security_and_responses(self):
        self.settings.public_access = False
        document = self.client.get("/openapi.json").json()
        self.assertEqual(document["paths"]["/forecast"]["get"]["security"], [{"APIKeyHeader": []}])
        self.assertIn("ForecastResponse", document["components"]["schemas"])

    def test_public_access_ignores_old_render_api_key(self):
        self.settings.api_key = Settings(_env_file=None, api_key="old-render-key").api_key
        self.assertEqual(self.client.get("/forecast").status_code, 200)
        self.assertEqual(self.client.get("/observations").status_code, 200)
        self.assertNotEqual(self.client.get("/pipeline/status").status_code, 401)
        document = self.client.get("/openapi.json").json()
        self.assertNotIn("security", document["paths"]["/forecast"]["get"])

    def test_cors_and_host_validation(self):
        settings = Settings(_env_file=None, cors_origins=["https://dashboard.example.test"])
        with TestClient(create_app(settings)) as client:
            allowed = client.options("/forecast", headers={"Origin": "https://dashboard.example.test",
                                                          "Access-Control-Request-Method": "GET", "Access-Control-Request-Headers": "X-API-Key"})
            self.assertEqual(allowed.status_code, 200)
            self.assertEqual(allowed.headers["access-control-allow-origin"], "https://dashboard.example.test")
            self.assertEqual(client.get("/health", headers={"host": "untrusted.example.test"}).status_code, 400)

    def test_logs_do_not_include_key_or_query_values(self):
        with self.assertLogs("no2_madrid.api", level="INFO") as logged:
            self.client.get("/forecast", params={"secret": "query-value-private"}, headers={"X-API-Key": "header-value-private"})
        messages = " ".join(logged.output)
        self.assertNotIn("query-value-private", messages)
        self.assertNotIn("header-value-private", messages)
        self.assertIn("request_id=", messages)

    def test_pipeline_status_sanitizes_internal_details(self):
        path = self.root / "predictions/latest_cycle.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"status": "issued", "monitoring": {"checked_at": NOW.isoformat()},
                                    "forecast": self.record.model_dump(mode="json"),
                                    "processing": {"changed_periods": {"air_quality": 1}, "integrated_hours": 1, "path": "private/data"}}))
        response = self.client.get("/pipeline/status")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["integrated_hours"], 1)
        self.assertNotIn("private/data", response.text)

    def test_missing_storage_returns_503_without_creating_database(self):
        self.app.dependency_overrides.pop(get_forecast_repository)
        response = self.client.get("/forecast")
        self.assertEqual(response.status_code, 503)
        self.assertFalse(self.settings.ledger_path.exists())

    def test_real_sqlite_repository_serves_stored_prediction_without_modification(self):
        record = self.record.model_dump(mode="json")
        record.pop("forecast_id")
        saved, _ = record_forecast(self.settings.ledger_path, record)
        self.app.dependency_overrides.pop(get_forecast_repository)
        before = self.settings.ledger_path.read_bytes()
        response = self.client.get("/forecast")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["forecast_id"], saved["forecast_id"])
        self.assertEqual(response.json()["prediction"], saved["prediction"])
        self.assertEqual(self.settings.ledger_path.read_bytes(), before)
        page = self.client.get("/forecast/history", params={"start": saved["target_timestamp"], "end": saved["target_timestamp"]})
        self.assertEqual(page.json()["total"], 1)

    def test_real_partitioned_observations_serialize_nans_as_null(self):
        path = self.settings.observations_path / "2026-12.parquet"
        path.parent.mkdir(parents=True)
        frame = pd.DataFrame([{name: None for name in AIR_QUALITY_COLUMNS} for _ in range(2)])
        frame["timestamp"] = pd.to_datetime(["2026-12-06T15:00Z", "2026-12-06T16:00Z"])
        frame["no2_mean"] = [float("nan"), 12.]
        frame["no2_coverage"] = [0., .92]
        frame["no2_valid_stations"] = [0, 22]
        frame.to_parquet(path, index=False)
        self.app.dependency_overrides.pop(get_observation_repository)
        self.assertEqual(self.client.get("/observations/latest").json()["no2_mean"], 12.)
        response = self.client.get("/observations")
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.json()["items"][1]["no2_mean"])

    def test_corrupt_database_returns_unavailable(self):
        self.settings.ledger_path.parent.mkdir(parents=True)
        self.settings.ledger_path.write_bytes(b"not a SQLite database")
        self.app.dependency_overrides.pop(get_forecast_repository)
        self.assertEqual(self.client.get("/forecast").status_code, 503)


class SettingsTests(unittest.TestCase):
    def test_production_public_access_needs_no_panel_key(self):
        settings = Settings(_env_file=None, environment="production")
        self.assertTrue(settings.public_access)

    def test_production_requires_secret_and_explicit_hosts(self):
        with self.assertRaises(ValidationError):
            Settings(_env_file=None, environment="production", public_access=False)
        with self.assertRaises(ValidationError):
            Settings(_env_file=None, environment="production", api_key="x"*32, allowed_hosts=["*"])
        configured = Settings(_env_file=None, environment="production", api_key="x"*32)
        self.assertNotIn("x"*32, repr(configured))


if __name__ == "__main__":
    unittest.main()
