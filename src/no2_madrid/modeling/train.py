"""Entrenamiento temporal reproducible; compara en validación y reserva test."""

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd
from threadpoolctl import threadpool_limits

from no2_madrid.features.engineering import VALIDATION_START, TEST_START
from no2_madrid.modeling.dataset import load_dataset, split_dataset, get_xy, validate_feature_columns
from no2_madrid.modeling.models import get_model
from no2_madrid.modeling.metrics import calculate_metrics
from no2_madrid.modeling.predict import predict_model, save_model
from no2_madrid.processing.utils import PROJECT_ROOT, PROCESSED_DIR, save_parquet


def _check_inputs(X, y, name):
    if not isinstance(X, pd.DataFrame) or X.empty:
        raise ValueError(f"{name}: se requiere un DataFrame no vacío")
    validate_feature_columns(list(X.columns))
    if not isinstance(X.index, pd.DatetimeIndex) or X.index.tz is None:
        raise ValueError(f"{name}: el índice debe contener fechas con zona horaria")
    if X.index.hasnans or not X.index.is_unique or not X.index.is_monotonic_increasing:
        raise ValueError(f"{name}: las fechas deben ser únicas y estar ordenadas")
    if (X.index != X.index.floor("h")).any():
        raise ValueError(f"{name}: se requieren horas completas")
    if isinstance(y, pd.Series) and not y.index.equals(X.index):
        raise ValueError(f"{name}: el objetivo no está alineado con los predictores")
    values = np.asarray(y, dtype=float)
    if values.ndim != 1 or len(values) != len(X) or not np.isfinite(values).all() or (values < 0).any():
        raise ValueError(f"{name}: objetivo vacío, negativo o no finito")
    if not all(pd.api.types.is_numeric_dtype(X[c]) for c in X):
        raise ValueError(f"{name}: los predictores deben ser numéricos")
    if np.isinf(X.to_numpy(dtype=float, na_value=np.nan)).any():
        raise ValueError(f"{name}: hay predictores infinitos")
    return pd.Series(values, index=X.index, name="target_no2")


def _iteration_count(model_name, X, y, parameters, horizon, delay):
    """Parada en el último tramo de train, con purga por tiempo, nunca por filas."""
    duration = X.index.max() - X.index.min()
    tail = min(pd.Timedelta(days=90), duration * .2)
    stop_start = (X.index.max() - tail).ceil("h")
    fit_mask = X.index + pd.Timedelta(hours=horizon + delay) <= stop_start
    stop_mask = X.index >= stop_start
    if fit_mask.sum() < 30 or stop_mask.sum() < 20:
        raise ValueError("No hay suficientes horas para una parada temprana temporal con purga")
    probe = get_model(model_name, **parameters)
    transform = probe[:-1]
    X_fit = transform.fit_transform(X.loc[fit_mask], y.loc[fit_mask])
    X_stop = transform.transform(X.loc[stop_mask])
    estimator = probe.named_steps["model"]
    if model_name == "xgboost":
        estimator.set_params(early_stopping_rounds=30, eval_metric="mae")
        estimator.fit(X_fit, y.loc[fit_mask], eval_set=[(X_stop, y.loc[stop_mask])], verbose=False)
        iterations = int(estimator.best_iteration) + 1
    else:
        estimator.set_params(early_stopping=True, validation_fraction=None,
                             scoring="neg_mean_absolute_error", n_iter_no_change=30)
        estimator.fit(X_fit, y.loc[fit_mask], X_val=X_stop, y_val=y.loc[stop_mask])
        scores = estimator.validation_score_[1:]
        iterations = int(np.argmax(scores)) + 1
    return iterations, {
        "stopping_start_utc": str(X.index[stop_mask].min()),
        "stopping_end_utc": str(X.index[stop_mask].max()),
        "inner_fit_end_utc": str(X.index[fit_mask].max()),
        "inner_fit_samples": int(fit_mask.sum()), "stopping_samples": int(stop_mask.sum()),
        "purged_inner_samples": int((~fit_mask & ~stop_mask).sum()),
        "selected_iterations": iterations,
    }


