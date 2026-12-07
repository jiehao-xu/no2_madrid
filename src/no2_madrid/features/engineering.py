"""Variables causales para predecir NO2 a un horizonte horario explícito."""

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from no2_madrid.processing.schemas import CALENDAR_COLUMNS, WEATHER_COLUMNS, TRAFFIC_HOURLY_COLUMNS
from no2_madrid.processing.utils import PROCESSED_DIR, save_parquet


VALIDATION_START = pd.Timestamp("2025-01-01", tz="UTC")
TEST_START = pd.Timestamp("2026-01-01", tz="UTC")
METADATA = ["timestamp", "target_timestamp", "split", "eligible", "target_no2"]


def hourly_frame(df):
    df = df.copy()
    df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True)
    if df.timestamp.isna().any() or df.timestamp.duplicated().any():
        raise ValueError("Se requieren timestamps únicos y no nulos")
    df = df.sort_values("timestamp").set_index("timestamp")
    if len(df) < 2 or not (df.index.to_series().diff().iloc[1:] == pd.Timedelta(hours=1)).all():
        raise ValueError("Se requiere una serie continua de horas UTC")
    return df


def split_at(timestamps):
    return np.where(timestamps < VALIDATION_START, "train",
                    np.where(timestamps < TEST_START, "validation", "test"))


def traffic_reliability(sensor_counts):
    """Referencia causal de recuento; no es cobertura sobre un inventario fijo."""
    reference = sensor_counts.shift(1).rolling(168, min_periods=24).median()
    relative = sensor_counts / reference.where(reference > 0)
    low_count = relative < .5
    return relative, low_count


