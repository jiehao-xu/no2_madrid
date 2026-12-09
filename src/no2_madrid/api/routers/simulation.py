from fastapi import APIRouter, Depends

from no2_madrid.api.dependencies import get_settings, get_now, require_api_key
from no2_madrid.api.schemas.simulation import SimulationContext, SimulationRequest, SimulationResult
from no2_madrid.api.schemas.error import ErrorResponse
from no2_madrid.api.services.simulation_service import simulation_context, simulate


router = APIRouter(prefix="/simulation", tags=["Simulación"], dependencies=[Depends(require_api_key)])


@router.get("/context", response_model=SimulationContext)
def get_simulation_context(settings=Depends(get_settings), now=Depends(get_now)):
    return simulation_context(settings, now)


@router.post("/predict", response_model=SimulationResult,
             responses={409: {"model": ErrorResponse, "description": "La referencia cambió mientras se editaba el formulario"}})
def predict_simulation(body: SimulationRequest, settings=Depends(get_settings), now=Depends(get_now)):
    return simulate(settings, now, body)