def _log_training(model, model_name, artifact_path, directory):
    # Solo almacenamiento local, incluso si hay un servidor remoto en el entorno.
    import mlflow
    directory = Path(directory).resolve()
    directory.mkdir(parents=True, exist_ok=True)
    artifact_root = directory / "artifacts"
    artifact_root.mkdir(exist_ok=True)
    uri = f"sqlite:///{(directory / 'mlflow.sqlite').as_posix()}"
    previous_uri = mlflow.get_tracking_uri()
    try:
        mlflow.set_tracking_uri(uri)
        client = mlflow.tracking.MlflowClient(tracking_uri=uri)
        name = f"madrid_air_{model.training_metadata_['horizon_hours']}h"
        experiment = client.get_experiment_by_name(name)
        experiment_id = experiment.experiment_id if experiment else client.create_experiment(
            name, artifact_location=artifact_root.as_uri())
        with mlflow.start_run(experiment_id=experiment_id, run_name=model_name) as run:
            model.training_metadata_["mlflow_run_id"] = run.info.run_id
            mlflow.log_params({"model_name": model_name, "n_features": len(model.feature_names_in_),
                               "horizon_hours": model.training_metadata_["horizon_hours"],
                               "availability_delay_hours": model.training_metadata_["availability_delay_hours"]})
            for split in ["train", "validation"]:
                mlflow.log_metrics({f"{split}_{key}": value for key, value in
                                    model.training_metadata_[f"{split}_metrics"].items() if value is not None})
            mlflow.log_dict(model.training_metadata_, "training_metadata.json")
            if artifact_path is not None:
                mlflow.log_artifact(str(save_model(model, artifact_path)))
    finally:
        mlflow.set_tracking_uri(previous_uri)


def train_model(model_name, X_train, y_train, X_validation, y_validation, *,
                horizon_hours=24, availability_delay_hours=1, model_params=None,
                validation_start=VALIDATION_START, test_start=TEST_START,
                log_to_mlflow=True, tracking_directory=PROJECT_ROOT / "reports/modeling/mlflow",
                artifact_path=None):
    if min(horizon_hours, availability_delay_hours) < 1:
        raise ValueError("Horizonte y retraso deben ser positivos")
    y_train = _check_inputs(X_train, y_train, "train")
    y_validation = _check_inputs(X_validation, y_validation, "validation")
    if list(X_train.columns) != list(X_validation.columns):
        raise ValueError("Train y validación deben tener los mismos predictores y orden")
    horizon = pd.Timedelta(hours=horizon_hours)
    if (X_train.index.max() + horizon >= pd.Timestamp(validation_start)
        or X_validation.index.min() < pd.Timestamp(validation_start)
        or X_validation.index.max() + horizon >= pd.Timestamp(test_start)):
        raise ValueError("Las fechas de entrenamiento/validación invaden otro bloque o el test")
    if X_train.index.max() + pd.Timedelta(hours=horizon_hours + availability_delay_hours) > X_validation.index.min():
        raise ValueError("Falta purga temporal entre las etiquetas de train y el origen de validación")
    parameters = dict(model_params or {})
    stopping = None
    with threadpool_limits(limits=4):
        if model_name in {"histgradient", "xgboost"}:
            iterations, stopping = _iteration_count(model_name, X_train, y_train, parameters,
                                                     horizon_hours, availability_delay_hours)
            if model_name == "xgboost":
                parameters.update(n_estimators=iterations, early_stopping_rounds=None)
            else:
                parameters.update(max_iter=iterations, early_stopping=False)
        model = get_model(model_name, **parameters)
        model.fit(X_train, y_train)
        predictions = predict_model(model, X_validation)
        metrics = calculate_metrics(y_validation, predictions)
        train_metrics = calculate_metrics(y_train, predict_model(model, X_train))
    estimator_params = model.named_steps["model"].get_params(deep=False)
    estimator_params = {
        key: (None if isinstance(value, float) and not np.isfinite(value) else value)
        if value is None or isinstance(value, (str, int, float, bool)) else str(value)
        for key, value in estimator_params.items()
    }
    model.training_metadata_ = {
        "model_name": model_name, "horizon_hours": horizon_hours,
        "availability_delay_hours": availability_delay_hours,
        "train_start_utc": str(X_train.index.min()), "train_end_utc": str(X_train.index.max()),
        "validation_start_utc": str(X_validation.index.min()), "validation_end_utc": str(X_validation.index.max()),
        "predictors": list(X_train.columns), "parameters": estimator_params,
        "early_stopping": stopping, "train_metrics": train_metrics, "validation_metrics": metrics,
        "protocol": "Imputación/escalado ajustados en train; parada temporal interna purgada; refit completo de train; test reservado",
        "clip_min": 0.,
    }
    if log_to_mlflow:
        _log_training(model, model_name, artifact_path, tracking_directory)
    elif artifact_path is not None:
        save_model(model, artifact_path)
    return model, predictions, metrics


