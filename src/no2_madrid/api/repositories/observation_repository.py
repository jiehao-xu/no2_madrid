"""Lectura acotada de las particiones mensuales de observaciones."""

from pathlib import Path
from typing import Protocol

import pandas as pd
from pydantic import ValidationError

from no2_madrid.api.exceptions import DataUnavailable
from no2_madrid.api.schemas.observations import Observation
from no2_madrid.processing.incremental import read_store
from no2_madrid.processing.schemas import AIR_QUALITY_COLUMNS


class ObservationReader(Protocol):
    def get_latest(self, cutoff) -> Observation | None: ...
    def history(self, start, end, limit, offset) -> tuple[list[Observation], int]: ...


class ObservationRepository:
    def __init__(self, path):
        self.path = Path(path)

    def read(self, start=None, end=None):
        if not self.path.is_dir() or not any(self.path.glob("*.parquet")):
            raise DataUnavailable()
        try:
            return read_store(self.path, AIR_QUALITY_COLUMNS, start=start, end=end)
        except (OSError, ValueError, KeyError) as error:
            raise DataUnavailable() from error

    @staticmethod
    def decode(row):
        try:
            return Observation.model_validate({key: None if pd.isna(value) else value for key, value in row.items()})
        except ValidationError as error:
            raise DataUnavailable() from error

    def get_latest(self, cutoff):
        # Buscar desde el mes reciente sin cargar los 33.600 registros históricos.
        months = sorted(self.path.glob("*.parquet"), reverse=True)
        if not months:
            raise DataUnavailable()
        for path in months:
            if path.stem > cutoff.strftime("%Y-%m"):
                continue
            start = pd.Timestamp(path.stem + "-01", tz="UTC")
            end = min(pd.Timestamp(cutoff), start + pd.offsets.MonthBegin(1) - pd.Timedelta(nanoseconds=1))
            frame = self.read(start, end)
            valid = frame.loc[frame.no2_mean.notna() & (frame.no2_mean >= 0) & (frame.no2_coverage >= .8)]
            if not valid.empty:
                return self.decode(valid.sort_values("timestamp").iloc[-1].to_dict())
        return None

    def history(self, start, end, limit, offset):
        frame = self.read(pd.Timestamp(start), pd.Timestamp(end)).sort_values("timestamp", ascending=False)
        page = frame.iloc[offset:offset+limit]
        return [self.decode(row) for row in page.to_dict(orient="records")], len(frame)
