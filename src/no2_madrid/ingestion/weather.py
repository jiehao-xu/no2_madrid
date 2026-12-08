import logging


import argparse

from datetime import datetime, timezone

from no2_madrid.ingestion.downloader import (
    PROJECT_ROOT,
    get_resources,
    get_resource_url,
    get_resource_year,
    get_filename,
    get_content,
    download_file,
    validate_csv,
    same_content,
    save_content
)

LOGGER = logging.getLogger(__name__)


# Identificadores de los datasets
HISTORICAL_ID = "300352-0-meteorologicos-horarios"
REALTIME_ID = "300754-0-meteorologia-tiempo-real-acumula"


# Directorios de almacenamiento
HISTORICAL_DIR = PROJECT_ROOT / "data/raw/historical/weather"
REALTIME_DIR = PROJECT_ROOT / "data/raw/realtime/weather"


def download_realtime():

    url = get_resource_url(REALTIME_ID, "CSV")

    content = get_content(
        url,
        validator=validate_csv
    )

    # Comprobar si existen descargas anteriores
    existing_files = sorted(
        REALTIME_DIR.glob("*.csv")
    )

    if existing_files:

        last_file = existing_files[-1]

        if same_content(content, last_file):

            LOGGER.info("No hay cambios en los datos")

            return last_file

    # Generar el nombre del fichero
    timestamp = datetime.now(timezone.utc).strftime(
        "%Y%m%d_%H%M%S"
    )

    file_path = REALTIME_DIR / f"weather_{timestamp}.csv"

    return save_content(content, file_path)


def download_historical(start_year=2023, revalidate=False):

    resources = get_resources(HISTORICAL_ID)

    selected = 0
    failed = []

    for resource in resources:

        if "CSV" not in resource["format"].upper():

            continue

        year = get_resource_year(resource)

        if year is None:

            continue

        # Detectar históricos acumulados
        name = resource.get("name") or ""
        description = resource.get("description") or ""

        metadata = f"{name} {description}".lower()

        is_accumulated = (
            year >= 2025
            or "desde" in metadata
            or "acumulado" in metadata
        )

        if year < start_year and not is_accumulated:

            continue

        selected += 1

        url = resource["url"]

        filename = get_filename(url)

        file_path = HISTORICAL_DIR / str(year) / filename

        try:

            download_file(
                url,
                file_path,
                overwrite=is_accumulated,
                revalidate=revalidate
            )

        except Exception as error:

            LOGGER.error(f"Error descargando {filename}: {error}")

            failed.append(filename)

    if selected == 0:

        LOGGER.warning(
            f"No se encontraron recursos desde {start_year}"
        )

    if failed:

        raise RuntimeError(
            "Archivos pendientes: " + ", ".join(failed)
        )


if __name__ == "__main__":
    from no2_madrid.ingestion.downloader import configure_logging
    configure_logging()

    parser = argparse.ArgumentParser()

    parser.add_argument(
        "mode",
        choices=["historical", "realtime"]
    )

    parser.add_argument(
        "--start-year",
        type=int,
        default=2023
    )

    args = parser.parse_args()

    if args.mode == "historical":

        download_historical(args.start_year)

    elif args.mode == "realtime":

        download_realtime()
