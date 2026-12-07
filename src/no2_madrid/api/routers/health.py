from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from no2_madrid.api.dependencies import get_forecast_service, get_observation_service, get_settings, get_now
from no2_madrid.api.exceptions import APIError
from no2_madrid.api.schemas.health import HealthResponse, ReadinessResponse


router = APIRouter(
    tags=["Health"]
)


@router.get("/health", response_model=HealthResponse)
def health():
    return HealthResponse()


@router.get("/health/ready", response_model=ReadinessResponse, responses={503: {"model": ReadinessResponse}})
def readiness(forecasts=Depends(get_forecast_service), observations=Depends(get_observation_service), now=Depends(get_now)):
    checks = {}
    for name, operation in [("forecast", forecasts.get_latest_forecast), ("observation", observations.latest)]:
        try:
            checks[name] = not operation().is_stale
        except APIError:
            checks[name] = False
    ready = all(checks.values())
    result = ReadinessResponse(status="ready" if ready else "not_ready", checked_at=now, checks=checks)
    return JSONResponse(status_code=200 if ready else 503, content=result.model_dump(mode="json"))
