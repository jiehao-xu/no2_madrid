from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi.responses import FileResponse

from no2_madrid.api.dependencies import get_forecast_service, get_observation_service, get_settings, get_now, require_api_key
from no2_madrid.api.schemas.assistant import AssistantRequest
from no2_madrid.api.services.dashboard_service import DashboardService, load_explanation
from no2_madrid.api.services.assistant_service import analyze, AssistantUnavailable
from no2_madrid.api.services.assistant_client import get_client, ProviderUnavailable


router = APIRouter(tags=["Dashboard"])


def get_dashboard_service(forecasts=Depends(get_forecast_service), observations=Depends(get_observation_service),
                          settings=Depends(get_settings), now=Depends(get_now)):
    return DashboardService(forecasts, observations, settings, now)


@router.get("/dashboard", include_in_schema=False)
def dashboard_page():
    return FileResponse(Path(__file__).resolve().parents[1] / "static/dashboard.html")


@router.get("/dashboard/data", dependencies=[Depends(require_api_key)])
def dashboard_data(service=Depends(get_dashboard_service)):
    return service.data()


def get_assistant_client(settings=Depends(get_settings)):
    try:
        return get_client(settings)
    except ProviderUnavailable:
        raise AssistantUnavailable() from None


@router.post("/assistant/analyze", dependencies=[Depends(require_api_key)])
def assistant_analyze(body: AssistantRequest, service=Depends(get_dashboard_service), settings=Depends(get_settings),
                      client=Depends(get_assistant_client)):
    return analyze(settings, service.data(), body.question, client)


@router.get("/forecast/{forecast_id}/explanation", dependencies=[Depends(require_api_key)])
def explanation(forecast_id: str, forecasts=Depends(get_forecast_service), settings=Depends(get_settings)):
    forecast = forecasts.get_forecast(forecast_id)
    return load_explanation(settings, forecast)
