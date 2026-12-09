"""Escenarios causales con modelo real pequeño y archivos/ledger inmutables."""

import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
import pandas as pd
import pytest

from no2_madrid.api.config import Settings
from no2_madrid.api.dependencies import get_now
from no2_madrid.api.main import create_app
from no2_madrid.features.engineering import build_features
from no2_madrid.modeling.models import get_model
from no2_madrid.modeling.predict import save_model, make_forecast
from no2_madrid.processing.incremental import replace_hours
from test_realtime import live_fixture


@pytest.mark.integration
class SimulationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.now, self.history, self.calendar = live_fixture()
        columns = ["no2_lag_1", "no2_lag_168", "no2_change_168", "no2_rolling_mean_168",
                   "temperature_mean_lag_1", "wind_speed_mean_lag_1", "target_hour_sin",
                   "target_is_holiday", "target_is_working_day"]
        features = build_features(self.history, calendar=self.calendar).dropna(subset=columns)
        model = get_model("ridge").fit(features[columns], 10 + features.no2_lag_1*.5)
        model.training_metadata_ = {"model_name": "fixture", "horizon_hours": 24, "availability_delay_hours": 1}
        path = self.root/"models/final_24h.joblib"
        save_model(model, path)
        self.calendar_path = self.root/"calendar/calendar.parquet"
        self.calendar_path.parent.mkdir()
        self.calendar.to_parquet(self.calendar_path, index=False)
        self.observations = self.root/"integrated/operational"
        replace_hours(self.observations, self.history, self.history.timestamp)
        self.ledger = self.root/"predictions/forecasts.sqlite"
        with patch("no2_madrid.modeling.explain.save_explanation"):
            self.forecast = make_forecast(self.history, self.calendar, path, self.ledger, now=self.now)
        settings = Settings(_env_file=None, environment="test", processed_dir=self.root)
        self.app = create_app(settings)
        self.app.dependency_overrides[get_now] = lambda: self.now.to_pydatetime()
        self.client = TestClient(self.app, raise_server_exceptions=False)
        self.addCleanup(self.client.close)

    def context(self):
        response = self.client.get("/simulation/context")
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def predict(self, values, context=None):
        context = context or self.context()
        return self.client.post("/simulation/predict", json={
            "reference_forecast_id": context["reference_forecast_id"],
            "reference_input_sha256": context["reference_input_sha256"], "values": values})

    def test_unchanged_scenario_matches_model_and_has_explicit_dates(self):
        context = self.context()
        response = self.predict({}, context)
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertEqual(data["kind"], "simulation")
        self.assertAlmostEqual(data["prediction"], self.forecast["prediction"])
        self.assertEqual(data["difference_from_baseline"], 0)
        self.assertEqual(data["modified_fields"], [])
        self.assertEqual(pd.Timestamp(data["target_timestamp"])-pd.Timestamp(data["origin_timestamp"]), pd.Timedelta(hours=24))
        self.assertEqual(pd.Timestamp(data["observation_timestamp"]), self.now.floor("h")-pd.Timedelta(hours=1))

    def test_overrides_change_prediction_without_modifying_data_or_forecast(self):
        originals = {path: hashlib.sha256(path.read_bytes()).hexdigest()
                     for path in self.root.rglob("*") if path.is_file()}
        context = self.context()
        value = context["inputs"]["no2_mean"] + 20
        response = self.predict({"no2_mean": value}, context)
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertNotAlmostEqual(data["prediction"], data["baseline_prediction"], places=2)
        self.assertEqual(data["modified_fields"], ["no2_mean"])
        self.assertEqual(data["inputs"]["no2_mean"], value)
        for path, digest in originals.items():
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), digest, str(path))
        self.assertEqual(self.client.get("/forecast").json()["prediction"], self.forecast["prediction"])

    def test_ranges_unknown_fields_and_nonfinite_values_are_rejected(self):
        context = self.context()
        for values in [{"no2_mean": -1}, {"temperature_mean": 100}, {"wind_speed_mean": -1},
                       {"humidity_mean": 101}, {"pressure_mean": 10}, {"traffic": 100}]:
            with self.subTest(values=values):
                self.assertEqual(self.predict(values, context).status_code, 422)
        body = ('{"reference_forecast_id":"'+context["reference_forecast_id"]+'",'
                '"reference_input_sha256":"'+context["reference_input_sha256"]+'","values":{"no2_mean":NaN}}')
        self.assertEqual(self.client.post("/simulation/predict", content=body, headers={"Content-Type":"application/json"}).status_code, 422)

    def test_reference_hash_prevents_silent_changes_while_user_edits(self):
        context = self.context()
        changed = self.history.copy()
        latest = changed.timestamp == self.now.floor("h")-pd.Timedelta(hours=1)
        changed.loc[latest, "no2_mean"] += 2
        replace_hours(self.observations, changed, changed.timestamp)
        response = self.predict({"no2_mean": 50}, context)
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["code"], "simulation_reference_changed")

    def test_future_observations_do_not_enter_scenario_inputs(self):
        context = self.context()
        changed = self.history.copy()
        changed.loc[changed.timestamp >= self.now.floor("h"), "no2_mean"] = 99999
        replace_hours(self.observations, changed, changed.timestamp)
        after = self.context()
        self.assertEqual(context["reference_input_sha256"], after["reference_input_sha256"])
        self.assertEqual(context["baseline_prediction"], after["baseline_prediction"])

    def test_missing_model_and_low_coverage_cannot_be_bypassed_by_form(self):
        context = self.context()
        changed = self.history.copy()
        changed.loc[changed.timestamp == self.now.floor("h")-pd.Timedelta(hours=1), "no2_coverage"] = .5
        replace_hours(self.observations, changed, changed.timestamp)
        self.assertEqual(self.predict({"no2_mean": 20}, context).status_code, 503)
        (self.root/"models/final_24h.joblib").unlink()
        self.assertEqual(self.client.get("/simulation/context").status_code, 503)

    def test_stale_reference_keeps_its_original_dates(self):
        first = self.context()
        self.app.dependency_overrides[get_now] = lambda: (self.now+pd.Timedelta(days=5)).to_pydatetime()
        stale = self.context()
        self.assertTrue(stale["reference_is_stale"])
        self.assertEqual(first["origin_timestamp"], stale["origin_timestamp"])
        self.assertEqual(first["target_timestamp"], stale["target_timestamp"])
        self.assertTrue(any("hoy" in item for item in stale["warnings"]))

    def test_form_consumes_real_simulation_endpoints(self):
        html = self.client.get("/dashboard").text
        script = self.client.get("/assets/dashboard.js").text
        self.assertIn('id="simulation-form"', html)
        self.assertIn("/simulation/context", script)
        self.assertIn("/simulation/predict", script)
        self.assertIn("reference_input_sha256", script)
