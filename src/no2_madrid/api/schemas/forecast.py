from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field


class ForecastQuality(BaseModel):
    model_config = ConfigDict(extra="ignore")
    no2_history_fraction: float = Field(ge=0, le=1)
    no2_coverage: float = Field(ge=0, le=1)
    no2_valid_stations: int = Field(ge=0)
    weather_missing_fraction: float | None = Field(default=None, ge=0, le=1)
    missing_predictors: int = Field(ge=0)
    required_history_hours: int = Field(ge=1)
    latency_status: str | None = None


class ForecastRecord(BaseModel):
    forecast_id: str
    issued_at: AwareDatetime
    origin_timestamp: AwareDatetime
    target_timestamp: AwareDatetime
    horizon_hours: int = Field(ge=1)
    availability_delay_hours: int = Field(ge=1)
    model_version: str
    model_name: str
    prediction: float = Field(ge=0, allow_inf_nan=False)
    persistence: float = Field(ge=0, allow_inf_nan=False)
    predictor_count: int = Field(ge=1)
    latest_observation_timestamp: AwareDatetime
    input_sha256: str
    quality: ForecastQuality


class ForecastResponse(ForecastRecord):
    unit: Literal["ug/m3"] = "ug/m3"
    target_madrid: AwareDatetime
    is_stale: bool


class ForecastHistoryResponse(BaseModel):
    items: list[ForecastResponse]
    total: int = Field(ge=0)
    limit: int
    offset: int
