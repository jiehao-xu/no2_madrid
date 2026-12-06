
import argparse
import pandas as pd

from no2_madrid.processing.schemas import (
    AIR_QUALITY_COLUMNS, WEATHER_COLUMNS, TRAFFIC_HOURLY_COLUMNS,
    CALENDAR_COLUMNS, INTEGRATED_COLUMNS,
)

from no2_madrid.processing.utils import (
    PROCESSED_DIR,
    save_parquet
)


OUTPUT_DIR = PROCESSED_DIR / "integrated"


def load_air_quality(mode):

    return pd.read_parquet(
        PROCESSED_DIR
        / "air_quality"
        / f"{mode}_hourly.parquet"
    )


def load_weather(mode):

    return pd.read_parquet(
        PROCESSED_DIR
        / "weather"
        / f"{mode}_hourly.parquet"
    )


def load_traffic(mode):

    if mode == "realtime":

        return pd.read_parquet(
            PROCESSED_DIR
            / "traffic"
            / "realtime_hourly.parquet"
        )

    files = sorted(
        (
            PROCESSED_DIR / "traffic/historical"
        ).rglob("*.parquet")
    )

    if not files:

        raise FileNotFoundError(
            "No hay históricos procesados de tráfico"
        )

    return pd.concat(
        [pd.read_parquet(file) for file in files],
        ignore_index=True
    )


def load_calendar():

    return pd.read_parquet(
        PROCESSED_DIR
        / "calendar"
        / "calendar.parquet"
    )


def integrate_datasets(mode):

    if mode not in {"historical", "realtime"}:
        raise ValueError("El modo debe ser historical o realtime")

    air_quality = load_air_quality(mode)

    weather = load_weather(mode)

    traffic = load_traffic(mode)

    calendar = load_calendar()

    for name, df, columns in [
        ("air_quality", air_quality, AIR_QUALITY_COLUMNS),
        ("weather", weather, WEATHER_COLUMNS),
        ("traffic", traffic, TRAFFIC_HOURLY_COLUMNS),
        ("calendar", calendar, CALENDAR_COLUMNS),
    ]:
        if set(df.columns) != set(columns) or not df.columns.is_unique:
            raise ValueError(
                f"Esquema incorrecto en {name}. Reprocesa el dataset; "
                f"se esperan las columnas: {columns}"
            )

    if air_quality.empty:
        raise ValueError("No hay horas de calidad del aire para integrar")

    # Normalizar timestamps
    for df in [air_quality, weather, traffic]:

        df["timestamp"] = pd.to_datetime(
            df["timestamp"],
            utc=True
        )

        if df["timestamp"].isna().any():
            raise ValueError("Existen timestamps nulos")

        if (df["timestamp"] != df["timestamp"].dt.floor("h")).any():
            raise ValueError("Los timestamps deben corresponder a horas completas")

        if df["timestamp"].duplicated().any():

            raise ValueError(
                "Existen timestamps duplicados"
            )

    calendar["date"] = pd.to_datetime(calendar["date"], errors="raise")
    if calendar["date"].isna().any() or calendar["date"].duplicated().any():
        raise ValueError("El calendario contiene fechas nulas o duplicadas")
    if calendar["date"].dt.tz is not None or (
        calendar["date"] != calendar["date"].dt.normalize()
    ).any():
        raise ValueError("El calendario debe contener fechas locales sin hora ni zona horaria")

    # Construir una serie horaria continua
    timestamps = pd.date_range(
        start=air_quality["timestamp"].min(),
        end=air_quality["timestamp"].max(),
        freq="h"
    )

    if mode == "realtime":

        current_hour = pd.Timestamp.now(
            tz="UTC"
        ).floor("h")

        timestamps = timestamps[
            timestamps <= current_hour
        ]

    result = pd.DataFrame({
        "timestamp": timestamps
    })

    # Integrar calidad del aire
    result = result.merge(
        air_quality,
        on="timestamp",
        how="left",
        validate="one_to_one"
    )

    # Integrar meteorología
    result = result.merge(
        weather,
        on="timestamp",
        how="left",
        validate="one_to_one"
    )

    # Integrar tráfico
    result = result.merge(
        traffic,
        on="timestamp",
        how="left",
        validate="one_to_one"
    )

    # Fecha local para integrar el calendario
    result["date"] = (
        result["timestamp"]
        .dt.tz_convert("Europe/Madrid")
        .dt.tz_localize(None)
        .dt.normalize()
    )

    result = result.merge(
        calendar,
        on="date",
        how="left",
        validate="many_to_one"
    )

    result = result.sort_values(
        "timestamp"
    ).reset_index(drop=True)

    return save_parquet(
        result[INTEGRATED_COLUMNS],
        OUTPUT_DIR / f"{mode}.parquet"
    )


if __name__ == "__main__":

    parser = argparse.ArgumentParser()

    parser.add_argument(
        "mode",
        choices=["historical", "realtime"]
    )

    args = parser.parse_args()

    integrate_datasets(args.mode)