def build_features(df, horizon=24, availability_delay=1, calendar=None):
    """Origen t, objetivo t+h; observaciones disponibles hasta t-delay.

    El retraso de una hora es una hipótesis conservadora configurable, no una
    latencia de publicación medida. Ninguna ventana utiliza observaciones futuras.
    """
    if horizon < 1 or availability_delay < 1:
        raise ValueError("El horizonte y el retraso deben ser horas positivas")
    source = hourly_frame(df)
    relative_sensors, low_sensors = traffic_reliability(source.traffic_valid_sensors)
    # Una media basada en una fracción mínima de la red reciente puede dejar de
    # representar Madrid. Conservar el recuento y señalar la imputación posterior.
    source.loc[low_sensors, TRAFFIC_HOURLY_COLUMNS[1:-1]] = np.nan
    target_times = source.index + pd.Timedelta(hours=horizon)
    target_local = target_times.tz_convert("Europe/Madrid")
    y = source.no2_mean
    columns = {}
    for lag in sorted({availability_delay, 2, 3, 6, 12, 24, 48, 168}):
        if lag >= availability_delay:
            columns[f"no2_lag_{lag}"] = y.shift(lag)

    history = y.shift(availability_delay)
    for window in [3, 6, 24, 168]:
        rolling = history.rolling(window, min_periods=max(2, window // 2))
        for statistic in ["mean", "std", "min", "max"]:
            columns[f"no2_rolling_{statistic}_{window}"] = getattr(rolling, statistic)()
        columns[f"no2_rolling_valid_fraction_{window}"] = (
            history.notna().astype(float).rolling(window, min_periods=window).mean()
        )

    for column in WEATHER_COLUMNS[1:]:
        for lag in sorted({availability_delay, max(24, availability_delay)}):
            columns[f"{column}_lag_{lag}"] = source[column].shift(lag)

    for variable in ["intensity", "occupancy", "load"]:
        name = f"traffic_{variable}_mean"
        for lag in sorted({availability_delay, max(3, availability_delay), max(24, availability_delay)}):
            columns[f"{name}_lag_{lag}"] = source[name].shift(lag)
        columns[f"traffic_{variable}_std_lag_{availability_delay}"] = source[
            f"traffic_{variable}_std"].shift(availability_delay)
        columns[f"traffic_{variable}_rolling_mean_24"] = source[name].shift(
            availability_delay).rolling(24, min_periods=12).mean()

    for column in ["no2_std", "no2_valid_stations", "no2_coverage", "traffic_valid_sensors"]:
        columns[f"{column}_lag_{availability_delay}"] = source[column].shift(availability_delay)
    columns["no2_range_lag"] = (source.no2_max - source.no2_min).shift(availability_delay)
    columns["no2_change_24"] = history - y.shift(availability_delay + 24)
    columns["no2_change_168"] = history - y.shift(availability_delay + 168)

    hour = target_local.hour.to_numpy()
    weekday = target_local.day_of_week.to_numpy()
    # El denominador varía en años bisiestos.
    year_length = np.where(target_local.is_leap_year, 366., 365.)
    for name, value, period in [
        ("target_hour", hour, 24), ("target_weekday", weekday, 7),
        ("target_day_of_year", target_local.day_of_year.to_numpy() - 1, year_length),
    ]:
        columns[f"{name}_sin"] = np.sin(2 * np.pi * value / period)
        columns[f"{name}_cos"] = np.cos(2 * np.pi * value / period)
    columns["target_year_offset"] = target_local.year.to_numpy() - 2023
    columns["target_is_weekend"] = (weekday >= 5).astype(float)

    if calendar is None:
        calendar = source.reset_index()[CALENDAR_COLUMNS].drop_duplicates("date")
    calendar = calendar.copy()
    calendar["date"] = pd.to_datetime(calendar["date"])
    if calendar.date.duplicated().any():
        raise ValueError("Fechas duplicadas en el calendario")
    local_dates = target_local.tz_localize(None).normalize()
    known_calendar = calendar.set_index("date").reindex(local_dates)
    for name in ["is_holiday", "is_working_day"]:
        columns[f"target_{name}"] = known_calendar[name].to_numpy(dtype=float, na_value=np.nan)

    columns["weather_missing_count_lag"] = source[WEATHER_COLUMNS[1:]].shift(
        availability_delay).isna().sum(axis=1)
    traffic_names = [f"traffic_{v}_mean" for v in ["intensity", "occupancy", "load"]]
    columns["traffic_missing_count_lag"] = source[traffic_names].shift(
        availability_delay).isna().sum(axis=1)
    columns["traffic_relative_sensor_count_lag"] = relative_sensors.shift(availability_delay)
    columns["traffic_low_sensor_count_lag"] = low_sensors.shift(availability_delay).astype(float)

    result = pd.DataFrame(columns, index=source.index).astype(float)
    result = result.replace([np.inf, -np.inf], np.nan)
    result["target_timestamp"] = target_times
    origin_split = split_at(source.index)
    label_split = split_at(target_times)
    result["split"] = np.where(origin_split == label_split, origin_split, "purged")
    result["target_no2"] = y.reindex(target_times).to_numpy()
    warmup = source.index >= source.index.min() + pd.Timedelta(hours=168 + availability_delay)
    result["eligible"] = (warmup & result.target_no2.notna() & history.notna()
                          & (result["split"] != "purged"))
    return result.reset_index()


def prepare_features(df, output_dir, horizon=24, availability_delay=1, calendar=None):
    output_dir = Path(output_dir)
    frame = build_features(df, horizon, availability_delay, calendar)
    predictors = [name for name in frame if name not in METADATA]
    train_mask = (frame["split"] == "train") & frame.eligible
    if not train_mask.any():
        raise ValueError("No hay filas de entrenamiento elegibles anteriores a 2025")
    medians = frame.loc[train_mask, predictors].median()
    all_missing = medians.index[medians.isna()].tolist()
    medians = medians.fillna(0.)
    save_parquet(frame, output_dir / f"features_{horizon}h.parquet")
    counts = {}
    for split in ["train", "validation", "test"]:
        subset = frame.loc[(frame["split"] == split) & frame.eligible].copy()
        subset[predictors] = subset[predictors].fillna(medians)
        save_parquet(subset, output_dir / f"{split}_{horizon}h.parquet")
        counts[split] = len(subset)
    manifest = {
        "horizon_hours": horizon, "availability_delay_hours": availability_delay,
        "observation_convention": "Origen t: observaciones <= t-delay; objetivo NO2(t+h)",
        "latency_status": "Hipótesis configurable; latencia real de las fuentes no medida",
        "validation_start_utc": str(VALIDATION_START), "test_start_utc": str(TEST_START),
        "predictors": predictors, "predictor_count": len(predictors),
        "metadata_columns": METADATA, "rows": counts,
        "purged_boundary_rows": int((frame["split"] == "purged").sum()),
        "train_medians": {name: float(value) for name, value in medians.items()},
        "all_missing_train_predictors_filled_zero": all_missing,
        "imputation": "Medianas aprendidas exclusivamente de filas train elegibles; no se imputa el objetivo",
        "traffic_quality_rule": "Enmascarar estadísticas si el recuento es menor al 50% de su mediana de las 168 horas anteriores (mínimo 24 observaciones); referencia causal, no cobertura real",
        "eligible_scope": "Filas supervisadas; en inferencia se exige último NO2 disponible pero no el objetivo futuro. No se incluye un indicador constante de ausencia del último NO2",
        "excluded_raw_predictors": ["no2_max", "no2_min", "no2_median", "holiday_name", "holiday_type"],
        "exclusion_reason": "Estadísticas redundantes sustituidas por media, dispersión y rango; calendario representado con indicadores",
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / f"manifest_{horizon}h.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    return frame, manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--horizon", type=int, default=24)
    parser.add_argument("--availability-delay", type=int, default=1)
    parser.add_argument("--input", type=Path, default=PROCESSED_DIR / "integrated/historical.parquet")
    parser.add_argument("--output", type=Path, default=PROCESSED_DIR / "features")
    args = parser.parse_args()
    prepare_features(pd.read_parquet(args.input), args.output, args.horizon,
                     args.availability_delay,
                     pd.read_parquet(PROCESSED_DIR / "calendar/calendar.parquet"))


if __name__ == "__main__":
    main()
