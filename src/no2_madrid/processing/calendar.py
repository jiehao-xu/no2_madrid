
import pandas as pd

from no2_madrid.processing.schemas import CALENDAR_COLUMNS

from no2_madrid.processing.utils import (
    RAW_DIR,
    PROCESSED_DIR,
    read_csv_files,
    save_parquet
)


INPUT_FILE = RAW_DIR / "calendar/calendar.csv"

OUTPUT_FILE = (
    PROCESSED_DIR / "calendar/calendar.parquet"
)


def transform_calendar(df, start_year=2023):

    df = df.copy()

    df.columns = (
        df.columns.str.strip()
        .str.lower()
    )

    df = df.rename(columns={
        "dia": "date",
        "laborable / festivo / domingo festivo": "day_type",
        "tipo de festivo": "holiday_type",
        "festividad": "holiday_name"
    })

    df["date"] = pd.to_datetime(
        df["date"],
        format="mixed",
        dayfirst=True,
        errors="raise"
    ).dt.normalize()

    df = df[
        df["date"].dt.year >= start_year
    ].copy()

    df["day_type"] = (
        df["day_type"]
        .astype("string")
        .str.strip()
        .str.lower()
    )

    # Día de la semana: lunes=0, domingo=6
    df["day_of_week"] = (
        df["date"].dt.day_of_week
    )

    # Identificar fines de semana
    df["is_weekend"] = (
        df["day_of_week"] >= 5
    ).astype(int)

    # Identificar festivos oficiales
    df["is_holiday"] = (
        df["day_type"]
        .isin(["festivo", "domingo festivo"])
    ).astype(int)

    # Identificar días laborables
    df["is_working_day"] = (
        df["day_type"] == "laborable"
    ).astype(int)

    df = df.drop_duplicates(
        subset=["date"],
        keep="last"
    )

    for column in ["holiday_type", "holiday_name"]:
        if column not in df:
            df[column] = pd.Series(pd.NA, index=df.index, dtype="string")
        df[column] = df[column].astype("string").str.strip().replace("", pd.NA)
        df.loc[df["is_holiday"] == 0, column] = pd.NA

    return df[CALENDAR_COLUMNS].sort_values("date")


def process_calendar():

    if not INPUT_FILE.exists():

        raise FileNotFoundError(
            "No se ha descargado el calendario laboral"
        )

    df = next(read_csv_files(INPUT_FILE))

    result = transform_calendar(df)

    return save_parquet(
        result,
        OUTPUT_FILE
    )


if __name__ == "__main__":

    process_calendar()
