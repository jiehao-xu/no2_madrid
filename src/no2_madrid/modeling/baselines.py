"""Referencias de persistencia y estacionalidad para la validación temporal."""

import numpy as np
import pandas as pd

from no2_madrid.features.engineering import hourly_frame


def validation_baselines(df, feature_frame, horizon=24, delay=1):
    """Evaluar las referencias en las mismas filas, sin consultar test."""
    source = hourly_frame(df).no2_mean
    val = feature_frame.loc[(feature_frame["split"] == "validation") & feature_frame.eligible].copy()
    if val.empty:
        raise ValueError("No hay filas de validación elegibles")
    origins = pd.DatetimeIndex(val.timestamp)
    targets = pd.DatetimeIndex(val.target_timestamp)
    predictors = {"Persistencia t-delay": origins - pd.Timedelta(hours=delay)}
    for period in [24, 48, 168]:
        if period >= horizon + delay:
            predictors[f"Estacional {period}h"] = targets - pd.Timedelta(hours=period)
    predictions = pd.DataFrame({name: source.reindex(times).to_numpy()
                                for name, times in predictors.items()}, index=val.index)
    valid = predictions.notna().all(axis=1) & val.target_no2.notna()
    rows = []
    for name in predictions:
        errors = predictions.loc[valid, name] - val.loc[valid, "target_no2"]
        rows.append({"baseline": name, "n": len(errors),
                     "mae": float(errors.abs().mean()),
                     "rmse": float(np.sqrt((errors ** 2).mean()))})
    return pd.DataFrame(rows).sort_values("mae")
