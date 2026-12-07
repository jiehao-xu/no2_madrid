from fastapi import APIRouter, Depends

from no2_madrid.api.dependencies import get_settings, get_now, require_api_key
from no2_madrid.api.schemas.health import PipelineStatus
from no2_madrid.api.services.status_service import pipeline_status


router = APIRouter(prefix="/pipeline", tags=["Pipeline"], dependencies=[Depends(require_api_key)])


@router.get("/status", response_model=PipelineStatus)
def get_pipeline_status(settings=Depends(get_settings), now=Depends(get_now)):
    return pipeline_status(settings, now)
