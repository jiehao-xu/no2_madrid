from datetime import timedelta

from no2_madrid.api.exceptions import InvalidTimeRange, NotFound
from no2_madrid.api.repositories.observation_repository import ObservationReader
from no2_madrid.api.schemas.observations import LatestObservation, ObservationHistoryResponse


class ObservationService:
    def __init__(self, repository: ObservationReader, settings, now):
        self.repository, self.settings, self.now = repository, settings, now
        self.cutoff = now.replace(minute=0, second=0, microsecond=0) - timedelta(hours=settings.observation_delay_hours)

    def latest(self):
        observation = self.repository.get_latest(self.cutoff)
        if observation is None:
            raise NotFound("Todavía no hay observaciones válidas")
        stale = self.now - observation.timestamp > timedelta(hours=self.settings.observation_max_age_hours)
        return LatestObservation(**observation.model_dump(), is_stale=stale)

    def history(self, start, end, limit, offset):
        end = self.cutoff if end is None else end
        start = end - timedelta(hours=24) if start is None else start
        if start > end or end - start > timedelta(days=31):
            raise InvalidTimeRange("Consulta un intervalo ordenado de hasta 31 días")
        # El proveedor puede publicar horas futuras vacías: nunca son observaciones disponibles.
        end = min(end, self.cutoff)
        if start > end:
            return ObservationHistoryResponse(items=[], total=0, limit=limit, offset=offset)
        records, total = self.repository.history(start, end, limit, offset)
        return ObservationHistoryResponse(items=records, total=total, limit=limit, offset=offset)
