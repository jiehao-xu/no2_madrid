
import argparse
import pandas as pd
import numpy as np
import xml.etree.ElementTree as ET
from pyarrow.parquet import read_schema

from no2_madrid.processing.schemas import TRAFFIC_HOURLY_COLUMNS

from zipfile import ZipFile
from concurrent.futures import ThreadPoolExecutor

from no2_madrid.processing.utils import (
    RAW_DIR,
    PROCESSED_DIR,
    save_parquet
)


HISTORICAL_DIR = RAW_DIR / "historical/traffic"
REALTIME_DIR = RAW_DIR / "realtime/traffic"

OUTPUT_DIR = PROCESSED_DIR / "traffic"
PROCESSING_VERSION = "2-iso-dates"

TRAFFIC_COLUMNS = [
    "traffic_intensity",
    "traffic_occupancy",
    "traffic_load"
]


def parse_timestamps(values):
    """Fechas ISO o locales, convertidas una sola vez por valor distinto."""
    source = values.drop_duplicates()
    iso = source.astype("string").str.match(r"^\d{4}-\d{2}-\d{2}(?:[T ]|$)").fillna(False)
    parsed = pd.Series(pd.NaT, index=source.index, dtype="datetime64[ns]")
    parsed.loc[iso] = pd.to_datetime(source.loc[iso], format="ISO8601", errors="coerce")
    parsed.loc[~iso] = pd.to_datetime(source.loc[~iso], format="mixed", dayfirst=True, errors="coerce")
    parsed = parsed.dt.tz_localize("Europe/Madrid", ambiguous="NaT", nonexistent="NaT").dt.tz_convert("UTC")
    return values.map(pd.Series(parsed.array, index=source.array))


def normalize_traffic(df):

    df = df.copy()

    df.columns = (
        df.columns.str.strip().str.lower()
    )

    df = df.rename(columns={
        "id": "sensor_id",
        "idelem": "sensor_id",
        "fecha": "timestamp",
        "fecha_hora": "timestamp",
        "intensidad": "traffic_intensity",
        "ocupacion": "traffic_occupancy",
        "carga": "traffic_load"
    })

    # Miles de sensores comparten fecha: convertir cada fecha una sola vez.
    # Localizar millones de filas repetidas era el cuello de botella histórico.
    df["timestamp"] = parse_timestamps(df["timestamp"])

    df["sensor_id"] = pd.to_numeric(
        df["sensor_id"],
        errors="coerce"
    )

    for column in TRAFFIC_COLUMNS:

        df[column] = pd.to_numeric(
            df[column],
            errors="coerce"
        )

        # Los valores negativos indican ausencia de datos
        df.loc[df[column] < 0, column] = np.nan

    # Ocupación y carga deben estar entre 0 y 100
    for column in [
        "traffic_occupancy",
        "traffic_load"
    ]:

        df[column] = df[column].where(
            df[column].between(0, 100)
        )

    df["error"] = (
        df["error"]
        .astype("string")
        .str.strip()
        .str.upper()
    )

    # Seleccionar mediciones sin errores
    df = df[df["error"] == "N"]

    df = df.dropna(
        subset=["timestamp", "sensor_id"]
    )

    df["sensor_id"] = df["sensor_id"].astype(int)

    return df[
        [
            "timestamp",
            "sensor_id",
            *TRAFFIC_COLUMNS
        ]
    ]


def read_xml(file_path):

    tree = ET.parse(file_path)

    root = tree.getroot()

    measurement_date = root.findtext("fecha_hora")

    if not measurement_date:

        raise ValueError("El XML no contiene fecha")

    records = []

    for point in root.findall("pm"):

        records.append({
            "idelem": point.findtext("idelem"),
            "fecha_hora": measurement_date,
            "intensidad": point.findtext("intensidad"),
            "ocupacion": point.findtext("ocupacion"),
            "carga": point.findtext("carga"),
            "error": point.findtext("error")
        })

    if not records:

        raise ValueError("El XML no contiene mediciones")

    return pd.DataFrame(records)


def aggregate_sensor_hourly(df):

    df = df.copy()

    df = df.drop_duplicates(
        subset=["timestamp", "sensor_id"],
        keep="last"
    )

    # Agrupar los intervalos por hora
    df["timestamp"] = (
        df["timestamp"].dt.floor("h")
        + pd.Timedelta(hours=1)
    )

    result = (
        df.groupby(["timestamp", "sensor_id"])
        [TRAFFIC_COLUMNS]
        .mean()
        .reset_index()
    )

    return result


def aggregate_city_hourly(df):

    result = (
        df.groupby("timestamp")
        .agg(
            traffic_intensity_mean=(
                "traffic_intensity", "mean"
            ),
            traffic_occupancy_mean=(
                "traffic_occupancy", "mean"
            ),
            traffic_occupancy_std=(
                "traffic_occupancy", "std"
            ),
            traffic_load_mean=(
                "traffic_load", "mean"
            ),
            traffic_load_std=(
                "traffic_load", "std"
            ),
            traffic_intensity_std=(
                "traffic_intensity", "std"
            ),
            traffic_valid_sensors=(
                "traffic_intensity", "count"
            )
        )
        .reset_index()
    )

    return result[TRAFFIC_HOURLY_COLUMNS]


