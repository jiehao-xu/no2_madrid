"""Predicción consistente y persistencia del pipeline completo de entrenamiento."""

from pathlib import Path
import argparse
import hashlib
import io
import json
import logging

import joblib
import numpy as np
import pandas as pd


def predict_model(model, X):
    if not isinstance(X, pd.DataFrame) or not X.columns.is_unique:
        raise ValueError("La predicción requiere un DataFrame con columnas únicas")
    columns = list(model.feature_names_in_)
    if set(X.columns) != set(columns):
        raise ValueError("Las columnas de predicción no coinciden con las de entrenamiento")
    values = np.asarray(model.predict(X.loc[:, columns]), dtype=float)
    if not np.isfinite(values).all():
        raise ValueError("El modelo ha producido predicciones no finitas")
    return np.maximum(values, 0.)


def save_model(model, path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".part")
    bundle = {"model": model, "predictors": list(model.feature_names_in_),
              "metadata": model.training_metadata_, "clip_min": 0.}
    joblib.dump(bundle, temporary)
    temporary.replace(path)
    return path


def load_model(path):
    return joblib.load(path)


def predict_from_artifact(path, X):
    bundle = load_model(path)
    return predict_model(bundle["model"], X.loc[:, bundle["predictors"]])


def make_forecast(history, calendar, model_path, ledger_path, *, now=None, status_path=None):
    from threadpoolctl import threadpool_limits
    from no2_madrid.modeling.runtime import prepare_inference, utc_now, timestamp_text, write_status, ForecastUnavailable
    from no2_madrid.modeling.ledger import record_forecast
    issued = utc_now(now)
    # Hash y objeto se obtienen de los mismos bytes, incluso ante un reemplazo del archivo.
    payload = Path(model_path).read_bytes()
    bundle = joblib.load(io.BytesIO(payload))
    model_version = hashlib.sha256(payload).hexdigest()
    try:
        X, context = prepare_inference(history, calendar, bundle, issued)
    except ForecastUnavailable as error:
        result = {"status": "unavailable", "code": error.code, "reason": str(error),
                  "checked_at": timestamp_text(issued), "model_version": model_version}
    else:
        with threadpool_limits(limits=4):
            value = float(predict_model(bundle["model"], X)[0])
        record = {
            key: timestamp_text(context[key]) for key in
            ["issued_at", "origin_timestamp", "target_timestamp", "latest_observation_timestamp"]
        }
        record.update(horizon_hours=context["horizon_hours"],
                      availability_delay_hours=context["availability_delay_hours"],
                      model_version=model_version, model_name=bundle["metadata"].get("model_name", "unknown"),
                      prediction=value, persistence=context["persistence"], predictor_count=len(X.columns),
                      input_sha256=context["input_sha256"], quality=context["quality"])
        saved, inserted = record_forecast(ledger_path, record)
        try:
            from no2_madrid.modeling.explain import save_explanation
            save_explanation(ledger_path, saved, bundle, X, context)
        except Exception:
            # La explicación es auxiliar: nunca elimina un pronóstico ya emitido.
            logging.getLogger(__name__).exception("No se pudo guardar la explicación del pronóstico")
        result = {"status": "issued" if inserted else "already_issued", **saved,
                  "target_madrid": pd.Timestamp(saved["target_timestamp"]).tz_convert("Europe/Madrid").isoformat(),
                  "unit": "ug/m3"}
    if status_path is not None:
        write_status(status_path, result)
    return result


def forecast_from_files(input_path, calendar_path, model_path, ledger_path, *, now=None, status_path=None):
    from contextlib import nullcontext
    from no2_madrid.processing.incremental import read_store, locked
    from no2_madrid.modeling.runtime import utc_now
    bundle = load_model(model_path)
    delay = bundle["metadata"]["availability_delay_hours"]
    end = utc_now(now).floor("h")
    start = end - pd.Timedelta(hours=168 + max(delay + 23, 24))
    # Una lectura de dos meses no debe intercalarse con un escritor del almacén.
    guard = locked(Path(input_path).parent.parent) if Path(input_path).is_dir() else nullcontext()
    with guard:
        history = read_store(input_path, start=start, end=end)
        calendar = pd.read_parquet(calendar_path)
    return make_forecast(history, calendar,
                         model_path, ledger_path, now=now, status_path=status_path)


def main():
    from no2_madrid.processing.utils import PROCESSED_DIR
    parser = argparse.ArgumentParser(description="Emitir y archivar una prediccion horaria de NO2 a 24h")
    parser.add_argument("--input", type=Path, default=PROCESSED_DIR / "integrated/operational")
    parser.add_argument("--calendar", type=Path, default=PROCESSED_DIR / "calendar/calendar.parquet")
    parser.add_argument("--model", type=Path, default=PROCESSED_DIR / "models/final_24h.joblib")
    parser.add_argument("--ledger", type=Path, default=PROCESSED_DIR / "predictions/forecasts.sqlite")
    parser.add_argument("--status", type=Path, default=PROCESSED_DIR / "predictions/latest_forecast.json")
    args = parser.parse_args()
    result = forecast_from_files(args.input, args.calendar, args.model, args.ledger, status_path=args.status)
    print(json.dumps(result, indent=2, ensure_ascii=True))
    if result["status"] == "unavailable":
        raise SystemExit(2)


if __name__ == "__main__":
    main()
