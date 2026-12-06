"""Validación opcional con datos descargados, sin red ni sobrescribir salidas.

Ejecutar: python tests/check_local_data.py
Procesa todo el aire y meteorología, todos los XML y muestras de cada ZIP de
tráfico. Procesa además el ZIP de tráfico más pequeño completo.
"""

import argparse
import tempfile
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

import pandas as pd

from no2_madrid.processing import air_quality, calendar, traffic, weather, utils
from no2_madrid.integration import merge
from no2_madrid.processing.schemas import (
    AIR_QUALITY_COLUMNS, WEATHER_COLUMNS, TRAFFIC_HOURLY_COLUMNS,
    CALENDAR_COLUMNS, INTEGRATED_COLUMNS,
)


def check(frame, keys):
    assert not frame.empty, "Resultado vacío"
    assert str(frame.timestamp.dt.tz) == "UTC", "Zona horaria incorrecta"
    assert frame.timestamp.notna().all(), "Fechas nulas"
    assert not frame.duplicated(keys).any(), "Claves duplicadas"


def main(skip_full_traffic=False):
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        for module in [air_quality, weather]:
            name = module.__name__.rsplit(".", 1)[-1]
            with patch.object(module, "OUTPUT_DIR", root / name):
                historical = pd.read_parquet(module.process_historical())
                realtime = pd.read_parquet(module.process_realtime())
                for mode, frame in [("historical", historical), ("realtime", realtime)]:
                    check(frame, ["timestamp"])
                    expected = AIR_QUALITY_COLUMNS if module is air_quality else WEATHER_COLUMNS
                    assert list(frame) == expected, "Esquema incorrecto"
                    print(f"OK {name}/{mode}: {len(frame)} horas", flush=True)

        with patch.object(traffic, "OUTPUT_DIR", root / "traffic"):
            realtime = pd.read_parquet(traffic.process_realtime())
            check(realtime, ["timestamp"])
            assert list(realtime) == TRAFFIC_HOURLY_COLUMNS
            sensors = pd.read_parquet(root / "traffic/realtime_sensors.parquet")
            check(sensors, ["timestamp", "sensor_id"])
            print(f"OK traffic/realtime: {len(realtime)} horas", flush=True)

        archives = sorted(traffic.HISTORICAL_DIR.rglob("*.zip"), key=lambda p: p.stat().st_size)
        for path in archives:
            with ZipFile(path) as archive:
                names = [name for name in archive.namelist() if name.lower().endswith(".csv")]
                assert names, f"ZIP sin CSV: {path}"
                for name in names:
                    with archive.open(name) as stream:
                        sample = pd.read_csv(stream, sep=";", encoding="utf-8-sig", nrows=2000)
                    result = traffic.aggregate_sensor_hourly(traffic.normalize_traffic(sample))
                    check(result, ["timestamp", "sensor_id"])
                    assert list(traffic.aggregate_city_hourly(result)) == TRAFFIC_HOURLY_COLUMNS
            print(f"OK muestra traffic/{path.parent.name}/{path.name}", flush=True)

        if archives and not skip_full_traffic:
            result = traffic.process_zip(archives[0])
            check(result, ["timestamp", "sensor_id"])
            city = traffic.aggregate_city_hourly(result)
            check(city, ["timestamp"])
            print(f"OK ZIP completo {archives[0].name}: {len(result)} sensores-hora, {len(city)} horas", flush=True)

        if (utils.RAW_DIR / "calendar/calendar.csv").exists():
            with patch.object(calendar, "OUTPUT_FILE", root / "calendar/calendar.parquet"):
                result = pd.read_parquet(calendar.process_calendar())
                assert list(result) == CALENDAR_COLUMNS
                assert result.date.is_unique and result.date.notna().all()
                print(f"OK calendar: {len(result)} días", flush=True)
            with patch.object(merge, "PROCESSED_DIR", root), \
                 patch.object(merge, "OUTPUT_DIR", root / "integrated"):
                result = pd.read_parquet(merge.integrate_datasets("realtime"))
                check(result, ["timestamp"])
                assert list(result) == INTEGRATED_COLUMNS
                assert result.is_working_day.notna().all(), "Fechas sin calendario"
                print(f"OK integrated/realtime real: {len(result)} horas, {len(result.columns)} columnas", flush=True)
        else:
            print("PENDIENTE calendario real: no existe data/raw/calendar/calendar.csv", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skip-full-traffic", action="store_true",
                        help="Comprobar muestras de todos los ZIP sin repetir un ZIP completo")
    main(**vars(parser.parse_args()))
