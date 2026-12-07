from typing import Literal

from pydantic import AwareDatetime, BaseModel, Field


class Observation(BaseModel):
    timestamp: AwareDatetime
    no2_mean: float | None = Field(default=None, allow_inf_nan=False)
    no2_max: float | None = Field(default=None, allow_inf_nan=False)
    no2_min: float | None = Field(default=None, allow_inf_nan=False)
    no2_std: float | None = Field(default=None, allow_inf_nan=False)
    no2_median: float | None = Field(default=None, allow_inf_nan=False)
    no2_valid_stations: int | None = Field(default=None, ge=0)
    no2_coverage: float | None = Field(default=None, ge=0, le=1)
    unit: Literal["ug/m3"] = "ug/m3"


class LatestObservation(Observation):
    is_stale: bool


class ObservationHistoryResponse(BaseModel):
    items: list[Observation]
    total: int
    limit: int
    offset: int
