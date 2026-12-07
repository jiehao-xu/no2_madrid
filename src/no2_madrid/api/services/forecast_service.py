from datetime import timedelta
from zoneinfo import ZoneInfo

from no2_madrid.api.exceptions import InvalidTimeRange, NotFound
from no2_madrid.api.repositories.forecast_repository import ForecastReader
from no2_madrid.api.schemas.forecast import ForecastResponse, ForecastHistoryResponse


class ForecastService:
    def __init__(self, repository: ForecastReader, settings, now):
        self.repository, self.settings, self.now = repository, settings, now

    def response(self, record):
        if record is None:
            raise NotFound("Todavía no hay una predicción para esta consulta")
        stale = self.now - record.origin_timestamp > timedelta(hours=self.settings.forecast_max_age_hours) or record.target_timestamp <= self.now
        return ForecastResponse(**record.model_dump(), target_madrid=record.target_timestamp.astimezone(ZoneInfo("Europe/Madrid")), is_stale=stale)

    def get_latest_forecast(self):
        return self.response(self.repository.get_latest(self.now))

    def get_forecast(self, forecast_id):
        return self.response(self.repository.get_by_id(forecast_id, self.now))

    def history(self, start, end, limit, offset):
        if start is not None and end is not None and start > end:
            raise InvalidTimeRange("start debe ser anterior o igual a end")
        records, total = self.repository.history(self.now, start, end, limit, offset)
        return ForecastHistoryResponse(items=[self.response(record) for record in records], total=total, limit=limit, offset=offset)
