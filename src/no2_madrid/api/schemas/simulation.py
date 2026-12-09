"""Entradas acotadas para escenarios sobre una referencia histórica explícita."""

from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field


class SimulationValues(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    no2_mean: float | None = Field(default=None, ge=0, le=500)
    temperature_mean: float | None = Field(default=None, ge=-30, le=55)
    wind_speed_mean: float | None = Field(default=None, ge=0, le=60)
    humidity_mean: float | None = Field(default=None, ge=0, le=100)
    pressure_mean: float | None = Field(default=None, ge=800, le=1100)


class SimulationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reference_forecast_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    reference_input_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    values: SimulationValues = Field(default_factory=SimulationValues)


class SimulationContext(BaseModel):
    reference_forecast_id: str
    reference_input_sha256: str
    model_version: str
    predictor_count: int
    origin_timestamp: AwareDatetime
    target_timestamp: AwareDatetime
    observation_timestamp: AwareDatetime
    computed_at: AwareDatetime
    horizon_hours: int
    baseline_prediction: float
    inputs: SimulationValues
    reference_is_stale: bool
    warnings: list[str]


class SimulationResult(SimulationContext):
    kind: Literal["simulation"] = "simulation"
    prediction: float
    difference_from_baseline: float
    modified_fields: list[str]
    unit: Literal["µg/m³"] = "µg/m³"
