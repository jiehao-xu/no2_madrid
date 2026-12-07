import json
import tempfile
import unittest
from pathlib import Path

import numpy as np
import pandas as pd
from pandas.testing import assert_frame_equal

from no2_madrid.features.engineering import build_features, prepare_features, METADATA
from no2_madrid.processing.schemas import INTEGRATED_COLUMNS
from no2_madrid.processing.traffic import normalize_traffic


def fixture(start="2024-12-01", periods=1000):
    timestamps = pd.date_range(start, periods=periods, freq="h", tz="UTC")
    frame = pd.DataFrame({name: np.arange(periods, dtype=float)
                          for name in INTEGRATED_COLUMNS if name not in {"timestamp", "date", "holiday_type", "holiday_name"}})
    frame["timestamp"] = timestamps
    frame["date"] = timestamps.tz_convert("Europe/Madrid").tz_localize(None).normalize()
    frame["holiday_type"] = pd.NA
    frame["holiday_name"] = pd.NA
    frame["is_holiday"] = 0
    frame["is_working_day"] = 1
    return frame


class FeatureTests(unittest.TestCase):
    def test_exact_target_alignment_and_purged_boundaries(self):
        result = build_features(fixture())
        row = result.iloc[200]
        self.assertEqual(row.target_no2, 224)
        self.assertEqual(row.no2_lag_1, 199)
        self.assertEqual(row.no2_lag_24, 176)
        self.assertEqual(row.no2_rolling_mean_3, 198)
        self.assertEqual(row.target_timestamp - row.timestamp, pd.Timedelta(hours=24))
        self.assertEqual((result["split"] == "purged").sum(), 24)
        train = result[result["split"] == "train"]
        self.assertTrue((train.target_timestamp < pd.Timestamp("2025-01-01", tz="UTC")).all())
        self.assertTrue(result.target_no2.tail(24).isna().all())

    def test_future_observations_cannot_change_predictors(self):
        source = fixture()
        before = build_features(source)
        modified = source.copy()
        numeric = modified.select_dtypes("number").columns
        modified.loc[modified.index >= 200, numeric] = -9999
        # El calendario futuro es conocido: conservarlo para aislar observaciones.
        calendar = source[["date", "day_of_week", "is_weekend", "is_holiday",
                           "is_working_day", "holiday_type", "holiday_name"]].drop_duplicates("date")
        after = build_features(modified, calendar=calendar)
        predictors = [name for name in before if name not in METADATA]
        assert_frame_equal(before.loc[:200, predictors], after.loc[:200, predictors])

    def test_imputation_uses_only_training_rows(self):
        source = fixture()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            _, before = prepare_features(source, path / "first")
            numeric = source.select_dtypes("number").columns.difference(["is_holiday", "is_working_day"])
            source.loc[source.timestamp >= pd.Timestamp("2025-01-01", tz="UTC"), numeric] = 1000000
            _, after = prepare_features(source, path / "second")
            self.assertEqual(before["train_medians"], after["train_medians"])
            train = pd.read_parquet(path / "first/train_24h.parquet")
            self.assertFalse(train[before["predictors"]].isna().any().any())
            self.assertTrue(train.target_no2.notna().all())
            saved = json.loads((path / "first/manifest_24h.json").read_text(encoding="utf-8"))
            self.assertEqual(saved["predictor_count"], len(before["predictors"]))

    def test_gap_is_rejected_rather_than_shifting_wrong_hours(self):
        with self.assertRaisesRegex(ValueError, "continua"):
            build_features(fixture().drop(index=200))

    def test_sensor_network_collapse_masks_traffic_and_preserves_count(self):
        frame = fixture()
        frame["traffic_valid_sensors"] = 4000
        frame.loc[199, "traffic_valid_sensors"] = 19
        result = build_features(frame).iloc[200]
        self.assertTrue(pd.isna(result.traffic_intensity_mean_lag_1))
        self.assertEqual(result.traffic_low_sensor_count_lag, 1)
        self.assertAlmostEqual(result.traffic_relative_sensor_count_lag, 19 / 4000)
        self.assertEqual(result.traffic_valid_sensors_lag_1, 19)
        self.assertFalse(pd.isna(frame.traffic_intensity_mean.iloc[199]))

    def test_target_clock_uses_madrid_and_utc_elapsed_hours(self):
        source = fixture("2024-03-20", 500)
        result = build_features(source)
        row = result[result.timestamp == pd.Timestamp("2024-03-30T12:00Z")].iloc[0]
        self.assertEqual(row.target_timestamp, pd.Timestamp("2024-03-31T12:00Z"))
        self.assertAlmostEqual(row.target_hour_sin, np.sin(2 * np.pi * 14 / 24))

    def test_unique_timestamp_optimization_preserves_dst_and_duplicates(self):
        times = ["2024-01-01 10:00:00", "2024-01-01 10:00:00", "2024-07-01 10:00:00",
                 "2024-03-31 02:15:00", "2024-10-27 02:15:00", "bad"]
        frame = pd.DataFrame(dict(fecha=times, id=range(6), intensidad=100,
                                  ocupacion=20, carga=30, error="N"))
        result = normalize_traffic(frame)
        expected = pd.to_datetime(pd.Series(times), format="ISO8601",
                                  errors="coerce").dt.tz_localize(
                                      "Europe/Madrid", ambiguous="NaT", nonexistent="NaT").dt.tz_convert("UTC")
        self.assertEqual(result.timestamp.tolist(), expected.dropna().tolist())
        self.assertEqual(result.sensor_id.tolist(), [0, 1, 2])

    def test_iso_dates_never_swap_month_and_day(self):
        times = ["2026-02-01 10:15:00", "2026-02-12 10:15:00", "2026-02-28 10:15:00",
                 "01/02/2026 10:15:00", "2026-07-04 10:15:00"]
        frame = pd.DataFrame(dict(fecha=times, id=range(5), intensidad=100,
                                  ocupacion=20, carga=30, error="N"))
        result = normalize_traffic(frame)
        self.assertEqual(result.timestamp.tolist(), list(pd.to_datetime([
            "2026-02-01T09:15Z", "2026-02-12T09:15Z", "2026-02-28T09:15Z",
            "2026-02-01T09:15Z", "2026-07-04T08:15Z"])))


if __name__ == "__main__":
    unittest.main()
