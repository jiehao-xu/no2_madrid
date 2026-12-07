from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query
from pydantic import AwareDatetime

from no2_madrid.api.dependencies import get_forecast_service, require_api_key
from no2_madrid.api.schemas.forecast import ForecastResponse, ForecastHistoryResponse
from no2_madrid.api.services.forecast_service import ForecastService


router = APIRouter(prefix="/forecast", tags=["Forecast"], dependencies=[Depends(require_api_key)])
Service = Annotated[ForecastService, Depends(get_forecast_service)]


@router.get("", response_model=ForecastResponse, summary="Última predicción emitida a 24 horas")
@router.get("/latest", response_model=ForecastResponse, summary="Última predicción emitida a 24 horas")
def get_forecast(service: Service, hours: Annotated[int, Query(ge=24, le=24, description="El modelo actual predice un único instante a 24h")] = 24):
    return service.get_latest_forecast()


@router.get("/history", response_model=ForecastHistoryResponse, summary="Histórico por fecha objetivo, más reciente primero")
def get_forecast_history(service: Service, start: AwareDatetime | None = None, end: AwareDatetime | None = None,
                         limit: Annotated[int, Query(ge=1, le=1000)] = 100,
                         offset: Annotated[int, Query(ge=0, le=100000)] = 0):
    return service.history(start, end, limit, offset)


@router.get("/{forecast_id}", response_model=ForecastResponse)
def get_forecast_by_id(service: Service, forecast_id: Annotated[str, Path(pattern=r"^[0-9a-f]{64}$")]):
    return service.get_forecast(forecast_id)
