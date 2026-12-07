from typing import Literal

from pydantic import AwareDatetime, BaseModel


class HealthResponse(BaseModel):
    status: Literal["ok"] = "ok"


class ReadinessResponse(BaseModel):
    status: Literal["ready", "not_ready"]
    checked_at: AwareDatetime
    checks: dict[str, bool]


class PipelineStatus(BaseModel):
    status: str
    code: str | None = None
    checked_at: AwareDatetime | None = None
    origin_timestamp: AwareDatetime | None = None
    issued_at: AwareDatetime | None = None
    changed_periods: dict[str, int] | None = None
    integrated_hours: int | None = None
    is_stale: bool
