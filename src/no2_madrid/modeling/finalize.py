"""Reajuste con desarrollo y evaluación del modelo congelado, sin reselección."""

import json
from pathlib import Path

import numpy as np
import pandas as pd
from threadpoolctl import threadpool_limits

from no2_madrid.modeling.dataset import load_dataset, split_dataset, get_xy
from no2_madrid.modeling.evaluate import evaluate_model
from no2_madrid.modeling.metrics import calculate_metrics
from no2_madrid.modeling.models import get_model
from no2_madrid.modeling.predict import save_model, load_model, predict_model
from no2_madrid.modeling.train import _iteration_count, _log_training
from no2_madrid.modeling.tuning import development_frame, frame_hash, file_hash, write_json


def fit_final(development, manifest, selected, artifact_path, log_to_mlflow, tracking_directory):
    columns = selected["predictors"]
    X, y = get_xy(development, columns)
    horizon, delay = manifest["horizon_hours"], manifest["availability_delay_hours"]
    test_start = pd.Timestamp(manifest["test_start_utc"])
    if (development.target_timestamp + pd.Timedelta(hours=delay) > test_start).any():
        raise ValueError("El reajuste final invade datos no disponibles al empezar test")
    name = selected["candidate"]["model"]
    parameters = dict(selected["candidate"]["parameters"])
    with threadpool_limits(limits=4):
        iterations, stopping = _iteration_count(name, X, y, parameters, horizon, delay)
        if name == "xgboost":
            parameters.update(n_estimators=iterations, early_stopping_rounds=None)
        else:
            parameters.update(max_iter=iterations, early_stopping=False)
        model = get_model(name, **parameters)
        model.fit(X, y)
        train_metrics = calculate_metrics(y, predict_model(model, X))
    model.training_metadata_ = {
        "model_name": name, "horizon_hours": horizon, "availability_delay_hours": delay,
        "predictors": columns, "feature_group": selected["candidate"]["feature_group"],
        "candidate_id": selected["candidate"]["candidate_id"], "parameters": parameters,
        "train_start_utc": str(X.index.min()), "train_end_utc": str(X.index.max()),
        "train_label_end_utc": str(development.target_timestamp.max()),
        "train_metrics": train_metrics,
        "validation_metrics": {key: selected[key] for key in ["mae", "rmse", "r2", "bias", "samples"]},
        "validation_scope": "Predicciones fuera de muestra de 2024–2025 usadas para selección; no test final",
        "early_stopping": stopping, "development_sha256": frame_hash(development),
        "high_no2_threshold": float(y.quantile(.95)),
        "protocol": "Selección por CV anterior a 2026; reajuste de imputación y modelo con 2023–2025; sin test",
        "clip_min": 0.,
    }
    if log_to_mlflow:
        _log_training(model, f"final_{name}", artifact_path, tracking_directory)
    else:
        save_model(model, artifact_path)
    return model


def _comparison(actual, predictions):
    return pd.DataFrame([{"model": name, **calculate_metrics(actual, values)}
                         for name, values in predictions.items()])


