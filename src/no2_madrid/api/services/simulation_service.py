"""Inferencia de escenarios en memoria: no escribe datos ni el ledger operativo."""

import hashlib
import io

import joblib
import pandas as pd
from threadpoolctl import threadpool_limits

from no2_madrid.api.exceptions import APIError, DataUnavailable
from no2_madrid.api.repositories.forecast_repository import ForecastRepository
from no2_madrid.api.schemas.simulation import SimulationContext, SimulationResult, SimulationValues
from no2_madrid.modeling.predict import predict_model
from no2_madrid.modeling.runtime import ForecastUnavailable, prepare_inference
from no2_madrid.processing.incremental import read_store


class SimulationUnavailable(APIError):
    status_code = 503
    code = "simulation_unavailable"
    message = "No hay modelo e historial suficientes para simular con los controles de calidad requeridos"


class SimulationReferenceChanged(APIError):
    status_code = 409
    code = "simulation_reference_changed"
    message = "La referencia ha cambiado. Vuelve a cargar los valores del formulario"


def load_reference(settings, now):
    record = ForecastRepository(settings.ledger_path).get_latest(now)
    if record is None:
        raise SimulationUnavailable()
    try:
        payload = (settings.processed_dir/"models/final_24h.joblib").read_bytes()
        model_version = hashlib.sha256(payload).hexdigest()
        if model_version != record.model_version:
            raise SimulationUnavailable("El modelo disponible no corresponde a la predicción de referencia")
        bundle = joblib.load(io.BytesIO(payload))  # Artefacto local del paquete verificado.
        origin = pd.Timestamp(record.origin_timestamp)
        delay = bundle["metadata"]["availability_delay_hours"]
        start = origin - pd.Timedelta(hours=168 + max(delay + 23, 24))
        history = read_store(settings.observations_path, start=start, end=origin)
        calendar = pd.read_parquet(settings.processed_dir/"calendar/calendar.parquet")
        X, context = prepare_inference(history, calendar, bundle, now=origin)
    except (OSError, ValueError, KeyError) as error:
        raise SimulationUnavailable() from error
    cutoff = context["latest_observation_timestamp"]
    latest = history.loc[pd.to_datetime(history.timestamp, utc=True) == cutoff].iloc[0]
    inputs = {name: None if pd.isna(latest[name]) else float(latest[name]) for name in SimulationValues.model_fields}
    warnings = ["Escenario sobre el historial de referencia: no es una predicción actualizada de hoy.",
                "Los cambios se aplican sólo a la última hora de observación de la referencia; el resto del historial se conserva.",
                "Al cambiar el NO₂ medio se escalan sus estadísticas de esa hora; si el valor base era cero, se supone dispersión cero.",
                "La comparación describe el comportamiento del modelo, no efectos causales ni recomendaciones sanitarias."]
    with threadpool_limits(limits=1):
        baseline = float(predict_model(bundle["model"], X)[0])
    response = SimulationContext(
        reference_forecast_id=record.forecast_id, reference_input_sha256=context["input_sha256"],
        model_version=model_version, predictor_count=len(bundle["predictors"]),
        origin_timestamp=origin, target_timestamp=context["target_timestamp"], observation_timestamp=cutoff,
        computed_at=now, horizon_hours=context["horizon_hours"], baseline_prediction=baseline,
        inputs=SimulationValues(**inputs), reference_is_stale=(pd.Timestamp(now)-origin).total_seconds() > settings.forecast_max_age_hours*3600,
        warnings=warnings)
    return response, history, calendar, bundle


def simulation_context(settings, now):
    try:
        return load_reference(settings, now)[0]
    except DataUnavailable as error:
        raise SimulationUnavailable() from error


def simulate(settings, now, request):
    try:
        reference, history, calendar, bundle = load_reference(settings, now)
    except DataUnavailable as error:
        raise SimulationUnavailable() from error
    if (request.reference_forecast_id != reference.reference_forecast_id
            or request.reference_input_sha256 != reference.reference_input_sha256):
        raise SimulationReferenceChanged()
    scenario = history.copy(deep=True)
    mask = pd.to_datetime(scenario.timestamp, utc=True) == pd.Timestamp(reference.observation_timestamp)
    modified = []
    for name, value in request.values.model_dump(exclude_none=True).items():
        original = reference.inputs.model_dump()[name]
        if value == original:
            continue
        modified.append(name)
        if name == "no2_mean":
            for statistic in ["no2_min", "no2_max", "no2_median", "no2_std"]:
                if original and original > 0:
                    scenario.loc[mask, statistic] = scenario.loc[mask, statistic] * value / original
                else:
                    scenario.loc[mask, statistic] = 0. if statistic == "no2_std" else value
        scenario.loc[mask, name] = value
    try:
        X, _ = prepare_inference(scenario, calendar, bundle, now=reference.origin_timestamp)
        with threadpool_limits(limits=1):
            prediction = float(predict_model(bundle["model"], X)[0])
    except ForecastUnavailable as error:
        raise SimulationUnavailable() from error
    inputs = {**reference.inputs.model_dump(), **request.values.model_dump(exclude_none=True)}
    return SimulationResult(**reference.model_dump(exclude={"inputs"}), inputs=SimulationValues(**inputs),
                            prediction=prediction, difference_from_baseline=prediction-reference.baseline_prediction,
                            modified_fields=modified)
