import logging

from no2_madrid.ingestion.downloader import (
    PROJECT_ROOT,
    get_resources,
    get_content,
    validate_csv,
    same_content,
    save_content
)

LOGGER = logging.getLogger(__name__)


# Identificadores
DATASET_ID = "300082-0-calendario_laboral"

RESOURCE_ID = "300082-1-calendario_laboral-csv"


# Directorio de almacenamiento
OUTPUT_DIR = PROJECT_ROOT / "data/raw/calendar"


def get_calendar_url():

    resources = get_resources(DATASET_ID)

    for resource in resources:

        if resource["id"] == RESOURCE_ID:

            return resource["url"]

    raise ValueError(
        "No se ha encontrado el calendario laboral"
    )


def download_calendar():

    url = get_calendar_url()

    content = get_content(
        url,
        validator=validate_csv
    )

    file_path = OUTPUT_DIR / "calendar.csv"

    # Comprobar si el calendario ha cambiado
    if same_content(content, file_path):

        LOGGER.info("El calendario ya está actualizado")

        return file_path

    return save_content(content, file_path)


if __name__ == "__main__":
    from no2_madrid.ingestion.downloader import configure_logging
    configure_logging()

    download_calendar()
