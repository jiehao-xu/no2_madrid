"""Contribuciones SHAP locales de la misma entrada usada al emitir el pronóstico."""

import json
from pathlib import Path

import numpy as np

from no2_madrid.modeling.runtime import write_status


def feature_label(name):
    if name.startswith("no2_lag_"):
        return f"NO₂ de hace {name.rsplit('_', 1)[1]} h"
    if name.startswith("no2_change_"):
        return f"Variación de NO₂ en {name.rsplit('_', 1)[1]} h"
    if name.startswith("no2_rolling_"):
        translated = name.replace("no2_rolling_", "").replace("mean", "Media").replace("std", "Dispersión").replace("min", "Mínimo").replace("max", "Máximo").replace("valid_fraction", "Disponibilidad")
        statistic, hours = translated.rsplit("_", 1)
        return f"{statistic} de NO₂ · {hours} h"
    for prefix, label in [("temperature_mean", "Temperatura"), ("humidity_mean", "Humedad"), ("wind_speed_mean", "Velocidad del viento"),
                          ("wind_direction_sin", "Viento · componente seno"), ("wind_direction_cos", "Viento · componente coseno"),
                          ("pressure_mean", "Presión"), ("solar_radiation_mean", "Radiación solar"), ("precipitation_mean", "Precipitación")]:
        if name.startswith(prefix):
            return f"{label} · hace {name.rsplit('_', 1)[1]} h"
    labels = {"target_hour_sin": "Hora objetivo · seno", "target_hour_cos": "Hora objetivo · coseno",
              "target_weekday_sin": "Día de la semana · seno", "target_weekday_cos": "Día de la semana · coseno",
              "target_day_of_year_sin": "Época del año · seno", "target_day_of_year_cos": "Época del año · coseno",
              "target_is_holiday": "Festivo en el día objetivo", "target_is_working_day": "Día laborable objetivo",
              "target_is_weekend": "Fin de semana objetivo", "target_year_offset": "Año objetivo",
              "no2_std_lag_1": "Dispersión de NO₂ entre estaciones", "no2_range_lag": "Rango de NO₂ entre estaciones",
              "no2_coverage_lag_1": "Cobertura de estaciones de NO₂", "no2_valid_stations_lag_1": "Estaciones válidas",
              "weather_missing_count_lag": "Disponibilidad meteorológica"}
    return labels.get(name, name.replace("_", " "))


def explain_features(bundle, X):
    import xgboost as xgb
    from threadpoolctl import threadpool_limits
    pipeline = bundle["model"]
    estimator = pipeline.steps[-1][1]
    if not hasattr(estimator, "get_booster"):
        return None
    transformed = pipeline[:-1].transform(X)
    with threadpool_limits(limits=4):
        contributions = estimator.get_booster().predict(xgb.DMatrix(transformed, feature_names=list(X.columns)), pred_contribs=True)[0]
        predicted = float(pipeline.predict(X)[0])
    if not np.isfinite(contributions).all() or not np.isclose(contributions.sum(), predicted, atol=1e-4):
        raise ValueError("Las contribuciones no reconstruyen la predicción")
    features = []
    for name, value, contribution in zip(X.columns, X.iloc[0], contributions[:-1], strict=True):
        group = "air_quality" if name.startswith("no2_") else "calendar" if name.startswith("target_") else "weather"
        features.append({"feature": name, "label": feature_label(name), "group": group,
                         "value": None if not np.isfinite(value) else float(value), "contribution": float(contribution)})
    features.sort(key=lambda entry: abs(entry["contribution"]), reverse=True)
    return {"method": "TreeSHAP", "base_value": float(contributions[-1]), "raw_prediction": predicted,
            "prediction": max(0., predicted), "features": features,
            "interpretation": "Contribuciones locales respecto al valor base del modelo; no demuestran causalidad. Unidades: ug/m3."}


def save_explanation(ledger_path, saved, bundle, X, context):
    if saved["input_sha256"] != context["input_sha256"]:
        return  # Una corrección posterior no explica retrospectivamente la primera predicción.
    path = Path(ledger_path).parent / "explanations" / f"{saved['forecast_id']}.json"
    if path.exists():
        return
    result = explain_features(bundle, X)
    if result is not None:
        result.update(forecast_id=saved["forecast_id"], model_version=saved["model_version"], input_sha256=saved["input_sha256"],
                      origin_timestamp=saved["origin_timestamp"], target_timestamp=saved["target_timestamp"])
        write_status(path, result)