def evaluate_once(artifact_path, selection_path, test, manifest, output_dir, source_labels=None):
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    selection = json.loads(Path(selection_path).read_text(encoding="utf-8"))
    if selection.get("status") != "frozen_before_test":
        raise ValueError("La selección debe estar congelada antes de abrir test")
    horizon, delay = manifest["horizon_hours"], manifest["availability_delay_hours"]
    if selection["horizon_hours"] != horizon or selection["availability_delay_hours"] != delay:
        raise ValueError("El horizonte o la latencia no coinciden con el modelo congelado")
    artifact_sha = file_hash(artifact_path)
    if artifact_sha != selection["artifact_sha256"]:
        raise ValueError("El artefacto ha cambiado después de congelar la selección")
    identity = {"model_sha256": artifact_sha, "selection_sha256": file_hash(selection_path),
                "test_sha256": frame_hash(test),
                "horizon_hours": horizon, "availability_delay_hours": delay,
                "test_start_utc": manifest["test_start_utc"],
                "reference_sha256": frame_hash(source_labels.rename("no2").rename_axis("timestamp").reset_index())
                if source_labels is not None else None}
    result_path = output_dir / "test_evaluation.json"
    marker = output_dir / "test_evaluation_started.json"
    for path in [result_path, marker]:
        if path.exists():
            cached = json.loads(path.read_text(encoding="utf-8"))
            if cached["identity"] != identity:
                raise ValueError("El test ya se abrió con otra selección o datos; no se permite reevaluar otro modelo")
            if path == result_path:
                return cached
    start = pd.Timestamp(manifest["test_start_utc"])
    if test.empty or (test.timestamp < start).any() or (test.target_timestamp < start).any():
        raise ValueError("La evaluación final solo admite el bloque de test declarado")
    if not (test.target_timestamp - test.timestamp == pd.Timedelta(hours=horizon)).all():
        raise ValueError("Horizonte incorrecto en test")
    X, y = get_xy(test, selection["predictors"])
    write_json(marker, {"identity": identity, "status": "opened_with_frozen_model"})
    model = load_model(artifact_path)["model"]
    with threadpool_limits(limits=4):
        predictions, metrics = evaluate_model(model, X, y, horizon)
    persistence = test.set_index("timestamp")[f"no2_lag_{delay}"].reindex(X.index).to_numpy()
    predictions["persistence"] = persistence
    prediction_path = output_dir / "test_predictions.parquet"
    temporary = prediction_path.with_suffix(".parquet.part")
    predictions.to_parquet(temporary, index=False)
    temporary.replace(prediction_path)
    primary = _comparison(y, {"selected_model": predictions.y_pred.to_numpy(), "persistence": persistence})
    primary.to_csv(output_dir / "test_metrics.csv", index=False)
    baseline_values = {"selected_model": predictions.y_pred.to_numpy(), "persistence": persistence}
    if source_labels is not None:
        for period in [48, 168]:
            times = pd.DatetimeIndex(predictions.target_timestamp) - pd.Timedelta(hours=period)
            if (times > X.index - pd.Timedelta(hours=delay)).any():
                raise ValueError("La referencia estacional utilizaría datos futuros")
            baseline_values[f"seasonal_{period}h"] = source_labels.reindex(times).to_numpy()
    reference = pd.DataFrame(baseline_values)
    common = reference.notna().all(axis=1).to_numpy()
    empty_metrics = pd.DataFrame(columns=["model", "mae", "rmse", "r2", "bias", "samples"])
    common_metrics = _comparison(y.to_numpy()[common], {name: values[common] for name, values in baseline_values.items()}) if common.any() else empty_metrics.copy()
    common_metrics.to_csv(output_dir / "test_common_baselines.csv", index=False)

    monthly = []
    for month, group in predictions.groupby(predictions.target_timestamp.dt.strftime("%Y-%m")):
        for name, column in [("selected_model", "y_pred"), ("persistence", "persistence")]:
            monthly.append({"month_utc": month, "model": name,
                            **calculate_metrics(group.y_true, group[column])})
    pd.DataFrame(monthly).to_csv(output_dir / "test_monthly_metrics.csv", index=False)
    threshold = selection["high_no2_threshold"]
    high = predictions.y_true >= threshold
    high_metrics = _comparison(predictions.loc[high, "y_true"], {
        "selected_model": predictions.loc[high, "y_pred"],
        "persistence": predictions.loc[high, "persistence"]}) if high.any() else empty_metrics.copy()
    high_metrics.to_csv(output_dir / "test_high_no2_metrics.csv", index=False)

    difference = pd.Series((predictions.y_pred - predictions.y_true).abs().to_numpy()
                           - (predictions.persistence - predictions.y_true).abs().to_numpy(), index=X.index)
    blocks = difference.resample("7D").agg(["sum", "count"])
    blocks = blocks[blocks["count"] > 0]
    bootstrap = None
    if len(blocks) >= 2:
        rng = np.random.default_rng(42)
        draws = rng.integers(0, len(blocks), size=(2000, len(blocks)))
        deltas = blocks["sum"].to_numpy()[draws].sum(axis=1) / blocks["count"].to_numpy()[draws].sum(axis=1)
        bootstrap = {"delta_mae_model_minus_persistence": float(difference.mean()),
                     "ci95_lower": float(np.quantile(deltas, .025)),
                     "ci95_upper": float(np.quantile(deltas, .975)),
                     "block_days": 7, "resamples": 2000, "seed": 42}
    result = {"identity": identity, "model": selection["model"], "feature_group": selection["feature_group"],
              "feature_count": len(selection["predictors"]), "metrics": metrics,
              "comparison": primary.to_dict(orient="records"),
              "common_baselines": common_metrics.to_dict(orient="records"),
              "high_no2_threshold_development_p95": threshold,
              "high_no2_metrics": high_metrics.to_dict(orient="records"),
              "weekly_block_bootstrap": bootstrap,
              "start_origin_utc": str(X.index.min()), "end_target_utc": str(predictions.target_timestamp.max()),
              "policy": "Una selección congelada; el resultado no modifica modelo, variables ni parámetros"}
    write_json(result_path, result)
    return result


