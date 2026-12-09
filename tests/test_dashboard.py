"""Panel, contexto de Gemini y contribuciones fieles a la entrada archivada."""

from datetime import timedelta
import json
from pathlib import Path
import unittest
from unittest.mock import patch, Mock

import numpy as np
import pandas as pd
from pydantic import SecretStr

from no2_madrid.api.schemas.observations import Observation
from no2_madrid.api.services import assistant_service, assistant_client
from no2_madrid.api.services.dashboard_service import load_explanation
from no2_madrid.api.repositories.memory import InMemoryObservationRepository
from no2_madrid.modeling.explain import explain_features, save_explanation
from no2_madrid.modeling.models import get_model
import test_api

NOW = test_api.NOW


class DashboardTests(unittest.TestCase):
    setUp = test_api.APITests.setUp

    def test_dashboard_and_assets_are_served_without_provider_key(self):
        self.assertEqual(self.client.get("/",follow_redirects=False).headers["location"],"/dashboard")
        response = self.client.get("/dashboard")
        self.assertEqual(response.status_code, 200)
        self.assertIn("text/html", response.headers["content-type"])
        self.assertNotIn("GOOGLE_API_KEY", response.text)
        self.assertEqual(self.client.get("/assets/dashboard.js").status_code, 200)
        self.assertEqual(self.client.get("/assets/dashboard.css").status_code, 200)

    def test_data_distinguishes_history_from_future_prediction(self):
        data = self.client.get("/dashboard/data").json()
        self.assertFalse(data["hourly_forecast_available"])
        self.assertEqual(data["forecast"]["prediction"], self.record.prediction)
        self.assertEqual(data["explanation"]["status"], "unavailable")
        self.assertEqual(data["historical_hours"], [])
        self.assertTrue(all(pd.Timestamp(row["timestamp"]) <= NOW-timedelta(hours=1) for row in data["recent_observations"]))

    def test_historical_recommendations_require_three_days_and_valid_coverage(self):
        rows = []
        for days in range(1, 5):
            for hour, value in [(8, 30.), (10, 10.), (14, 20.), (23, 1.)]:
                rows.append(Observation(timestamp=(NOW-timedelta(days=days)).replace(hour=hour, minute=0), no2_mean=value, no2_coverage=1.))
        rows.append(Observation(timestamp=(NOW-timedelta(days=1)).replace(hour=9, minute=0), no2_mean=.1, no2_coverage=.2))
        self.observations = InMemoryObservationRepository(rows)
        data = self.client.get("/dashboard/data").json()
        self.assertEqual([entry["hour"] for entry in data["historical_hours"]], [11,15,9])
        self.assertTrue(all(entry["days"] >= 3 for entry in data["historical_hours"]))
        self.assertEqual(data["historical_profile"]["basis"], "historical_median")

    def test_gemini_is_not_called_when_unconfigured(self):
        with patch.object(assistant_client.requests, "post") as post:
            response = self.client.post("/assistant/analyze", json={"question": "Explica los datos"})
        self.assertEqual(response.status_code, 503)
        post.assert_not_called()

    def test_provider_uses_header_and_cached_response(self):
        assistant_service.CACHE.clear()
        self.settings.google_api_key = SecretStr("provider-secret-for-test")
        narrative = {"summary":"Un único valor futuro.", "outdoor_guidance":"Los horarios sólo son orientación histórica.",
                     "drivers_explanation":"Sin explicación archivada, no atribuyo factores.", "limitations":["No hay una curva horaria futura."]}
        reply = Mock(status_code=200)
        reply.json.return_value = {"candidates":[{"finishReason":"STOP", "content":{"parts":[{"text":json.dumps(narrative)}]}}]}
        with patch.object(assistant_client.requests, "post", return_value=reply) as post:
            first = self.client.post("/assistant/analyze", json={"question":"Explica este resultado"})
            second = self.client.post("/assistant/analyze", json={"question":"Explica este resultado"})
        self.assertEqual(first.status_code, 200)
        self.assertTrue(second.json()["cached"])
        self.assertEqual(post.call_count, 1)
        args, kwargs = post.call_args
        self.assertNotIn("provider-secret", args[0])
        self.assertEqual(kwargs["headers"]["x-goog-api-key"], "provider-secret-for-test")
        self.assertNotIn("provider-secret", json.dumps(kwargs["json"]))
        self.assertFalse(first.json()["evidence"]["hourly_forecast_available"])
        self.assertEqual(first.json()["evidence"]["timezone"], "Europe/Madrid")
        self.assertNotIn("target_timestamp", first.json()["evidence"]["forecast"])
        self.assertTrue(first.json()["evidence"]["latest_observation"]["timestamp_madrid"].endswith("+01:00"))
        self.assertNotIn("provider-secret", first.text)
        self.settings.google_api_key = None
        self.assertEqual(self.client.post("/assistant/analyze", json={"question":"Explica este resultado"}).status_code, 503)

    def test_provider_errors_do_not_expose_upstream_body(self):
        assistant_service.CACHE.clear()
        self.settings.google_api_key = SecretStr("provider-test")
        reply = Mock(status_code=403, text="private-key-details")
        with patch.object(assistant_client.requests, "post", return_value=reply):
            response = self.client.post("/assistant/analyze", json={"question":"Otra consulta de contexto"})
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("private-key-details", response.text)

    def test_protected_dashboard_data_and_assistant(self):
        self.settings.public_access = False
        self.settings.api_key=SecretStr("access-key")
        self.assertEqual(self.client.get("/dashboard").status_code, 200)
        self.assertEqual(self.client.get("/dashboard/data").status_code, 401)
        self.assertEqual(self.client.post("/assistant/analyze", json={}).status_code, 401)

    def test_public_dashboard_has_no_password_and_assistant_is_accessible(self):
        self.settings.api_key = SecretStr("old-render-key")
        self.settings.ai_provider = "mock"
        page = self.client.get("/dashboard")
        self.assertNotIn('id="access-dialog"', page.text)
        self.assertNotIn('id="access-button"', page.text)
        self.assertEqual(self.client.get("/dashboard/data").status_code, 200)
        self.assertEqual(self.client.post("/assistant/analyze", json={"question": "Explica el resultado"}).status_code, 200)

    def test_explicit_mock_is_labelled_and_does_not_call_google(self):
        assistant_service.CACHE.clear()
        self.settings.ai_provider = "mock"
        with patch.object(assistant_client.requests, "post") as post:
            response = self.client.post("/assistant/analyze", json={})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["provider"], "mock")
        self.assertIn("Simulación", response.json()["narrative"]["summary"])
        post.assert_not_called()
        self.settings.ai_provider = "google"
        self.assertEqual(self.client.post("/assistant/analyze", json={}).status_code, 503)

    def test_client_can_be_injected_through_api_dependency(self):
        from no2_madrid.api.routers.dashboard import get_assistant_client
        self.app.dependency_overrides[get_assistant_client] = assistant_client.MockClient
        response = self.client.post("/assistant/analyze", json={})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["provider"], "mock")

    def test_unknown_provider_is_unavailable(self):
        self.settings.ai_provider = "unknown"
        self.assertEqual(self.client.post("/assistant/analyze", json={}).status_code, 503)

    def test_mismatching_explanation_is_never_used(self):
        path=self.root / "predictions/explanations" / f"{self.record.forecast_id}.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"forecast_id":self.record.forecast_id,"input_sha256":"different-input"}))
        self.assertEqual(load_explanation(self.settings,self.record)["status"],"unavailable")


class ExplanationTests(unittest.TestCase):
    def test_shap_reconstructs_prediction_without_changing_model(self):
        X=pd.DataFrame({"no2_lag_1":np.arange(30,dtype=float),"temperature_mean_lag_1":np.linspace(10,20,30)})
        model=get_model("xgboost",n_estimators=8,max_depth=2).fit(X,X.no2_lag_1*.7+8)
        bundle={"model":model,"predictors":list(X.columns)}
        row=X.iloc[[-1]]
        before=float(model.predict(row)[0])
        explanation=explain_features(bundle,row)
        self.assertAlmostEqual(explanation["base_value"]+sum(item["contribution"] for item in explanation["features"]),before,places=4)
        self.assertEqual({item["feature"] for item in explanation["features"]},set(X.columns))
        self.assertEqual(float(model.predict(row)[0]),before)

    def test_revised_input_cannot_explain_immutable_first_forecast(self):
        with patch("no2_madrid.modeling.explain.explain_features") as compute:
            save_explanation(Path("unused/forecasts.sqlite"),{"input_sha256":"original"},{},None,{"input_sha256":"corrected"})
        compute.assert_not_called()


if __name__ == "__main__":
    unittest.main()
