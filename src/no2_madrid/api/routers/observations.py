from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import AwareDatetime

from no2_madrid.api.dependencies import get_observation_service, require_api_key
from no2_madrid.api.schemas.observations import LatestObservation, ObservationHistoryResponse
from no2_madrid.api.services.observation_service import ObservationService


router = APIRouter(prefix="/observations", tags=["Observations"], dependencies=[Depends(require_api_key)])
Service = Annotated[ObservationService, Depends(get_observation_service)]


@router.get("", response_model=ObservationHistoryResponse, summary="NO₂ horario; intervalo máximo de 31 días")
def get_observations(service: Service, start: AwareDatetime | None = None, end: AwareDatetime | None = None,
                     limit: Annotated[int, Query(ge=1, le=1000)] = 100,
                     offset: Annotated[int, Query(ge=0, le=100000)] = 0):
    return service.history(start, end, limit, offset)


@router.get("/latest", response_model=LatestObservation, summary="Última observación válida disponible según la latencia")
def get_latest_observation(service: Service):
    return service.latest()