def finalize(data_path, manifest_path, search, output_dir, artifact_path, log_to_mlflow=True):
    output_dir, artifact_path = Path(output_dir), Path(artifact_path)
    df, manifest = load_dataset(data_path, manifest_path)
    development = development_frame(df, manifest)
    if frame_hash(development) != search["protocol"]["development_sha256"]:
        raise ValueError("Los datos de desarrollo han cambiado desde la búsqueda")
    selection_path = output_dir / "frozen_selection.json"
    if selection_path.exists():
        selection = json.loads(selection_path.read_text(encoding="utf-8"))
        if (selection["search_signature"] != search["signature"]
            or selection["source_sha256"] != file_hash(data_path)
            or selection["manifest_sha256"] != file_hash(manifest_path)
            or selection["artifact_sha256"] != file_hash(artifact_path)):
            raise ValueError("La selección congelada no coincide; no se permite modificarla después de abrir test")
    else:
        chosen = search["selected"]
        model = fit_final(development, manifest, chosen, artifact_path, log_to_mlflow, output_dir / "mlflow")
        selection = {
            "search_signature": search["signature"], "candidate_id": chosen["candidate"]["candidate_id"],
            "horizon_hours": manifest["horizon_hours"],
            "availability_delay_hours": manifest["availability_delay_hours"],
            "model": chosen["candidate"]["model"], "feature_group": chosen["candidate"]["feature_group"],
            "predictors": chosen["predictors"], "parameters": model.training_metadata_["parameters"],
            "selected_iterations": model.training_metadata_["early_stopping"]["selected_iterations"],
            "selection_rule": search["selection_rule"],
            "cv_metrics": {key: chosen[key] for key in ["mae", "rmse", "r2", "bias", "samples"]},
            "development_samples": len(development),
            "development_label_end_utc": str(development.target_timestamp.max()),
            "high_no2_threshold": model.training_metadata_["high_no2_threshold"],
            "artifact": str(artifact_path.resolve()), "artifact_sha256": file_hash(artifact_path),
            "source_sha256": file_hash(data_path), "manifest_sha256": file_hash(manifest_path),
            "frozen_at_madrid": pd.Timestamp.now(tz="Europe/Madrid").isoformat(),
            "mlflow_run_id": model.training_metadata_.get("mlflow_run_id"),
            "status": "frozen_before_test",
        }
        write_json(selection_path, selection)
    # Test se extrae únicamente después de seleccionar, reajustar y guardar.
    _, _, test = split_dataset(df, include_test=True)
    labels = df.set_index("target_timestamp").target_no2
    evaluation = evaluate_once(artifact_path, selection_path, test, manifest, output_dir, labels)
    summary = {"selection": selection, "test": evaluation}
    write_json(output_dir / "final_summary.json", summary)
    if log_to_mlflow and selection.get("mlflow_run_id"):
        from mlflow.tracking import MlflowClient
        uri = f"sqlite:///{(output_dir / 'mlflow/mlflow.sqlite').resolve().as_posix()}"
        client = MlflowClient(tracking_uri=uri)
        for key, value in evaluation["metrics"].items():
            if value is not None:
                client.log_metric(selection["mlflow_run_id"], f"test_{key}", value)
        for path in [selection_path, output_dir / "test_evaluation.json", output_dir / "cv_results.csv"]:
            client.log_artifact(selection["mlflow_run_id"], str(path.resolve()))
    from no2_madrid.analysis.model_report import write_model_report
    write_model_report(search, selection, evaluation, output_dir)
    print(json.dumps({"selected_model": selection["model"], "variables": len(selection["predictors"]),
                      "cv_mae": selection["cv_metrics"]["mae"], "test": evaluation["comparison"]},
                     indent=2, ensure_ascii=True), flush=True)
    return summary
