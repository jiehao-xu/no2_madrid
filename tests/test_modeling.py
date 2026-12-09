"""Regresiones de partición temporal, imputación, parada e inferencia."""

import json
import tempfile
import unittest
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from numpy.testing import assert_allclose

from no2_madrid.features.engineering import prepare_features
from no2_madrid.modeling.dataset import load_dataset, split_dataset, get_xy
from no2_madrid.modeling.metrics import calculate_metrics
from no2_madrid.modeling.models import get_model
from no2_madrid.modeling.predict import predict_model, predict_from_artifact, save_model
from no2_madrid.modeling.train import train_model
from test_features import fixture


def training_data():
    train_dates = pd.date_range("2024-12-01", periods=400, freq="h", tz="UTC")
    val_dates = pd.date_range("2025-01-01", periods=100, freq="h", tz="UTC")
    X_train = pd.DataFrame({"signal": np.arange(400) % 24, "weather": np.arange(400) % 7}, index=train_dates, dtype=float)
    X_train.loc[X_train.index[::11], "weather"] = np.nan
    X_val = pd.DataFrame({"signal": np.arange(100) % 24, "weather": 9999.}, index=val_dates)
    y_train = pd.Series(10. + (np.arange(400) % 24) / 2, index=train_dates)
    y_val = pd.Series(10. + (np.arange(100) % 24) / 2, index=val_dates)
    return X_train, y_train, X_val, y_val


class DatasetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temporary.name)
        prepare_features(fixture(), cls.root)
        cls.path = cls.root / "features_24h.parquet"
        cls.manifest = cls.root / "manifest_24h.json"

    @classmethod
    def tearDownClass(cls):
        cls.temporary.cleanup()

    def test_only_eligible_rows_reach_estimators_and_test_is_optional(self):
        df, manifest = load_dataset(self.path, self.manifest)
        train, validation, test = split_dataset(df, include_test=False)
        self.assertTrue(train.eligible.all())
        self.assertTrue(validation.eligible.all())
        self.assertTrue(test.empty)
        self.assertTrue((train.target_timestamp < pd.Timestamp("2025-01-01", tz="UTC")).all())
        X, y = get_xy(train, manifest["predictors"])
        self.assertIsInstance(X.index, pd.DatetimeIndex)
        self.assertTrue(X.index.equals(y.index))
        self.assertNotIn("target_no2", X)
        self.assertTrue(y.notna().all())
        with self.assertRaisesRegex(ValueError, "elegibles"):
            get_xy(df, manifest["predictors"])

    def test_target_or_metadata_cannot_be_a_predictor(self):
        manifest = json.loads(self.manifest.read_text(encoding="utf-8"))
        manifest["predictors"].append("target_no2")
        manifest["predictor_count"] += 1
        path = self.root / "leaky_manifest.json"
        path.write_text(json.dumps(manifest), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "objetivo"):
            load_dataset(self.path, path)

    def test_incorrect_horizon_or_partition_is_rejected(self):
        frame = pd.read_parquet(self.path)
        changed = frame.copy()
        changed.loc[0, "target_timestamp"] += pd.Timedelta(hours=1)
        path = self.root / "incorrect.parquet"
        changed.to_parquet(path, index=False)
        with self.assertRaisesRegex(ValueError, "horizonte"):
            load_dataset(path, self.manifest)
        frame.loc[frame["split"] == "purged", "split"] = "train"
        frame.to_parquet(path, index=False)
        with self.assertRaisesRegex(ValueError, "fronteras"):
            load_dataset(path, self.manifest)


