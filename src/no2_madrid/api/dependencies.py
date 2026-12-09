from datetime import datetime, timezone
import hmac
from typing import Annotated

from fastapi import Depends, Request, Security
from fastapi.security import APIKeyHeader

from no2_madrid.api.config import Settings
from no2_madrid.api.exceptions import Unauthorized
from no2_madrid.api.repositories.forecast_repository import ForecastRepository
from no2_madrid.api.repositories.observation_repository import ObservationRepository
from no2_madrid.api.services.forecast_service import ForecastService
from no2_madrid.api.services.observation_service import ObservationService


api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)


def get_settings(request: Request) -> Settings:
    settings = request.app.state.settings
    target = getattr(request.app.state, "active_processed_dir", None)
    if target is not None:
        return settings.model_copy(update={"processed_dir": target, "deployment_mode": "scheduled"})
    return settings


def get_now() -> datetime:
    return datetime.now(timezone.utc)


def require_api_key(settings: Annotated[Settings, Depends(get_settings)],
                    key: Annotated[str | None, Security(api_key_header)] = None):
    if not settings.public_access and settings.api_key is not None:
        expected = settings.api_key.get_secret_value().encode("utf-8")
        if key is None or not hmac.compare_digest(key.encode("utf-8"), expected):
            raise Unauthorized()


def get_forecast_repository(settings: Annotated[Settings, Depends(get_settings)]):
    return ForecastRepository(settings.ledger_path)


def get_observation_repository(settings: Annotated[Settings, Depends(get_settings)]):
    return ObservationRepository(settings.observations_path)


def get_forecast_service(repository=Depends(get_forecast_repository), settings=Depends(get_settings), now=Depends(get_now)):
    return ForecastService(repository, settings, now)


def get_observation_service(repository=Depends(get_observation_repository), settings=Depends(get_settings), now=Depends(get_now)):
    return ObservationService(repository, settings, now)