def process_zip(file_path, hours=None):

    partial_results = []
    affected_intervals = []

    with ZipFile(file_path) as archive:

        for filename in archive.namelist():

            if not filename.lower().endswith(".csv"):

                continue

            with archive.open(filename) as file:

                chunks = pd.read_csv(
                    file,
                    sep=";",
                    chunksize=500_000,
                    encoding="utf-8-sig"
                )

                for chunk in chunks:

                    if hours is not None:
                        periods = parse_timestamps(chunk["fecha"]).dt.floor("h") + pd.Timedelta(hours=1)
                        chunk = chunk.loc[periods.isin(hours)]
                        if chunk.empty:
                            continue

                    df = normalize_traffic(chunk)

                    if hours is not None:
                        affected_intervals.append(df)
                        continue

                    df["timestamp"] = (
                        df["timestamp"].dt.floor("h")
                        + pd.Timedelta(hours=1)
                    )

                    # Guardar sumas y recuentos parciales
                    grouped = (
                        df.groupby(
                            ["timestamp", "sensor_id"]
                        )[TRAFFIC_COLUMNS]
                        .agg(["sum", "count"])
                    )

                    partial_results.append(grouped)

    if hours is not None:
        if affected_intervals:
            return aggregate_sensor_hourly(pd.concat(affected_intervals, ignore_index=True))
        return pd.DataFrame({"timestamp": pd.Series([], dtype="datetime64[ns, UTC]"),
                             "sensor_id": pd.Series([], dtype="int64"),
                             **{column: pd.Series([], dtype="float64") for column in TRAFFIC_COLUMNS}})

    if not partial_results:

        raise ValueError(f"No hay CSV en {file_path}")

    # Combinar los resultados de todos los bloques
    totals = (
        pd.concat(partial_results)
        .groupby(level=[0, 1])
        .sum()
    )

    hourly = pd.DataFrame(index=totals.index)

    for column in TRAFFIC_COLUMNS:

        sums = totals[(column, "sum")]

        counts = totals[(column, "count")]

        hourly[column] = sums / counts.replace(
            0, np.nan
        )

    return hourly.reset_index()


def process_historical_file(file_path):

    year = file_path.parent.name
    output_path = OUTPUT_DIR / "historical" / year / f"{file_path.stem}.parquet"
    sensor_path = OUTPUT_DIR / "historical_sensors" / year / f"{file_path.stem}.parquet"
    version_path = output_path.with_suffix(".version")

    if (
        output_path.exists()
        and sensor_path.exists()
        and version_path.exists()
        and version_path.read_text(encoding="utf-8") == PROCESSING_VERSION
        and min(output_path.stat().st_mtime, sensor_path.stat().st_mtime)
        >= file_path.stat().st_mtime
        and read_schema(output_path).names == TRAFFIC_HOURLY_COLUMNS
    ):
        print(f"Ya procesado: {file_path.name}", flush=True)
        return output_path

    print(f"Procesando: {file_path.name}", flush=True)
    sensor_hourly = process_zip(file_path)
    save_parquet(sensor_hourly, sensor_path)
    city_hourly = aggregate_city_hourly(sensor_hourly)
    save_parquet(city_hourly, output_path)
    version_path.write_text(PROCESSING_VERSION, encoding="utf-8")
    return output_path


def process_historical(workers=1):

    files = sorted(
        HISTORICAL_DIR.rglob("*.zip")
    )

    if not files:

        raise FileNotFoundError(
            "No hay históricos de tráfico"
        )

    if workers < 1:
        raise ValueError("workers debe ser positivo")
    with ThreadPoolExecutor(max_workers=workers) as executor:
        return list(executor.map(process_historical_file, files))


def process_realtime():

    files = sorted(
        REALTIME_DIR.glob("*.xml")
    )

    if not files:

        raise FileNotFoundError(
            "No hay XML de tráfico en tiempo real"
        )

    frames = []

    for file_path in files:

        df = read_xml(file_path)

        frames.append(
            normalize_traffic(df)
        )

    result = pd.concat(
        frames,
        ignore_index=True
    )

    sensor_hourly = aggregate_sensor_hourly(
        result
    )

    # Guardar y agregar solo horas finalizadas.
    current_hour = pd.Timestamp.now(tz="UTC").floor("h")
    sensor_hourly = sensor_hourly[
        sensor_hourly["timestamp"] <= current_hour
    ]
    save_parquet(sensor_hourly, OUTPUT_DIR / "realtime_sensors.parquet")

    city_hourly = aggregate_city_hourly(
        sensor_hourly
    )

    return save_parquet(
        city_hourly,
        OUTPUT_DIR / "realtime_hourly.parquet"
    )


if __name__ == "__main__":

    parser = argparse.ArgumentParser()

    parser.add_argument(
        "mode",
        choices=["historical", "realtime"]
    )
    parser.add_argument("--workers", type=int, default=1)

    args = parser.parse_args()

    if args.mode == "historical":
        process_historical(workers=args.workers)

    elif args.mode == "realtime":
        process_realtime()
