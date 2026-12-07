
import argparse
import pandas as pd
import numpy as np

from no2_madrid.processing.schemas import AIR_QUALITY_COLUMNS

from no2_madrid.processing.utils import (
    RAW_DIR,
    PROCESSED_DIR,
    read_csv_files,
    normalize_columns,
    hourly_to_long,
    save_parquet
)


HISTORICAL_DIR = RAW_DIR / "historical/air_quality"
REALTIME_DIR = RAW_DIR / "realtime/air_quality"

OUTPUT_DIR = PROCESSED_DIR / "air_quality"

NO2_MAGNITUDE = 8
MIN_COVERAGE = 0.8

SOURCE_TIMEZONE = "Europe/Madrid"


def transform_air_quality(df, hours=None):

    df = normalize_columns(df)

    # Seleccionar NO2
    df = df[
        pd.to_numeric(
            df["MAGNITUD"],
            errors="coerce"
        ) == NO2_MAGNITUDE
    ].copy()

    if df.empty:
        raise ValueError("No se encontraron datos de NO2")

    # Transformar a formato largo
    df = hourly_to_long(
        df,
        source_timezone=SOURCE_TIMEZONE,
        hours=hours
    )

    df = df.rename(
        columns={"value": "no2"}
    )

    # Eliminar la columna de magnitud
    df = df.drop(columns=["magnitude"])

    # Identificar valores negativos
    df.loc[df["no2"] < 0, "no2"] = np.nan

    return df


def aggregate_hourly(df, station_ids, min_coverage=MIN_COVERAGE):

    if not station_ids:
        raise ValueError("No hay estaciones seleccionadas")

    df = df[df["station_id"].isin(station_ids)].copy()
    df = df.drop_duplicates(["timestamp", "station_id"], keep="last")

    result = (
        df.groupby("timestamp")
        .agg(
            no2_mean=("no2", "mean"),
            no2_max=("no2", "max"),
            no2_min=("no2", "min"),
            no2_std=("no2", "std"),
            no2_median=("no2", "median"),
            no2_valid_stations=("no2", "count")
        )
        .reset_index()
    )

    result["no2_coverage"] = (
        result["no2_valid_stations"] / len(set(station_ids))
    )

    # Invalidar horas con cobertura insuficiente
    columns = [
        "no2_mean",
        "no2_max",
        "no2_min",
        "no2_std",
        "no2_median"
    ]

    result.loc[
        result["no2_coverage"] < min_coverage,
        columns
    ] = np.nan

    return result[AIR_QUALITY_COLUMNS]


def process_file(file_path):

    frames = []

    for df in read_csv_files(file_path):

        frames.append(
            transform_air_quality(df)
        )

    if not frames:
        raise ValueError(f"No hay datos en {file_path}")

    result = pd.concat(
        frames,
        ignore_index=True
    )

    result = result.drop_duplicates(
        subset=["timestamp", "station_id"],
        keep="last"
    )

    return result


def process_historical():

    files = sorted(
        list(HISTORICAL_DIR.rglob("*.zip"))
        + list(HISTORICAL_DIR.rglob("*.csv"))
    )

    if not files:
        raise FileNotFoundError(
            "No se encontraron históricos de calidad del aire"
        )

    frames = []

    for file_path in files:

        print(f"Procesando: {file_path.name}")

        frames.append(
            process_file(file_path)
        )

    result = pd.concat(
        frames,
        ignore_index=True
    )

    result = result.drop_duplicates(
        subset=["timestamp", "station_id"],
        keep="last"
    )

    result = result.sort_values("timestamp")

    # Selección inicial de estaciones.
    # Posteriormente aplicaremos un criterio de cobertura.
    station_ids = sorted(
        result["station_id"].unique().tolist()
    )

    save_parquet(
        pd.DataFrame({"station_id": station_ids}),
        OUTPUT_DIR / "stations.parquet"
    )

    # Guardar datos por estación
    save_parquet(
        result,
        OUTPUT_DIR / "historical_stations.parquet"
    )

    # Agregar Madrid
    hourly = aggregate_hourly(
        result,
        station_ids
    )

    return save_parquet(
        hourly,
        OUTPUT_DIR / "historical_hourly.parquet"
    )


def process_realtime():

    files = sorted(
        REALTIME_DIR.glob("*.csv")
    )

    if not files:
        raise FileNotFoundError(
            "No hay datos de calidad del aire en tiempo real"
        )

    # El CSV es acumulativo: leer el último snapshot
    latest_file = files[-1]

    print(f"Procesando: {latest_file.name}")

    result = process_file(latest_file)

    # Utilizar las mismas estaciones que en entrenamiento
    station_ids = pd.read_parquet(
        OUTPUT_DIR / "stations.parquet"
    )["station_id"].tolist()

    save_parquet(
        result,
        OUTPUT_DIR / "realtime_stations.parquet"
    )

    hourly = aggregate_hourly(
        result,
        station_ids
    )

    return save_parquet(
        hourly,
        OUTPUT_DIR / "realtime_hourly.parquet"
    )


if __name__ == "__main__":

    parser = argparse.ArgumentParser()

    parser.add_argument(
        "mode",
        choices=["historical", "realtime"]
    )

    args = parser.parse_args()

    if args.mode == "historical":
        process_historical()

    elif args.mode == "realtime":
        process_realtime()
