"""Preparación causal y controles de disponibilidad para la inferencia horaria."""

import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

from no2_madrid.features.engineering import build_features
from no2_madrid.processing.schemas import INTEGRATED_COLUMNS, AIR_QUALITY_COLUMNS, WEATHER_COLUMNS, TRAFFIC_HOURLY_COLUMNS


class ForecastUnavailable(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def utc_now(now=None):
    value = pd.Timestamp.now(tz="UTC") if now is None else pd.Timestamp(now)
    if value.tz is None or pd.isna(value):
        raise ValueError("El instante de emisión debe tener zona horaria")
    return value.tz_convert("UTC")


def timestamp_text(value):
    return utc_now(value).isoformat(timespec="microseconds")


def write_status(path, status):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".part")
    temporary.write_text(json.dumps(status, indent=2, ensure_ascii=False, allow_nan=False), encoding="utf-8")
    temporary.replace(path)


def prepare_inference(df, calendar, bundle, now=None, min_history_fraction=.8,
                      max_weather_missing_fraction=.25, max_feature_missing_fraction=.1):
    issued = utc_now(now)
    origin = issued.floor("h")
    metadata = bundle["metadata"]
    horizon, delay = metadata["horizon_hours"], metadata["availability_delay_hours"]
    if not isinstance(horizon, int) or not isinstance(delay, int) or min(horizon, delay) < 1:
        raise ValueError("El artefacto tiene un horizonte o latencia inválidos")
    columns = bundle["predictors"]
    if list(bundle["model"].feature_names_in_) != columns:
        raise ValueError("El artefacto y su lista de variables no coinciden")
    if set(INTEGRATED_COLUMNS) - set(df):
        raise ForecastUnavailable("invalid_schema", "El histórico operativo no contiene el esquema integrado de 30 columnas")
    source = df.copy()
    source["timestamp"] = pd.to_datetime(source.timestamp, utc=True, errors="raise")
    if source.timestamp.isna().any() or source.timestamp.duplicated().any():
        raise ForecastUnavailable("invalid_timestamps", "El histórico contiene fechas nulas o duplicadas")
    if (source.timestamp != source.timestamp.dt.floor("h")).any():
        raise ForecastUnavailable("invalid_timestamps", "Las mediciones deben tener granularidad horaria")
    cutoff = origin - pd.Timedelta(hours=delay)
    lookback = 168 + delay
    if any(name.startswith("traffic_") for name in columns):
        # La media móvil de tráfico usa además la referencia causal de su red.
        lookback = max(lookback, 168 + max(delay + 23, 24))
    start = origin - pd.Timedelta(hours=lookback)
    # Eliminar primero cualquier observación posterior al corte, aunque ya esté publicada.
    source = source.loc[source.timestamp <= cutoff].sort_values("timestamp").set_index("timestamp")
    if source.empty or source.index.min() > start:
        raise ForecastUnavailable("insufficient_history", f"Se necesitan al menos {lookback} horas de historial anterior al origen")
    index = pd.date_range(start, origin, freq="h")
    window = source.reindex(index)
    numeric = AIR_QUALITY_COLUMNS[1:] + WEATHER_COLUMNS[1:] + TRAFFIC_HOURLY_COLUMNS[1:]
    for column in numeric:
        window[column] = pd.to_numeric(window[column], errors="coerce").replace([np.inf, -np.inf], np.nan)
    latest = window.loc[cutoff]
    if pd.isna(latest.no2_mean) or latest.no2_mean < 0:
        available = source.loc[source.no2_mean.notna()].index.max()
        raise ForecastUnavailable("stale_air_quality", f"Falta NO2 válido para {cutoff}; último disponible: {available}")
    if (pd.isna(latest.no2_coverage) or not .8 <= latest.no2_coverage <= 1
        or pd.isna(latest.no2_valid_stations) or latest.no2_valid_stations < 2):
        raise ForecastUnavailable("low_air_coverage", "La última hora de NO2 no alcanza la cobertura mínima del 80%")
    history = window.loc[:cutoff]
    history_fraction = float(history.no2_mean.notna().mean())
    if history_fraction < min_history_fraction:
        raise ForecastUnavailable("poor_history", "Hay demasiadas horas de NO2 ausentes en el historial requerido")
    weather_needed = any(name == "weather_missing_count_lag" or
                         any(name.startswith(f"{variable}_lag_") for variable in WEATHER_COLUMNS[1:]) for name in columns)
    weather_missing = None
    if weather_needed:
        weather_missing = float(latest[WEATHER_COLUMNS[1:]].isna().mean())
        if weather_missing > max_weather_missing_fraction:
            raise ForecastUnavailable("stale_weather", "Falta meteorología reciente suficiente para las variables del modelo")
        weather_history = float(history[WEATHER_COLUMNS[1:]].notna().to_numpy().mean())
        if weather_history < min_history_fraction:
            raise ForecastUnavailable("poor_weather_history", "La cobertura meteorológica histórica es insuficiente")
    target = origin + pd.Timedelta(hours=horizon)
    calendar = calendar.copy()
    calendar["date"] = pd.to_datetime(calendar.date)
    if calendar.date.duplicated().any():
        raise ForecastUnavailable("invalid_calendar", "El calendario contiene fechas duplicadas")
    local_date = target.tz_convert("Europe/Madrid").tz_localize(None).normalize()
    day = calendar.loc[calendar.date == local_date]
    if len(day) != 1 or not day[["is_holiday", "is_working_day"]].isin([0, 1]).all().all():
        raise ForecastUnavailable("unknown_calendar", f"No se conoce el calendario laboral del objetivo {local_date.date()}")
    # Se utiliza el mismo constructor que en entrenamiento; la etiqueta futura no es necesaria.
    window.index.name = "timestamp"
    engineered = build_features(window.reset_index(), horizon, delay, calendar)
    row = engineered.loc[engineered.timestamp == origin]
    X = row.set_index("timestamp")[columns]
    missing_count = int(X.isna().sum().sum())
    if missing_count / len(columns) > max_feature_missing_fraction:
        raise ForecastUnavailable("too_many_missing_features", "Faltan demasiadas variables para emitir una predicción")
    digest = hashlib.sha256(json.dumps(columns).encode())
    digest.update(pd.util.hash_pandas_object(X, index=True).to_numpy().tobytes())
    quality = {"no2_history_fraction": history_fraction, "no2_coverage": float(latest.no2_coverage),
               "no2_valid_stations": int(latest.no2_valid_stations),
               "weather_missing_fraction": weather_missing, "missing_predictors": missing_count,
               "required_history_hours": lookback,
               "latency_status": "Hipótesis de entrenamiento; pendiente de medir latencia real"}
    return X, {"issued_at": issued, "origin_timestamp": origin, "target_timestamp": target,
               "latest_observation_timestamp": cutoff, "horizon_hours": horizon,
               "availability_delay_hours": delay, "input_sha256": digest.hexdigest(),
               "persistence": float(latest.no2_mean), "quality": quality}
