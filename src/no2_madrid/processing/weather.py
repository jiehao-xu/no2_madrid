
import argparse
import pandas as pd
import numpy as np

from no2_madrid.processing.schemas import WEATHER_COLUMNS

from no2_madrid.processing.utils import (
    RAW_DIR,
    PROCESSED_DIR,
    read_csv_files,
    normalize_columns,
    hourly_to_long,
    save_parquet
)


HISTORICAL_DIR = RAW_DIR / "historical/weather"
REALTIME_DIR = RAW_DIR / "realtime/weather"

OUTPUT_DIR = PROCESSED_DIR / "weather"

SOURCE_TIMEZONE = "Europe/Madrid"

MAGNITUDES = {
    81: "wind_speed",
    82: "wind_direction",
    83: "temperature",
    86: "humidity",
    87: "pressure",
    88: "solar_radiation",
    89: "precipitation"
}


def transform_weather(df, hours=None):

    df = normalize_columns(df)

    df["MAGNITUD"] = pd.to_numeric(
        df["MAGNITUD"],
        errors="coerce"
    )

    # Seleccionar magnitudes relevantes
    df = df[
        df["MAGNITUD"].isin(MAGNITUDES)
    ].copy()

    if df.empty:
        raise ValueError("No hay magnitudes meteorológicas")

    df = hourly_to_long(
        df,
        source_timezone=SOURCE_TIMEZONE,
        hours=hours
    )

    df["variable"] = df["magnitude"].map(
        MAGNITUDES
    )

    return df


def aggregate_hourly(df):

    df = df.copy()

    # Una medición por estación, hora y variable
    df = df.drop_duplicates(
        subset=[
            "timestamp",
            "station_id",
            "variable"
        ],
        keep="last"
    )

    # Agregar las variables convencionales
    scalar = df[
        df["variable"] != "wind_direction"
    ]

    result = (
        scalar.groupby(
            ["timestamp", "variable"]
        )["value"]
        .mean()
        .unstack("variable")
    )

    result = result.reindex(
        columns=[
            "temperature",
            "wind_speed",
            "humidity",
            "pressure",
            "solar_radiation",
            "precipitation"
        ]
    )

    # Calcular componentes de la dirección del viento
    wind = df[
        df["variable"] == "wind_direction"
    ].copy()

    wind["value"] = wind["value"].where(
        wind["value"].between(0, 360)
    )

    radians = np.deg2rad(wind["value"])

    wind["wind_direction_sin"] = np.sin(radians)

    wind["wind_direction_cos"] = np.cos(radians)

    wind_hourly = (
        wind.groupby("timestamp")
        [
            [
                "wind_direction_sin",
                "wind_direction_cos"
            ]
        ]
        .mean()
    )

    result = result.join(
        wind_hourly,
        how="outer"
    )

    result = result.rename(columns={
        variable: f"{variable}_mean"
        for variable in MAGNITUDES.values()
        if variable != "wind_direction"
    })

    return result.reset_index()[WEATHER_COLUMNS].sort_values("timestamp")


def process_file(file_path):

    frames = []

    for df in read_csv_files(file_path):

        frames.append(
            transform_weather(df)
        )

    if not frames:
        raise ValueError(f"No hay datos en {file_path}")

    return pd.concat(
        frames,
        ignore_index=True
    )


def process_historical():

    files = sorted(
        list(HISTORICAL_DIR.rglob("*.csv"))
        + list(HISTORICAL_DIR.rglob("*.zip"))
    )

    if not files:
        raise FileNotFoundError(
            "No hay históricos de meteorología"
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
        subset=[
            "timestamp",
            "station_id",
            "variable"
        ],
        keep="last"
    )

    save_parquet(
        result,
        OUTPUT_DIR / "historical_stations.parquet"
    )

    hourly = aggregate_hourly(result)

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
            "No hay datos meteorológicos en tiempo real"
        )

    latest_file = files[-1]

    print(f"Procesando: {latest_file.name}")

    result = process_file(latest_file)

    result = result.drop_duplicates(
        subset=[
            "timestamp",
            "station_id",
            "variable"
        ],
        keep="last"
    )

    save_parquet(
        result,
        OUTPUT_DIR / "realtime_stations.parquet"
    )

    hourly = aggregate_hourly(result)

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
