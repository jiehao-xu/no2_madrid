"""Actualizar fuentes, integrar historial, emitir pronóstico y conciliar observaciones."""

import argparse
import json
import logging
from pathlib import Path

import pandas as pd

from no2_madrid.ingestion import air_quality as air_ingestion, weather as weather_ingestion, traffic as traffic_ingestion, calendar as calendar_ingestion
from no2_madrid.processing import calendar as calendar_processing
from no2_madrid.processing.utils import PROCESSED_DIR, PROJECT_ROOT
from no2_madrid.processing.incremental import update, read_store, locked, IncrementalProcessor
from no2_madrid.modeling.ledger import forecasts_frame
from no2_madrid.modeling.predict import load_model, forecast_from_files
from no2_madrid.modeling.monitor import run_monitoring
from no2_madrid.modeling.runtime import utc_now, write_status, ForecastUnavailable


LOGGER = logging.getLogger(__name__)


def refresh_and_process(model_path, download=True, processed_dir=PROCESSED_DIR, now=None):
    bundle = load_model(model_path)
    if download:
        air_ingestion.download_realtime()
        weather_ingestion.download_realtime()
        if any(name.startswith("traffic_") for name in bundle["predictors"]):
            traffic_ingestion.download_realtime()
        if not (Path(processed_dir) / "calendar/calendar.parquet").exists():
            calendar_ingestion.download_calendar()
    processing = update(processed_dir, historical=False, now=now)
    return {**bundle["metadata"], "incremental_update": processing}


def update_calendar():
    calendar_ingestion.download_calendar()
    return update(sources=["calendar"], historical=False)


def update_traffic():
    traffic_ingestion.download_realtime()
    return update(sources=["traffic"], historical=False)


def update_historical(source, start_year=2023):
    ingestion = {"air_quality": air_ingestion, "weather": weather_ingestion, "traffic": traffic_ingestion}[source]
    ingestion.download_historical(start_year=start_year, revalidate=True)
    return update(sources=[source], realtime=False)


def build_operational_history(processed_dir, calendar, now, delay):
    with locked(processed_dir):
        processor = IncrementalProcessor(processed_dir)
        processor.bootstrap()
        path, count = processor.integrate(now)
    # La inferencia solo necesita su ventana causal; el almacen conserva todo.
    start = utc_now(now).floor("h") - pd.Timedelta(hours=168 + max(delay + 23, 24))
    history = read_store(path, start=start, end=utc_now(now).floor("h"))
    if history.empty:
        raise ForecastUnavailable("missing_air_quality", "No hay mediciones para construir el historial operativo")
    return path, history


def run_cycle(download=True, *, now=None, processed_dir=PROCESSED_DIR, model_path=None,
              ledger_path=None, monitoring_dir=PROJECT_ROOT / "reports/monitoring"):
    processed_dir = Path(processed_dir)
    model_path = Path(model_path) if model_path is not None else processed_dir / "models/final_24h.joblib"
    ledger_path = Path(ledger_path) if ledger_path is not None else processed_dir / "predictions/forecasts.sqlite"
    status_path = processed_dir / "predictions/latest_cycle.json"
    try:
        metadata = refresh_and_process(model_path, download, processed_dir, now=now)
        instant = utc_now(now)
        calendar_path = processed_dir / "calendar/calendar.parquet"
        if not calendar_path.exists():
            if download:
                calendar_ingestion.download_calendar()
            calendar_processing.process_calendar()
        calendar = pd.read_parquet(calendar_path)
        target_date = (instant.floor("h") + pd.Timedelta(hours=metadata["horizon_hours"])).tz_convert("Europe/Madrid").tz_localize(None).normalize()
        if target_date not in pd.to_datetime(calendar.date).tolist() and download:
            update_calendar()
            calendar = pd.read_parquet(calendar_path)
        path, history = build_operational_history(processed_dir, calendar, instant, metadata["availability_delay_hours"])
        forecast = forecast_from_files(path, calendar_path, model_path, ledger_path, now=instant,
                                       status_path=processed_dir / "predictions/latest_forecast.json")
        targets = pd.to_datetime(forecasts_frame(ledger_path).target_timestamp, utc=True)
        observations = read_store(path, ["timestamp", "no2_mean", "no2_coverage"], hours=targets)
        monitoring = run_monitoring(ledger_path, observations, monitoring_dir, instant)
        result = {"status": forecast["status"], "processing": metadata.get("incremental_update"),
                  "forecast": forecast, "monitoring": monitoring}
    except ForecastUnavailable as error:
        result = {"status": "unavailable", "code": error.code, "reason": str(error)}
    except Exception as error:
        write_status(status_path, {"status": "error", "reason": str(error), "checked_at": utc_now(now).isoformat()})
        LOGGER.exception("Fallo del ciclo operativo; no se emite otro pronóstico")
        raise
    write_status(status_path, result)
    LOGGER.info("Ciclo operativo: %s", result["status"])
    return result


def main():
    from no2_madrid.ingestion.downloader import configure_logging
    configure_logging()
    parser = argparse.ArgumentParser(description="Ejecutar una actualizacion completa y una prediccion de NO2")
    parser.add_argument("--no-download", action="store_true", help="Procesar los snapshots locales sin descargar")
    args = parser.parse_args()
    result = run_cycle(download=not args.no_download)
    print(json.dumps(result, indent=2, ensure_ascii=True))
    if result["status"] == "unavailable":
        raise SystemExit(2)


if __name__ == "__main__":
    main()
