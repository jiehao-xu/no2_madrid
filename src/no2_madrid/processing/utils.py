
import pandas as pd

from pathlib import Path
from zipfile import ZipFile

from no2_madrid.ingestion.downloader import PROJECT_ROOT


RAW_DIR = PROJECT_ROOT / "data/raw"
PROCESSED_DIR = PROJECT_ROOT / "data/processed"


def read_csv_files(file_path):

    file_path = Path(file_path)

    # Leer CSV directamente
    if file_path.suffix.lower() == ".csv":

        df = pd.read_csv(
            file_path,
            sep=None,
            engine="python",
            encoding="utf-8-sig"
        )

        yield df

    # Leer los CSV contenidos en un ZIP
    elif file_path.suffix.lower() == ".zip":

        with ZipFile(file_path) as archive:

            for filename in archive.namelist():

                if not filename.lower().endswith(".csv"):
                    continue

                with archive.open(filename) as file:

                    df = pd.read_csv(
                        file,
                        sep=None,
                        engine="python",
                        encoding="utf-8-sig"
                    )

                    yield df


def normalize_columns(df):

    df = df.copy()

    df.columns = (
        df.columns.str.strip()
        .str.upper()
        .str.replace("Ñ", "N")
    )

    return df


def hourly_to_long(df, source_timezone, hours=None):

    df = normalize_columns(df)

    df = df.rename(
        columns={
            "ESTACION": "station_id",
            "MAGNITUD": "magnitude"
        }
    )

    frames = []

    for hour in range(1, 25):

        value_column = f"H{hour:02d}"
        validity_column = f"V{hour:02d}"

        if value_column not in df.columns:
            continue

        if validity_column not in df.columns:
            raise ValueError(
                f"Falta la columna {validity_column}"
            )

        hourly = df[
            [
                "station_id",
                "magnitude",
                "ANO",
                "MES",
                "DIA",
                value_column,
                validity_column
            ]
        ].copy()

        hourly = hourly.rename(
            columns={
                value_column: "value",
                validity_column: "validity"
            }
        )

        hourly["timestamp"] = pd.to_datetime({
            "year": hourly["ANO"],
            "month": hourly["MES"],
            "day": hourly["DIA"]
        }) + pd.to_timedelta(hour, unit="h")

        if hours is not None:
            utc = hourly["timestamp"].dt.tz_localize(
                source_timezone, ambiguous="NaT", nonexistent="NaT").dt.tz_convert("UTC")
            hourly = hourly.loc[utc.isin(hours)].copy()

        hourly["value"] = pd.to_numeric(
            hourly["value"],
            errors="coerce"
        )

        hourly["validity"] = (
            hourly["validity"]
            .astype("string")
            .str.strip()
            .str.upper()
        )

        # Las mediciones inválidas pasan a NaN
        hourly["value"] = hourly["value"].where(
            hourly["validity"] == "V"
        )

        hourly = hourly[
            [
                "timestamp",
                "station_id",
                "magnitude",
                "value",
                "validity"
            ]
        ]

        frames.append(hourly)

    if not frames:
        raise ValueError("No hay columnas horarias")

    result = pd.concat(frames, ignore_index=True)

    # Normalizar la zona horaria
    result["timestamp"] = (
        result["timestamp"]
        .dt.tz_localize(
            source_timezone,
            ambiguous="NaT",
            nonexistent="NaT"
        )
        .dt.tz_convert("UTC")
    )

    result = result.dropna(subset=["timestamp"])

    return result.sort_values(
        ["timestamp", "station_id", "magnitude"]
    ).reset_index(drop=True)


def save_parquet(df, file_path):

    file_path = Path(file_path)

    file_path.parent.mkdir(
        parents=True,
        exist_ok=True
    )

    temp_path = file_path.with_suffix(".parquet.part")

    df.to_parquet(temp_path, index=False)

    temp_path.replace(file_path)

    print(f"Guardado: {file_path}")

    return file_path