def run_training(data_path, manifest_path, output_dir=PROJECT_ROOT / "reports/modeling",
                 model_dir=PROCESSED_DIR / "models", model_names=("ridge", "histgradient", "xgboost"),
                 log_to_mlflow=True):
    df, manifest = load_dataset(data_path, manifest_path)
    train, validation, _ = split_dataset(df, include_test=False)
    X_train, y_train = get_xy(train, manifest["predictors"])
    X_val, y_val = get_xy(validation, manifest["predictors"])
    output_dir, model_dir = Path(output_dir), Path(model_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    horizon = manifest["horizon_hours"]
    delay = manifest["availability_delay_hours"]
    rows, monthly, models = [], [], {}
    baseline = X_val[f"no2_lag_{delay}"]
    rows.append({"model": "persistence", **calculate_metrics(y_val, baseline)})
    for name in model_names:
        print(f"Entrenando {name}: {len(train)} train, {len(validation)} validation", flush=True)
        path = model_dir / f"{name}_{horizon}h.joblib"
        model, predictions, metrics = train_model(
            name, X_train, y_train, X_val, y_val, horizon_hours=horizon,
            availability_delay_hours=delay, validation_start=manifest["validation_start_utc"],
            test_start=manifest["test_start_utc"], log_to_mlflow=log_to_mlflow,
            tracking_directory=output_dir / "mlflow", artifact_path=path)
        rows.append({"model": name, **metrics})
        result = pd.DataFrame({"timestamp": X_val.index,
                               "target_timestamp": X_val.index + pd.Timedelta(hours=horizon),
                               "y_true": y_val.to_numpy(), "y_pred": predictions, "horizon": horizon})
        save_parquet(result, output_dir / f"{name}_validation.parquet")
        for month, group in result.groupby(result.target_timestamp.dt.strftime("%Y-%m")):
            monthly.append({"model": name, "month": month,
                            **calculate_metrics(group.y_true, group.y_pred)})
        models[name] = {"artifact": str(path), "training": model.training_metadata_}
    comparison = pd.DataFrame(rows).sort_values("mae")
    comparison.to_csv(output_dir / "validation_metrics.csv", index=False)
    pd.DataFrame(monthly).to_csv(output_dir / "validation_monthly_metrics.csv", index=False)
    summary = {
        "horizon_hours": horizon, "availability_delay_hours": delay,
        "rows": {"train": len(train), "validation": len(validation)},
        "source_sha256": hashlib.sha256(Path(data_path).read_bytes()).hexdigest(),
        "manifest_sha256": hashlib.sha256(Path(manifest_path).read_bytes()).hexdigest(),
        "comparison": comparison.to_dict(orient="records"), "models": models,
        "test_policy": "No se utiliza test para entrenar, parar, seleccionar ni evaluar",
        "comparison_policy": "Mismas filas elegibles de 2025 para todos; persistencia recalculada sobre esas filas",
    }
    (output_dir / "training_summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False, allow_nan=False), encoding="utf-8")
    print(comparison.to_string(index=False), flush=True)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=PROCESSED_DIR / "features/features_24h.parquet")
    parser.add_argument("--manifest", type=Path, default=PROCESSED_DIR / "features/manifest_24h.json")
    parser.add_argument("--output", type=Path, default=PROJECT_ROOT / "reports/modeling")
    parser.add_argument("--model-dir", type=Path, default=PROCESSED_DIR / "models")
    parser.add_argument("--models", nargs="+", choices=["ridge", "histgradient", "xgboost"],
                        default=["ridge", "histgradient", "xgboost"])
    parser.add_argument("--no-mlflow", action="store_true")
    args = parser.parse_args()
    run_training(args.input, args.manifest, args.output, args.model_dir, args.models,
                 log_to_mlflow=not args.no_mlflow)


if __name__ == "__main__":
    main()
