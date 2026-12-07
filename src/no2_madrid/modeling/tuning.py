"""Selección temporal de hiperparámetros y fuentes, antes de abrir el test."""

import hashlib
import json
from concurrent.futures import ProcessPoolExecutor, as_completed
from importlib.metadata import version
from pathlib import Path

import numpy as np
import pandas as pd

from no2_madrid.modeling.dataset import get_xy, load_dataset
from no2_madrid.modeling.metrics import calculate_metrics
from no2_madrid.modeling.train import train_model
from no2_madrid.processing.schemas import WEATHER_COLUMNS
from no2_madrid.processing.utils import PROJECT_ROOT, PROCESSED_DIR


SEARCH_VERSION = "calendar-cv-v1"
_WORKER = {}


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".part")
    temporary.write_text(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False), encoding="utf-8")
    temporary.replace(path)


def frame_hash(frame):
    digest = hashlib.sha256(json.dumps(list(frame.columns)).encode())
    digest.update(pd.util.hash_pandas_object(frame, index=False).to_numpy().tobytes())
    return digest.hexdigest()


def file_hash(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def feature_groups(predictors):
    weather = {name for name in predictors if name == "weather_missing_count_lag" or
               any(name.startswith(f"{variable}_lag_") for variable in WEATHER_COLUMNS[1:])}
    traffic = {name for name in predictors if name.startswith("traffic_")}
    base = set(predictors) - weather - traffic
    return {
        "air_calendar": [name for name in predictors if name in base],
        "air_calendar_weather": [name for name in predictors if name in base | weather],
        "air_calendar_traffic": [name for name in predictors if name in base | traffic],
        "all": list(predictors),
    }


def development_frame(df, manifest):
    """Reunir 2023–2025 y recuperar la purga interna de 2024/25, sin cruzar test."""
    delay = manifest["availability_delay_hours"]
    test_start = pd.Timestamp(manifest["test_start_utc"])
    warmup_end = df.timestamp.min() + pd.Timedelta(hours=168 + delay)
    valid = (df.target_no2.notna() & df[f"no2_lag_{delay}"].notna()
             & (df.timestamp >= warmup_end)
             & (df.target_timestamp + pd.Timedelta(hours=delay) <= test_start))
    result = df.loc[valid].copy().sort_values("timestamp").reset_index(drop=True)
    result["eligible"] = True
    if result.empty or (result.target_timestamp >= test_start).any():
        raise ValueError("El desarrollo debe contener objetivos estrictamente anteriores al test")
    return result


def temporal_folds(test_start):
    boundaries = ["2024-01-01", "2024-07-01", "2025-01-01", "2025-07-01", "2026-01-01"]
    folds = [{"name": f"{start[:4]}_H{1 if start[5:7] == '01' else 2}",
              "start": str(pd.Timestamp(start, tz="UTC")),
              "end": str(pd.Timestamp(end, tz="UTC"))}
             for start, end in zip(boundaries[:-1], boundaries[1:])]
    if pd.Timestamp(folds[-1]["end"]) > pd.Timestamp(test_start):
        raise ValueError("La validación progresiva invade el test")
    return folds


def fold_frames(development, fold, delay):
    start, end = pd.Timestamp(fold["start"]), pd.Timestamp(fold["end"])
    train = development.loc[development.target_timestamp + pd.Timedelta(hours=delay) <= start].copy()
    validation = development.loc[(development.timestamp >= start) & (development.target_timestamp < end)].copy()
    if train.empty or validation.empty:
        raise ValueError(f"La ventana {fold['name']} no tiene suficiente histórico")
    return train, validation


def candidates():
    # Búsqueda acotada y predefinida; incluye las configuraciones iniciales.
    xgb = [
        {"max_depth": 6, "learning_rate": .05, "reg_lambda": 1., "min_child_weight": 5},
        {"max_depth": 3, "learning_rate": .05, "reg_lambda": 1., "min_child_weight": 5},
        {"max_depth": 4, "learning_rate": .05, "reg_lambda": 5., "min_child_weight": 5},
        {"max_depth": 4, "learning_rate": .03, "reg_lambda": 5., "min_child_weight": 10},
        {"max_depth": 4, "learning_rate": .08, "reg_lambda": 5., "min_child_weight": 5},
        {"max_depth": 6, "learning_rate": .03, "reg_lambda": 5., "min_child_weight": 10},
    ]
    hist = [
        {"max_leaf_nodes": 31, "max_depth": 6, "l2_regularization": 1., "learning_rate": .05},
        {"max_leaf_nodes": 15, "max_depth": 4, "l2_regularization": 5., "learning_rate": .05},
        {"max_leaf_nodes": 31, "max_depth": 6, "l2_regularization": 5., "learning_rate": .03},
    ]
    result = []
    for model_name, configurations in [("xgboost", xgb), ("histgradient", hist)]:
        for number, configuration in enumerate(configurations):
            params = {**configuration, ("n_estimators" if model_name == "xgboost" else "max_iter"): 600}
            for group in ["air_calendar", "air_calendar_weather", "air_calendar_traffic", "all"]:
                result.append({"candidate_id": f"{model_name}_{number:02}_{group}",
                               "model": model_name, "feature_group": group, "parameters": params})
    return result


def score_candidate(development, manifest, candidate, folds, groups, cache_dir, signature):
    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    path = cache_dir / f"{candidate['candidate_id']}.json"
    prediction_path = cache_dir / f"{candidate['candidate_id']}.parquet"
    if path.exists() and prediction_path.exists():
        cached = json.loads(path.read_text(encoding="utf-8"))
        if cached["signature"] == signature and cached["candidate"] == candidate:
            return cached
    columns = groups[candidate["feature_group"]]
    horizon, delay = manifest["horizon_hours"], manifest["availability_delay_hours"]
    fold_results, predictions = [], []
    for fold in folds:
        train, validation = fold_frames(development, fold, delay)
        X, y = get_xy(train, columns)
        Xv, yv = get_xy(validation, columns)
        model, predicted, metrics = train_model(
            candidate["model"], X, y, Xv, yv, model_params=candidate["parameters"],
            horizon_hours=horizon, availability_delay_hours=delay,
            validation_start=fold["start"], test_start=fold["end"], log_to_mlflow=False)
        persistence = validation.set_index("timestamp")[f"no2_lag_{delay}"].reindex(Xv.index)
        baseline = calculate_metrics(yv, persistence)
        threshold = float(y.quantile(.95))
        high = yv >= threshold
        high_metrics = calculate_metrics(yv.loc[high], predicted[high]) if high.any() else None
        fold_results.append({"fold": fold["name"], **metrics, "train_samples": len(train),
                             "baseline_mae": baseline["mae"], "baseline_rmse": baseline["rmse"],
                             "high_threshold_train": threshold,
                             "high_mae": high_metrics["mae"] if high_metrics else None,
                             "high_samples": int(high.sum()),
                             "early_stopping": model.training_metadata_["early_stopping"],
                             "train_origin_end": str(X.index.max()),
                             "train_label_end": str(train.target_timestamp.max()),
                             "validation_origin_start": str(Xv.index.min()),
                             "validation_label_end": str(validation.target_timestamp.max())})
        predictions.append(pd.DataFrame({"timestamp": Xv.index,
                                         "target_timestamp": Xv.index + pd.Timedelta(hours=horizon),
                                         "y_true": yv.to_numpy(), "y_pred": predicted,
                                         "persistence": persistence.to_numpy(), "fold": fold["name"]}))
    predictions = pd.concat(predictions, ignore_index=True)
    if predictions.timestamp.duplicated().any():
        raise ValueError("Se solapan ventanas de validación")
    metrics = calculate_metrics(predictions.y_true, predictions.y_pred)
    baseline = calculate_metrics(predictions.y_true, predictions.persistence)
    result = {"signature": signature, "candidate": candidate, "feature_count": len(columns),
              "predictors": columns, **metrics, "fold_mae_std": float(np.std([f["mae"] for f in fold_results])),
              "baseline_mae": baseline["mae"], "improvement_pct": 100 * (1 - metrics["mae"] / baseline["mae"]),
              "folds": fold_results, "predictions": str(prediction_path.resolve())}
    temporary = prediction_path.with_suffix(".parquet.part")
    predictions.to_parquet(temporary, index=False)
    temporary.replace(prediction_path)
    write_json(path, result)
    return result


def choose_candidate(results, tolerance=.01):
    if not results or not 0 <= tolerance < 1:
        raise ValueError("No hay resultados válidos o la tolerancia es incorrecta")
    best = min(row["mae"] for row in results)
    eligible = [row for row in results if row["mae"] <= best * (1 + tolerance)]
    return min(eligible, key=lambda row: (row["feature_count"], row["mae"], row["rmse"], row["candidate"]["candidate_id"]))


def _init_worker(path, manifest, folds, groups, cache_dir, signature):
    _WORKER.update(development=pd.read_parquet(path), manifest=manifest, folds=folds,
                   groups=groups, cache_dir=cache_dir, signature=signature)


def _worker_score(candidate):
    return score_candidate(candidate=candidate, **_WORKER)


def run_search(data_path, manifest_path, output_dir=PROJECT_ROOT / "reports/modeling/tuning", workers=2):
    if workers < 1:
        raise ValueError("workers debe ser positivo")
    df, manifest = load_dataset(data_path, manifest_path)
    development = development_frame(df, manifest)
    groups, choices = feature_groups(manifest["predictors"]), candidates()
    folds = temporal_folds(manifest["test_start_utc"])
    protocol = {"version": SEARCH_VERSION, "development_sha256": frame_hash(development),
                "horizon": manifest["horizon_hours"], "delay": manifest["availability_delay_hours"],
                "groups": groups, "candidates": choices, "folds": folds,
                "selection_tolerance": .01,
                "versions": {name: version(name) for name in ["scikit-learn", "xgboost", "pandas", "numpy"]}}
    signature = hashlib.sha256(json.dumps(protocol, sort_keys=True).encode()).hexdigest()
    output_dir = Path(output_dir)
    cache_dir = output_dir / "searches" / signature[:16]
    cache_dir.mkdir(parents=True, exist_ok=True)
    snapshot = PROCESSED_DIR / "tuning" / f"development_{signature[:16]}.parquet"
    snapshot.parent.mkdir(parents=True, exist_ok=True)
    development.to_parquet(snapshot, index=False)
    write_json(cache_dir / "protocol.json", protocol)
    results = []
    if workers == 1:
        for candidate in choices:
            result = score_candidate(development, manifest, candidate, folds, groups, cache_dir, signature)
            results.append(result)
            print(f"CV {len(results)}/{len(choices)} {candidate['candidate_id']}: MAE {result['mae']:.4f}", flush=True)
    else:
        with ProcessPoolExecutor(max_workers=workers, initializer=_init_worker,
                                 initargs=(snapshot, manifest, folds, groups, cache_dir, signature)) as executor:
            futures = {executor.submit(_worker_score, candidate): candidate for candidate in choices}
            for future in as_completed(futures):
                result = future.result()
                results.append(result)
                print(f"CV {len(results)}/{len(choices)} {result['candidate']['candidate_id']}: MAE {result['mae']:.4f}", flush=True)
    results.sort(key=lambda result: result["candidate"]["candidate_id"])
    chosen = choose_candidate(results)
    rows = [{"candidate_id": row["candidate"]["candidate_id"], "model": row["candidate"]["model"],
             "feature_group": row["candidate"]["feature_group"], "feature_count": row["feature_count"],
             **{name: row[name] for name in ["mae", "rmse", "r2", "bias", "samples", "fold_mae_std", "improvement_pct"]}}
            for row in results]
    table = pd.DataFrame(rows).sort_values(["mae", "feature_count"])
    table.to_csv(output_dir / "cv_results.csv", index=False)
    best_groups = table.loc[table.groupby(["model", "feature_group"]).mae.idxmin()].sort_values(["model", "feature_count"])
    best_groups.to_csv(output_dir / "feature_groups.csv", index=False)
    fold_rows = [{"candidate_id": row["candidate"]["candidate_id"],
                  "model": row["candidate"]["model"], "feature_group": row["candidate"]["feature_group"],
                  **{key: value for key, value in fold.items() if key != "early_stopping"}}
                 for row in results for fold in row["folds"]]
    pd.DataFrame(fold_rows).to_csv(output_dir / "cv_folds.csv", index=False)
    search = {"signature": signature, "protocol": protocol, "candidate_count": len(results),
              "development_samples": len(development), "selected": chosen,
              "absolute_best_mae": float(table.mae.min()),
              "selection_rule": "Entre candidatos a menos del 1% del mejor MAE ponderado, elegir menos predictores; luego MAE y RMSE",
              "test_policy": "No se utiliza test en la búsqueda; los workers solo reciben el snapshot de desarrollo"}
    write_json(output_dir / "search_summary.json", search)
    print(f"Seleccionado por CV: {chosen['candidate']['candidate_id']} ({chosen['feature_count']} variables)", flush=True)
    return search
