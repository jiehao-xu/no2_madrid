"""Evaluación explícita: no carga ni consulta automáticamente el test reservado."""

import pandas as pd

from no2_madrid.modeling.metrics import calculate_metrics
from no2_madrid.modeling.predict import predict_model


def evaluate_model(model, X, y, horizon=24):
    if not isinstance(y, pd.Series) or not y.index.equals(X.index):
        raise ValueError("El objetivo debe estar alineado con los predictores")
    predictions = predict_model(model, X)
    frame = pd.DataFrame({"timestamp": X.index,
                          "target_timestamp": X.index + pd.Timedelta(hours=horizon),
                          "y_true": y.to_numpy(), "y_pred": predictions,
                          "horizon": horizon})
    return frame, calculate_metrics(y, predictions)