class TrainingTests(unittest.TestCase):
    def test_imputation_and_scaling_are_fitted_only_on_train(self):
        X, y, Xv, yv = training_data()
        model, predictions, metrics = train_model("ridge", X, y, Xv, yv, log_to_mlflow=False)
        expected = X.median().to_numpy()
        assert_allclose(model.named_steps["imputer"].statistics_, expected)
        assert_allclose(model.named_steps["scaler"].mean_, X.fillna(X.median()).mean())
        self.assertEqual(metrics["samples"], len(Xv))
        self.assertTrue(np.isfinite(predictions).all())
        self.assertTrue((predictions >= 0).all())

    def test_both_tree_models_use_purged_internal_stopping(self):
        X, y, Xv, yv = training_data()
        for name, params in [("histgradient", {"max_iter": 12, "max_leaf_nodes": 5}),
                             ("xgboost", {"n_estimators": 12, "max_depth": 2})]:
            with self.subTest(model=name):
                model, predictions, _ = train_model(name, X, y, Xv, yv,
                                                     model_params=params, log_to_mlflow=False)
                stop = model.training_metadata_["early_stopping"]
                self.assertLessEqual(pd.Timestamp(stop["inner_fit_end_utc"]) + pd.Timedelta(hours=25),
                                     pd.Timestamp(stop["stopping_start_utc"]))
                self.assertLess(pd.Timestamp(stop["stopping_end_utc"]), pd.Timestamp("2025-01-01", tz="UTC"))
                self.assertGreaterEqual(stop["selected_iterations"], 1)
                self.assertLessEqual(stop["selected_iterations"], 12)
                assert_allclose(model.named_steps["imputer"].statistics_, X.median())
                self.assertTrue(np.isfinite(predictions).all())

    def test_outer_validation_labels_do_not_choose_iterations_or_fit_model(self):
        X, y, Xv, yv = training_data()
        first, pred1, _ = train_model("histgradient", X, y, Xv, yv,
                                      model_params={"max_iter": 12}, log_to_mlflow=False)
        second, pred2, _ = train_model("histgradient", X, y, Xv, yv + 1000,
                                       model_params={"max_iter": 12}, log_to_mlflow=False)
        self.assertEqual(first.training_metadata_["early_stopping"], second.training_metadata_["early_stopping"])
        assert_allclose(pred1, pred2)

    def test_test_period_and_unpurged_training_are_rejected(self):
        X, y, Xv, yv = training_data()
        future = Xv.copy()
        future.index = future.index + pd.DateOffset(years=1)
        future_y = pd.Series(yv.to_numpy(), index=future.index)
        with self.assertRaisesRegex(ValueError, "test"):
            train_model("ridge", X, y, future, future_y, log_to_mlflow=False)
        late = X.copy()
        late.index = pd.date_range(end="2024-12-31 23:00", periods=len(X), freq="h", tz="UTC")
        late_y = pd.Series(y.to_numpy(), index=late.index)
        with self.assertRaisesRegex(ValueError, "bloque"):
            train_model("ridge", late, late_y, Xv, yv, log_to_mlflow=False)

    def test_shuffled_or_misaligned_inputs_are_rejected(self):
        X, y, Xv, yv = training_data()
        with self.assertRaisesRegex(ValueError, "ordenadas"):
            train_model("ridge", X.iloc[::-1], y.iloc[::-1], Xv, yv, log_to_mlflow=False)
        with self.assertRaisesRegex(ValueError, "alineado"):
            train_model("ridge", X, y.iloc[::-1], Xv, yv, log_to_mlflow=False)

    @pytest.mark.integration
    def test_saved_pipeline_predicts_identically_and_orders_columns(self):
        X, y, Xv, yv = training_data()
        model, predictions, _ = train_model("ridge", X, y, Xv, yv, log_to_mlflow=False)
        with tempfile.TemporaryDirectory() as directory:
            path = save_model(model, Path(directory) / "ridge.joblib")
            assert_allclose(predict_from_artifact(path, Xv), predictions)
            assert_allclose(predict_model(model, Xv[["weather", "signal"]]), predictions)
            self.assertFalse(path.with_suffix(".joblib.part").exists())
        with self.assertRaisesRegex(ValueError, "columnas"):
            predict_model(model, Xv.drop(columns="weather"))

    def test_metrics_and_model_names_fail_clearly(self):
        with self.assertRaises(ValueError):
            calculate_metrics([1, np.nan], [1, 2])
        with self.assertRaises(ValueError):
            calculate_metrics([1, 2], [1])
        self.assertEqual(calculate_metrics([1, 2], [2, 3])["bias"], 1)
        with self.assertRaisesRegex(ValueError, "no reconocido"):
            get_model("unknown")


if __name__ == "__main__":
    unittest.main()
