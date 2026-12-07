from datetime import datetime, timedelta
import json

from pydantic import ValidationError

from no2_madrid.api.exceptions import DataUnavailable
from no2_madrid.api.schemas.health import PipelineStatus


def pipeline_status(settings, now):
    try:
        path = settings.processed_dir / "predictions/latest_cycle.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        forecast, processing, monitoring = (data.get(key) or {} for key in ["forecast", "processing", "monitoring"])
        checked = data.get("checked_at") or monitoring.get("checked_at") or forecast.get("checked_at") or forecast.get("issued_at")
        timestamp = datetime.fromisoformat(checked) if checked else None
        stale = timestamp is None or timestamp.tzinfo is None or now-timestamp > timedelta(hours=settings.forecast_max_age_hours)
        return PipelineStatus(status=data["status"], code=data.get("code") or forecast.get("code"), checked_at=timestamp,
                              origin_timestamp=forecast.get("origin_timestamp"), issued_at=forecast.get("issued_at"),
                              changed_periods=processing.get("changed_periods"), integrated_hours=processing.get("integrated_hours"), is_stale=stale)
    except (OSError, ValueError, TypeError, KeyError, ValidationError) as error:
        raise DataUnavailable() from error
