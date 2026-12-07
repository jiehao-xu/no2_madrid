import tempfile
import json
import unittest
from pathlib import Path
from unittest.mock import patch

import pandas as pd
import numpy as np
from numpy.testing import assert_allclose

from no2_madrid.features.engineering import build_features, METADATA
from no2_madrid.modeling.tuning import (
    development_frame, feature_groups, fold_frames, temporal_folds,
    score_candidate, choose_candidate, frame_hash, file_hash, write_json,
)
from no2_madrid.modeling.finalize import evaluate_once, fit_final
from no2_madrid.modeling.models import get_model
from no2_madrid.modeling.predict import save_model
from test_features import fixture


def tuning_fixture():
    frame = build_features(fixture("2023-12-01", 1800))
    predictors = [name for name in frame if name not in METADATA]
    manifest = {"predictors": predictors, "horizon_hours": 24, "availability_delay_hours": 1,
                "test_start_utc": "2026-01-01T00:00Z"}
    return frame, manifest


class TuningTests(unittest.TestCase):
    def test_feature_groups_exclude_other_sources_and_preserve_order(self):
        frame, manifest = tuning_fixture()
        groups = feature_groups(manifest["predictors"])
        self.assertEqual([len(group) for group in groups.values()], [44, 61, 63, 80])
        self.assertFalse(any(name.startswith("traffic_") for name in groups["air_calendar_weather"]))
        self.assertNotIn("wind_speed_mean_lag_1", groups["air_calendar_traffic"])
        self.assertEqual(groups["all"], manifest["predictors"])

    def test_development_excludes_test_and_recovers_internal_year_boundary(self):
        frame = build_features(fixture("2024-12-01", 11000))
        manifest = {"horizon_hours": 24, "availability_delay_hours": 1,
                    "test_start_utc": "2026-01-01T00:00Z"}
        development = development_frame(frame, manifest)
        self.assertTrue((development.target_timestamp < pd.Timestamp("2026-01-01", tz="UTC")).all())
        recovered = development[development["split"] == "purged"]
        self.assertGreater(len(recovered), 0)
        self.assertTrue((recovered.target_timestamp < pd.Timestamp("2025-01-02", tz="UTC")).all())
        changed = frame.copy()
        changed.loc[changed.target_timestamp >= pd.Timestamp("2026-01-01", tz="UTC"), "target_no2"] = 999999
        self.assertEqual(frame_hash(development), frame_hash(development_frame(changed, manifest)))

    def test_purge_uses_timestamps_even_if_rows_are_missing(self):
        frame, manifest = tuning_fixture()
        development = development_frame(frame, manifest).iloc[::3].copy()
        fold = {"name": "first", "start": "2024-01-01T00:00Z", "end": "2024-02-01T00:00Z"}
        train, validation = fold_frames(development, fold, delay=1)
        self.assertLessEqual(train.target_timestamp.max() + pd.Timedelta(hours=1),
                             pd.Timestamp(fold["start"]))
        self.assertTrue((validation.timestamp >= pd.Timestamp(fold["start"])).all())
        self.assertTrue((validation.target_timestamp < pd.Timestamp(fold["end"])).all())
        self.assertEqual(len(temporal_folds("2026-01-01T00:00Z")), 4)

    def test_selection_prefers_fewer_features_within_predeclared_tolerance(self):
        rows = [dict(candidate={"candidate_id": "full"}, mae=10., rmse=12., feature_count=80),
                dict(candidate={"candidate_id": "simple"}, mae=10.05, rmse=12.1, feature_count=44),
                dict(candidate={"candidate_id": "bad"}, mae=10.2, rmse=12., feature_count=40)]
        self.assertEqual(choose_candidate(rows)["candidate"]["candidate_id"], "simple")
        self.assertEqual(choose_candidate(rows, tolerance=0)["candidate"]["candidate_id"], "full")

    def test_scoring_fits_fresh_folds_and_reuses_completed_cache(self):
        frame, manifest = tuning_fixture()
        development = development_frame(frame, manifest)
        folds = [dict(name="first", start="2024-01-01T00:00Z", end="2024-01-15T00:00Z"),
                 dict(name="second", start="2024-01-15T00:00Z", end="2024-02-01T00:00Z")]
        candidate = {"candidate_id": "small", "model": "histgradient", "feature_group": "air_calendar",
                     "parameters": {"max_iter": 8, "max_leaf_nodes": 5}}
        with tempfile.TemporaryDirectory() as directory:
            result = score_candidate(development, manifest, candidate, folds,
                                     feature_groups(manifest["predictors"]), directory, "test")
            self.assertEqual(len(result["folds"]), 2)
            self.assertTrue(Path(result["predictions"]).exists())
            self.assertGreater(result["samples"], 0)
            for fold in result["folds"]:
                self.assertLess(pd.Timestamp(fold["train_label_end"]), pd.Timestamp(fold["validation_origin_start"]))
            with patch("no2_madrid.modeling.tuning.train_model", side_effect=AssertionError("No volver a entrenar")):
                cached = score_candidate(development, manifest, candidate, folds,
                                         feature_groups(manifest["predictors"]), directory, "test")
            self.assertEqual(cached["mae"], result["mae"])

    def test_final_refit_learns_only_development_and_persists_pipeline(self):
        frame, manifest = tuning_fixture()
        development = development_frame(frame, manifest)
        columns = feature_groups(manifest["predictors"])["air_calendar"]
        selected = {"predictors": columns, "candidate": {"candidate_id": "small",
                    "feature_group": "air_calendar", "model": "histgradient",
                    "parameters": {"max_iter": 8, "max_leaf_nodes": 5}},
                    "mae": 10., "rmse": 12., "r2": .5, "bias": 0., "samples": 500}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "final.joblib"
            model = fit_final(development, manifest, selected, path, False, Path(directory) / "mlflow")
            self.assertTrue(path.exists())
            assert_allclose(model.named_steps["imputer"].statistics_, development[columns].median().fillna(0))
            self.assertEqual(model.training_metadata_["high_no2_threshold"], development.target_no2.quantile(.95))
            self.assertLess(pd.Timestamp(model.training_metadata_["train_label_end_utc"]),
                            pd.Timestamp(manifest["test_start_utc"]))


class FrozenTestTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        dates = pd.date_range("2025-01-01", periods=96, freq="h", tz="UTC")
        X = pd.DataFrame({"no2_lag_1": np.linspace(10, 30, 96), "extra": np.arange(96) % 4}, index=dates)
        model = get_model("ridge").fit(X, X.no2_lag_1 + 2)
        model.training_metadata_ = {"horizon_hours": 24, "availability_delay_hours": 1}
        self.artifact = save_model(model, self.root / "model.joblib")
        self.selection_path = self.root / "selection.json"
        self.selection = {"artifact_sha256": file_hash(self.artifact), "model": "ridge",
                          "feature_group": "air_calendar", "predictors": list(X),
                          "high_no2_threshold": 25., "status": "frozen_before_test",
                          "horizon_hours": 24, "availability_delay_hours": 1}
        write_json(self.selection_path, self.selection)
        origins = pd.date_range("2026-01-01", periods=96, freq="h", tz="UTC")
        self.test = X.reset_index(drop=True).copy()
        self.test["timestamp"] = origins
        self.test["target_timestamp"] = origins + pd.Timedelta(hours=24)
        self.test["target_no2"] = self.test.no2_lag_1 + 3
        self.test["eligible"] = True
        self.test["split"] = "test"
        self.manifest = {"horizon_hours": 24, "availability_delay_hours": 1,
                         "test_start_utc": "2026-01-01T00:00Z"}

    def test_repeated_execution_reuses_saved_evaluation_without_predicting(self):
        first = evaluate_once(self.artifact, self.selection_path, self.test, self.manifest, self.root)
        with patch("no2_madrid.modeling.finalize.evaluate_model", side_effect=AssertionError("No repetir test")):
            second = evaluate_once(self.artifact, self.selection_path, self.test, self.manifest, self.root)
        self.assertEqual(first, second)
        self.assertEqual(first["metrics"]["samples"], 96)
        self.assertTrue((self.root / "test_predictions.parquet").exists())

    def test_another_selection_is_rejected_after_opening_test(self):
        evaluate_once(self.artifact, self.selection_path, self.test, self.manifest, self.root)
        self.selection["new_parameter"] = 1
        write_json(self.selection_path, self.selection)
        with self.assertRaisesRegex(ValueError, "ya se abrió"):
            evaluate_once(self.artifact, self.selection_path, self.test, self.manifest, self.root)

    def test_modified_artifact_and_incorrect_horizon_are_rejected(self):
        wrong = dict(self.manifest, horizon_hours=48)
        with self.assertRaisesRegex(ValueError, "horizonte"):
            evaluate_once(self.artifact, self.selection_path, self.test, wrong, self.root)
        self.artifact.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "artefacto"):
            evaluate_once(self.artifact, self.selection_path, self.test, self.manifest, self.root)
        self.assertFalse((self.root / "test_evaluation_started.json").exists())


if __name__ == "__main__":
    unittest.main()
