"""Repositorios simulados para pruebas mediante inyección de dependencias."""


class InMemoryForecastRepository:
    def __init__(self, records=()):
        self.records = tuple(records)

    def get_latest(self, now):
        return max((row for row in self.records if row.issued_at <= now),
                   key=lambda row: (row.origin_timestamp, row.issued_at, row.forecast_id), default=None)

    def get_by_id(self, forecast_id, now):
        return next((row for row in self.records if row.forecast_id == forecast_id and row.issued_at <= now), None)

    def history(self, now, start, end, limit, offset):
        rows = [row for row in self.records if row.issued_at <= now and
                (start is None or row.target_timestamp >= start) and (end is None or row.target_timestamp <= end)]
        rows.sort(key=lambda row: (row.target_timestamp, row.issued_at, row.forecast_id), reverse=True)
        return rows[offset:offset+limit], len(rows)


class InMemoryObservationRepository:
    def __init__(self, records=()):
        self.records = tuple(records)

    def get_latest(self, cutoff):
        return max((row for row in self.records if row.timestamp <= cutoff and row.no2_mean is not None
                    and row.no2_coverage is not None and row.no2_coverage >= .8), key=lambda row: row.timestamp, default=None)

    def history(self, start, end, limit, offset):
        rows = sorted((row for row in self.records if start <= row.timestamp <= end), key=lambda row: row.timestamp, reverse=True)
        return rows[offset:offset+limit], len(rows)
