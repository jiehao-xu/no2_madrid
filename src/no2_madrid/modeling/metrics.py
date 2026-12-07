import numpy as np
import pandas as pd

from sklearn.metrics import (
    mean_absolute_error,
    mean_squared_error,
    r2_score
)


def calculate_metrics(y_true, y_pred):
    actual = np.asarray(y_true, dtype=float)
    predicted = np.asarray(y_pred, dtype=float)
    if actual.ndim != 1 or actual.shape != predicted.shape or not len(actual):
        raise ValueError("Objetivos y predicciones deben ser vectores no vacíos del mismo tamaño")
    if not np.isfinite(actual).all() or not np.isfinite(predicted).all():
        raise ValueError("Las métricas requieren valores finitos")
    return {
        "mae": float(mean_absolute_error(actual, predicted)),

        "rmse": float(np.sqrt(mean_squared_error(actual, predicted))),

        "r2": float(r2_score(actual, predicted)) if len(actual) > 1 else None,

        "bias": float(np.mean(predicted - actual)),
        "samples": len(actual),
    }
def calculate_metrics_by_horizon(df):

    results = []

    for horizon, group in df.groupby("horizon"):

        metrics = calculate_metrics(
            group["y_true"],
            group["y_pred"]
        )

        metrics["horizon"] = horizon
        metrics["samples"] = len(group)

        results.append(metrics)

    return pd.DataFrame(results)
