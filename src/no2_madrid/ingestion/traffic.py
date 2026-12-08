import logging


import argparse
import xml.etree.ElementTree as ET

from datetime import datetime
from curl_cffi.requests import Session

from no2_madrid.ingestion.downloader import (
    PROJECT_ROOT,
    get_resources,
    get_resource_url,
    get_resource_year,
    get_filename,
    get_content,
    download_file,
    save_content
)

LOGGER = logging.getLogger(__name__)


# Identificadores de los datasets
HISTORICAL_ID = "208627-0-transporte-ptomedida-historico"
REALTIME_ID = "202087-0-trafico-intensidad"


# Directorios de almacenamiento
HISTORICAL_DIR = PROJECT_ROOT / "data/raw/historical/traffic"
REALTIME_DIR = PROJECT_ROOT / "data/raw/realtime/traffic"


def get_measurement_date(content):

    root = ET.fromstring(content)

    measurement_date = root.findtext("fecha_hora")

    if not measurement_date:

        raise ValueError("No se ha encontrado fecha_hora")

    return datetime.strptime(
        measurement_date,
        "%d/%m/%Y %H:%M:%S"
    )


def validate_xml(content):

    try:

        get_measurement_date(content)

    except ET.ParseError as error:

        raise ValueError("XML no válido") from error


def download_realtime():

    url = get_resource_url(REALTIME_ID, "XML")

    # Usar el perfil de conexion de Chrome para acceder al XML publico.
    with Session(impersonate="chrome") as session:

        content = get_content(
            url,
            validator=validate_xml,
            session=session
        )

    # Obtener la fecha de medición
    timestamp = get_measurement_date(content).strftime(
        "%Y%m%d_%H%M%S"
    )

    file_path = REALTIME_DIR / f"traffic_{timestamp}.xml"

    # Evitar duplicados
    if file_path.exists() and file_path.read_bytes() == content:

        LOGGER.info(f"Ya existe: {file_path.name}")

        return file_path

    return save_content(content, file_path)


def download_historical(start_year=2023, revalidate=False):

    resources = get_resources(HISTORICAL_ID)

    selected = 0
    failed = []

    for resource in resources:

        if "ZIP" not in resource["format"].upper():

            continue

        year = get_resource_year(resource)

        if year is None or year < start_year:

            continue

        selected += 1

        url = resource["url"]

        filename = get_filename(url)

        file_path = HISTORICAL_DIR / str(year) / filename

        try:

            download_file(url, file_path, revalidate=revalidate)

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
