"""Consultas parametrizadas al registro existente, abierto sólo para lectura."""

from contextlib import contextmanager
from datetime import datetime
import json
from pathlib import Path
import sqlite3
from typing import Protocol

from no2_madrid.api.exceptions import DataUnavailable
from no2_madrid.api.schemas.forecast import ForecastRecord


class ForecastReader(Protocol):
    def get_latest(self, now: datetime) -> ForecastRecord | None: ...
    def get_by_id(self, forecast_id: str, now: datetime) -> ForecastRecord | None: ...
    def history(self, now: datetime, start: datetime | None, end: datetime | None,
                limit: int, offset: int) -> tuple[list[ForecastRecord], int]: ...


class ForecastRepository:
    def __init__(self, path):
        self.path = Path(path)

    @contextmanager
    def connection(self):
        if not self.path.is_file():
            raise DataUnavailable()
        connection = None
        try:
            connection = sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
            connection.row_factory = sqlite3.Row
            yield connection
        except (sqlite3.Error, OSError, ValueError, TypeError, KeyError) as error:
            raise DataUnavailable() from error
        finally:
            if connection is not None:
                connection.close()

    @staticmethod
    def decode(row):
        if row is None:
            return None
        record = dict(row)
        record["quality"] = json.loads(record.pop("quality_json"))
        return ForecastRecord.model_validate(record)

    def get_latest(self, now):
        with self.connection() as connection:
            row = connection.execute("""SELECT * FROM forecasts WHERE julianday(issued_at) <= julianday(?)
                                      ORDER BY julianday(origin_timestamp) DESC, julianday(issued_at) DESC, forecast_id DESC LIMIT 1""",
                                     (now.isoformat(),)).fetchone()
            return self.decode(row)

    def get_by_id(self, forecast_id, now):
        with self.connection() as connection:
            return self.decode(connection.execute(
                "SELECT * FROM forecasts WHERE forecast_id = ? AND julianday(issued_at) <= julianday(?)",
                (forecast_id, now.isoformat())).fetchone())

    def history(self, now, start, end, limit, offset):
        conditions, parameters = ["julianday(issued_at) <= julianday(?)"], [now.isoformat()]
        if start is not None:
            conditions.append("julianday(target_timestamp) >= julianday(?)")
            parameters.append(start.isoformat())
        if end is not None:
            conditions.append("julianday(target_timestamp) <= julianday(?)")
            parameters.append(end.isoformat())
        where = " AND ".join(conditions)
        with self.connection() as connection:
            # COUNT y página comparten la misma instantánea aunque el scheduler escriba.
            connection.execute("BEGIN")
            total = connection.execute(f"SELECT COUNT(*) FROM forecasts WHERE {where}", parameters).fetchone()[0]
            rows = connection.execute(f"""SELECT * FROM forecasts WHERE {where}
                                      ORDER BY julianday(target_timestamp) DESC, julianday(issued_at) DESC, forecast_id DESC
                                      LIMIT ? OFFSET ?""", [*parameters, limit, offset]).fetchall()
            return [self.decode(row) for row in rows], total
