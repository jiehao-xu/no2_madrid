"""Pruebas del flujo operativo sin red ni espera de 24 horas."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd
from numpy.testing import assert_allclose

from no2_madrid.features.engineering import build_features
from no2_madrid.modeling.models import get_model
from no2_madrid.modeling.predict import save_model, load_model, make_forecast
from no2_madrid.modeling.runtime import prepare_inference, ForecastUnavailable
from no2_madrid.modeling.ledger import forecasts_frame, matched_frame
from no2_madrid.modeling.monitor import reconcile_observations, monitoring_report
from no2_madrid.orchestration.realtime import run_cycle
from no2_madrid.orchestration.scheduler import create_scheduler
from no2_madrid.processing.schemas import INTEGRATED_COLUMNS, AIR_QUALITY_COLUMNS, WEATHER_COLUMNS


def live_fixture():
    now = pd.Timestamp("2026-12-06T15:20Z")
    origin = now.floor("h")
    dates = pd.date_range(origin - pd.Timedelta(hours=240), origin + pd.Timedelta(hours=48), freq="h")
    values = np.arange(len(dates))
    frame = pd.DataFrame({name: 1. for name in INTEGRATED_COLUMNS}, index=range(len(dates)))
    frame["timestamp"] = dates
    frame["date"] = dates.tz_convert("Europe/Madrid").tz_localize(None).normalize()
    frame["no2_mean"] = 20 + 5 * np.sin(values / 24)
    frame["no2_max"] = frame.no2_mean + 10
    frame["no2_min"] = frame.no2_mean - 10
    frame["no2_median"] = frame.no2_mean
    frame["no2_std"] = 5.
    frame["no2_coverage"] = 1.
    frame["no2_valid_stations"] = 24
    frame["temperature_mean"] = 12 + np.sin(values / 24)
    frame["humidity_mean"] = 60.
    frame["pressure_mean"] = 945.
    frame["traffic_valid_sensors"] = 4000
    days = pd.date_range(frame.date.min(), frame.date.max() + pd.Timedelta(days=3), freq="D")
    calendar = pd.DataFrame({"date": days, "day_of_week": days.day_of_week,
                             "is_weekend": (days.day_of_week >= 5).astype(int),
                             "is_holiday": 0, "is_working_day": (days.day_of_week < 5).astype(int),
                             "holiday_type": pd.NA, "holiday_name": pd.NA})
    return now, frame[INTEGRATED_COLUMNS], calendar


class RealtimeTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.now, self.history, self.calendar = live_fixture()
        self.columns = ["no2_lag_1", "no2_lag_168", "no2_change_168", "no2_rolling_mean_168",
                        "temperature_mean_lag_1", "target_hour_sin", "target_is_holiday", "target_is_working_day"]
        data = build_features(self.history, calendar=self.calendar).dropna(subset=self.columns)
        model = get_model("ridge").fit(data[self.columns], 10 + data.no2_lag_1 * .5)
        model.training_metadata_ = {"model_name": "fixture", "horizon_hours": 24, "availability_delay_hours": 1}
        self.path = save_model(model, self.root / "model.joblib")
        self.ledger = self.root / "forecasts.sqlite"
        self.bundle = load_model(self.path)

    def issue(self, history=None, now=None):
        return make_forecast(self.history if history is None else history, self.calendar,
                             self.path, self.ledger, now=self.now if now is None else now)

    def test_inference_matches_training_features_without_future_label(self):
        X, context = prepare_inference(self.history, self.calendar, self.bundle, self.now)
        expected = build_features(self.history, calendar=self.calendar).set_index("timestamp").loc[X.index, self.columns]
        assert_allclose(X, expected)
        self.assertEqual(context["target_timestamp"] - context["origin_timestamp"], pd.Timedelta(hours=24))
        self.assertEqual(context["latest_observation_timestamp"], self.now.floor("h") - pd.Timedelta(hours=1))

    def test_future_measurements_cannot_change_inputs(self):
        X, _ = prepare_inference(self.history, self.calendar, self.bundle, self.now)
        changed = self.history.copy()
        cutoff = self.now.floor("h") - pd.Timedelta(hours=1)
        measurements = AIR_QUALITY_COLUMNS[1:] + WEATHER_COLUMNS[1:]
        changed.loc[changed.timestamp > cutoff, measurements] = 99999
        after, _ = prepare_inference(changed, self.calendar, self.bundle, self.now)
        assert_allclose(X, after)

    def test_insufficient_or_stale_history_cannot_issue_forecast(self):
        short = self.history[self.history.timestamp >= self.now.floor("h") - pd.Timedelta(hours=168)]
        result = self.issue(short)
        self.assertEqual(result["code"], "insufficient_history")
        stale = self.history.copy()
        stale.loc[stale.timestamp == self.now.floor("h") - pd.Timedelta(hours=1), "no2_mean"] = np.nan
        self.assertEqual(self.issue(stale)["code"], "stale_air_quality")
        self.assertFalse(self.ledger.exists())

    def test_coverage_weather_and_future_calendar_are_checked(self):
        bad = self.history.copy()
        latest = bad.timestamp == self.now.floor("h") - pd.Timedelta(hours=1)
        bad.loc[latest, "no2_coverage"] = .5
        self.assertEqual(self.issue(bad)["code"], "low_air_coverage")
        bad = self.history.copy()
        bad.loc[latest, WEATHER_COLUMNS[1:]] = np.nan
        self.assertEqual(self.issue(bad)["code"], "stale_weather")
        target = (self.now.floor("h") + pd.Timedelta(hours=24)).tz_convert("Europe/Madrid").tz_localize(None).normalize()
        self.calendar = self.calendar[self.calendar.date != target]
        self.assertEqual(self.issue()["code"], "unknown_calendar")

    def test_repeat_does_not_replace_first_forecast_or_issue_time(self):
        first = self.issue()
        changed = self.history.copy()
        changed.loc[changed.timestamp == self.now.floor("h") - pd.Timedelta(hours=1), "no2_mean"] += 10
        second = self.issue(changed, self.now + pd.Timedelta(minutes=10))
        self.assertEqual(first["status"], "issued")
        self.assertEqual(second["status"], "already_issued")
        self.assertEqual(first["prediction"], second["prediction"])
        self.assertEqual(first["issued_at"], second["issued_at"])
        self.assertEqual(first["input_sha256"], second["input_sha256"])
        self.assertEqual(len(forecasts_frame(self.ledger)), 1)

    def test_observation_is_scored_only_after_target_and_latency(self):
        forecast = self.issue()
        target = pd.Timestamp(forecast["target_timestamp"])
        observed = pd.DataFrame({"timestamp": [target], "no2_mean": [forecast["prediction"] + 4], "no2_coverage": [1.]})
        reconcile_observations(self.ledger, observed, self.now)
        self.assertTrue(matched_frame(self.ledger).empty)
        later = target + pd.Timedelta(hours=1, minutes=5)
        reconcile_observations(self.ledger, observed, later)
        matched = matched_frame(self.ledger)
        self.assertEqual(len(matched), 1)
        self.assertAlmostEqual(matched.absolute_error.iloc[0], 4)
        report = monitoring_report(self.ledger, self.root / "report", later)
        self.assertEqual(report["matched"], 1)
        self.assertEqual(report["models"][0]["status"], "insufficient_data")
        early_report = monitoring_report(self.ledger, self.root / "early_report", target + pd.Timedelta(minutes=30))
        self.assertEqual(early_report["matched"], 0)
        self.assertEqual(forecasts_frame(self.ledger).prediction.iloc[0], forecast["prediction"])

    def test_invalidated_observation_is_removed_from_metrics(self):
        forecast = self.issue()
        target = pd.Timestamp(forecast["target_timestamp"])
        now = target + pd.Timedelta(hours=2)
        observed = pd.DataFrame({"timestamp": [target], "no2_mean": [20.], "no2_coverage": [1.]})
        reconcile_observations(self.ledger, observed, now)
        self.assertEqual(len(matched_frame(self.ledger)), 1)
        observed["no2_coverage"] = .5
        reconcile_observations(self.ledger, observed, now + pd.Timedelta(hours=1))
        self.assertTrue(matched_frame(self.ledger).empty)
        self.assertEqual(len(forecasts_frame(self.ledger)), 1)

    def test_local_cycle_integrates_issues_and_reports_pending(self):
        processed = self.root / "processed"
        for name, columns in [("air_quality", AIR_QUALITY_COLUMNS), ("weather", WEATHER_COLUMNS)]:
            path = processed / name / "realtime_hourly.parquet"
            path.parent.mkdir(parents=True, exist_ok=True)
            self.history[columns].to_parquet(path, index=False)
        calendar_path = processed / "calendar/calendar.parquet"
        calendar_path.parent.mkdir(parents=True)
        self.calendar.to_parquet(calendar_path, index=False)
        with patch("no2_madrid.orchestration.realtime.refresh_and_process", return_value=self.bundle["metadata"]):
            result = run_cycle(False, now=self.now, processed_dir=processed, model_path=self.path,
                               ledger_path=self.ledger, monitoring_dir=self.root / "monitoring")
        self.assertEqual(result["status"], "issued")
        self.assertEqual(result["monitoring"]["pending"], 1)
        self.assertTrue((processed / "integrated/operational/2026-12.parquet").exists())
        status = json.loads((processed / "predictions/latest_forecast.json").read_text(encoding="utf-8"))
        self.assertEqual(status["forecast_id"], result["forecast"]["forecast_id"])

    def test_scheduler_uses_one_ordered_cycle_without_duplicate_ingestion_jobs(self):
        scheduler = create_scheduler()
        job = scheduler.get_job("forecast_realtime")
        self.assertEqual(job.func, run_cycle)
        self.assertEqual(job.max_instances, 1)
        self.assertTrue(job.coalesce)
        self.assertEqual(job.executor, "realtime")
        self.assertIsNone(scheduler.get_job("weather_realtime"))
        self.assertIsNone(scheduler.get_job("air_quality_realtime"))


if __name__ == "__main__":
    unittest.main()
