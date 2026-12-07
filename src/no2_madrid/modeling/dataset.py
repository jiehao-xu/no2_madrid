"""Carga y controles de las particiones supervisadas, sin imputar antes de dividir."""

import json

import numpy as np
import pandas as pd

from no2_madrid.features.engineering import METADATA


def validate_feature_columns(columns, target_column="target_no2"):
    if not isinstance(columns, (list, tuple)) or not columns or len(columns) != len(set(columns)):
        raise ValueError("Los predictores deben ser una lista no vacía y sin duplicados")
    forbidden = set(columns) & (set(METADATA) | {target_column})
    if forbidden:
        raise ValueError(f"Metadatos u objetivo entre los predictores: {sorted(forbidden)}")


def load_dataset(data_path, manifest_path):
    df = pd.read_parquet(data_path)
    with open(manifest_path, encoding="utf-8") as file:
        manifest = json.load(file)
    predictors = manifest["predictors"]
    validate_feature_columns(predictors)
    if manifest["predictor_count"] != len(predictors):
        raise ValueError("El número de predictores no coincide con el manifiesto")
    missing = (set(predictors) | set(METADATA)) - set(df)
    if missing:
        raise ValueError(f"Faltan columnas del dataset: {sorted(missing)}")
    horizon = manifest["horizon_hours"]
    delay = manifest["availability_delay_hours"]
    if not isinstance(horizon, int) or not isinstance(delay, int) or min(horizon, delay) < 1:
        raise ValueError("Horizonte y retraso deben ser horas enteras positivas")
    for column in ["timestamp", "target_timestamp"]:
        df[column] = pd.to_datetime(df[column], utc=True, errors="raise")
        if df[column].isna().any():
            raise ValueError(f"Fechas nulas en {column}")
        if (df[column] != df[column].dt.floor("h")).any():
            raise ValueError("Las fechas deben estar alineadas con horas completas")
    if df.timestamp.duplicated().any():
        raise ValueError("Existen timestamps duplicados")
    if not (df.target_timestamp - df.timestamp == pd.Timedelta(hours=horizon)).all():
        raise ValueError("El objetivo no está alineado con el horizonte del manifiesto")

    validation_start = pd.Timestamp(manifest["validation_start_utc"])
    test_start = pd.Timestamp(manifest["test_start_utc"])
    if validation_start.tz is None or test_start.tz is None or validation_start >= test_start:
        raise ValueError("Fronteras temporales incorrectas en el manifiesto")
    def period(times):
        return np.where(times < validation_start, "train", np.where(times < test_start, "validation", "test"))
    origin_period = period(df.timestamp)
    target_period = period(df.target_timestamp)
    expected = np.where(origin_period == target_period, origin_period, "purged")
    if df["split"].isna().any() or not (df["split"] == expected).all():
        raise ValueError("Las particiones cruzan fronteras temporales o están mal etiquetadas")
    if not pd.api.types.is_bool_dtype(df.eligible) or df.eligible.isna().any():
        raise ValueError("eligible debe ser booleano y no contener nulos")
    if not all(pd.api.types.is_numeric_dtype(df[c]) for c in predictors):
        raise ValueError("Los predictores deben ser numéricos")
    if np.isinf(df[predictors].to_numpy(dtype=float, na_value=np.nan)).any():
        raise ValueError("Los predictores contienen valores infinitos")
    df["target_no2"] = pd.to_numeric(df.target_no2, errors="raise")
    if np.isinf(df.target_no2.to_numpy(dtype=float, na_value=np.nan)).any() or (df.target_no2 < 0).any():
        raise ValueError("El objetivo contiene valores no válidos")
    if (df.eligible & (df.target_no2.isna() | (df["split"] == "purged"))).any():
        raise ValueError("Hay filas elegibles sin objetivo o pendientes de purga")
    latest = f"no2_lag_{delay}"
    if latest not in predictors or (df.eligible & df[latest].isna()).any():
        raise ValueError("Falta el último NO2 disponible en filas elegibles")
    return df.sort_values("timestamp").reset_index(drop=True), manifest


def split_dataset(df, include_test=True):
    eligible = df.eligible & df.target_no2.notna()
    parts = [df.loc[eligible & (df["split"] == name)].sort_values("timestamp").copy()
             for name in ["train", "validation"]]
    test = df.loc[eligible & (df["split"] == "test")].sort_values("timestamp").copy() if include_test else df.iloc[:0].copy()
    return *parts, test


def get_xy(df, feature_columns, target_column="target_no2"):
    validate_feature_columns(feature_columns, target_column)
    if df.empty or not df.eligible.all() or df[target_column].isna().any():
        raise ValueError("Se requieren filas supervisadas elegibles y con objetivo")
    data = df.sort_values("timestamp").set_index("timestamp")
    return data[feature_columns].copy(), data[target_column].copy()
