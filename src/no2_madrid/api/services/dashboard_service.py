from datetime import timedelta, timezone
from zoneinfo import ZoneInfo
import json

import numpy as np
import pandas as pd

from no2_madrid.api.exceptions import APIError


def load_explanation(settings, forecast):
    if forecast is None:
        return {"status": "unavailable", "reason": "Aún no hay una predicción"}
    path = settings.processed_dir / "predictions/explanations" / f"{forecast.forecast_id}.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if (data["forecast_id"] != forecast.forecast_id or data["input_sha256"] != forecast.input_sha256 or
                data["model_version"] != forecast.model_version or not np.isclose(data["prediction"], forecast.prediction, atol=1e-4)):
            raise ValueError("La explicación pertenece a otra entrada")
        if not np.isclose(data["base_value"] + sum(item["contribution"] for item in data["features"]), data["raw_prediction"], atol=1e-4):
            raise ValueError("La explicación no reconstruye el valor")
        return {"status": "available", **data}
    except (OSError, ValueError, KeyError, TypeError):
        return {"status": "unavailable", "reason": "No hay una explicación verificable guardada para esta predicción. Se capturará con las próximas emisiones."}


class DashboardService:
    def __init__(self, forecasts, observations, settings, now):
        self.forecasts, self.observations, self.settings, self.now = forecasts, observations, settings, now

    def data(self):
        warnings = []
        if self.settings.deployment_mode == "snapshot":
            warnings.append("Demo con instantánea real: las fechas son las de los datos archivados. Este servicio no ejecuta la ingesta automática")
        elif self.settings.deployment_mode == "scheduled":
            warnings.append("Actualización horaria mediante GitHub Actions; el panel recoge los resultados cada 5 minutos. Puede haber retrasos de publicación")
        forecast, observation = None, None
        try:
            forecast = self.forecasts.get_latest_forecast()
        except APIError:
            warnings.append("No hay una predicción disponible")
        try:
            observation = self.observations.latest()
            local = self.now.astimezone(ZoneInfo("Europe/Madrid"))
            start = (local.replace(hour=0, minute=0, second=0, microsecond=0)-timedelta(days=27)).astimezone(timezone.utc)
            rows = self.observations.history(start, self.observations.cutoff, 1000, 0).items
        except APIError:
            rows = []
            warnings.append("No hay observaciones disponibles")
        if forecast is not None and forecast.is_stale:
            warnings.append("La predicción está desactualizada: revisa la ejecución de la pipeline")
        if observation is not None and observation.is_stale:
            warnings.append("La última observación está desactualizada")
        profile, recommendations = self.profile(rows)
        recent = [row.model_dump(mode="json") for row in rows if row.timestamp >= self.now-timedelta(hours=48)]
        recent.reverse()
        return {"checked_at": self.now.replace(minute=0, second=0, microsecond=0).isoformat(),
                "deployment_mode": self.settings.deployment_mode,
                "forecast": forecast.model_dump(mode="json") if forecast is not None else None,
                "observation": observation.model_dump(mode="json") if observation is not None else None,
                "recent_observations": recent, "explanation": load_explanation(self.settings, forecast),
                "historical_profile": profile, "historical_hours": recommendations,
                "hourly_forecast_available": False,
                "limitations": ["El modelo predice un único instante a 24 h; no permite elegir la mejor hora futura.",
                                "Los horarios comparan medianas históricas de Madrid: no son un pronóstico para mañana ni una garantía de calidad del aire.",
                                "Los factores SHAP describen el cálculo del modelo, no relaciones causales."],
                "warnings": warnings}

    def profile(self, rows):
        valid = [row for row in rows if row.no2_mean is not None and row.no2_coverage is not None and row.no2_coverage >= .8]
        if not valid:
            return {"window_days": 28, "days_with_data": 0, "hours": []}, []
        frame = pd.DataFrame({"timestamp": [row.timestamp for row in valid], "value": [row.no2_mean for row in valid]})
        local = pd.to_datetime(frame.timestamp, utc=True).dt.tz_convert("Europe/Madrid")
        frame["hour"], frame["date"] = local.dt.hour, local.dt.date
        hours = []
        for hour, group in frame.groupby("hour"):
            hours.append({"hour": int(hour), "median_no2": float(group.value.median()), "samples": len(group), "days": group.date.nunique()})
        recommendations = sorted((entry for entry in hours if 8 <= entry["hour"] <= 22 and entry["days"] >= 3), key=lambda entry: (entry["median_no2"], entry["hour"]))[:3]
        profile = {"window_days": 28, "days_with_data": frame.date.nunique(), "valid_hours": len(frame),
                   "first_timestamp": frame.timestamp.min().isoformat(), "last_timestamp": frame.timestamp.max().isoformat(),
                   "timezone": "Europe/Madrid", "basis": "historical_median", "minimum_days_per_hour": 3, "hours": hours}
        return profile, recommendations
