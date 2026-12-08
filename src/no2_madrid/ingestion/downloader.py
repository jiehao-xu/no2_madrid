import logging
import os


import requests
import re
import hashlib
import json
from email.utils import formatdate

from curl_cffi.requests.exceptions import RequestException as CurlRequestException

from pathlib import Path
from time import sleep
from zipfile import is_zipfile
from urllib.parse import urlparse


LOGGER = logging.getLogger(__name__)

API_URL = "https://datos.madrid.es/api/3/action/package_show"

PROJECT_ROOT = Path(__file__).resolve().parents[3]


def configure_logging():
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", os.environ.get("NO2_API_LOG_LEVEL", "INFO")).upper(),
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s")


def get_resources(dataset_id):

    response = requests.get(
        API_URL,
        params={"id": dataset_id},
        timeout=30
    )

    response.raise_for_status()

    return response.json()["result"]["resources"]


def get_resource_url(dataset_id, file_format):

    resources = get_resources(dataset_id)

    for resource in resources:

        if file_format.upper() in resource["format"].upper():

            return resource["url"]

    raise ValueError(
        f"No se ha encontrado el recurso {file_format}"
    )


def get_resource_year(resource):

    description = resource.get("description") or ""
    name = resource.get("name") or ""

    metadata = f"{description} {name}"

    years = re.findall(r"\b20\d{2}\b", metadata)

    if years:
        return max(int(year) for year in years)

    return None


def get_filename(url):

    return Path(urlparse(url).path).name


def validate_csv(content):

    if not content.strip():

        raise ValueError("El CSV está vacío")

    if content.lstrip().startswith(b"<"):

        raise ValueError("Se ha recibido HTML o XML")


def get_content(url, validator=None, attempts=3, *, session=None):

    client = session if session is not None else requests

    for attempt in range(1, attempts + 1):

        try:

            response = client.get(
                url,
                timeout=(30, 120)
            )

            response.raise_for_status()

            content = response.content

            if validator is not None:

                validator(content)

            return content

        except (requests.RequestException, CurlRequestException, ValueError) as error:

            LOGGER.warning(
                f"Intento {attempt}/{attempts} fallido: {error}"
            )

            if attempt < attempts:

                sleep(2 ** attempt)

            else:

                raise


def download_file(
    url,
    file_path,
    overwrite=False,
    attempts=3,
    revalidate=False
):

    file_path.parent.mkdir(
        parents=True,
        exist_ok=True
    )

    if file_path.exists() and not overwrite and not revalidate:

        LOGGER.info(f"Ya existe: {file_path.name}")

        return file_path

    temp_path = file_path.with_suffix(
        file_path.suffix + ".part"
    )

    metadata_path = file_path.with_suffix(file_path.suffix + ".http.json")
    headers = {}
    if revalidate and file_path.exists():
        metadata = json.loads(metadata_path.read_text(encoding="utf-8")) if metadata_path.exists() else {}
        if metadata.get("etag"):
            headers["If-None-Match"] = metadata["etag"]
        headers["If-Modified-Since"] = metadata.get("last_modified") or formatdate(file_path.stat().st_mtime, usegmt=True)

    for attempt in range(1, attempts + 1):

        try:

            with requests.get(
                url,
                timeout=(30, 120),
                stream=True,
                headers=headers
            ) as response:

                if response.status_code == 304:
                    return file_path

                response.raise_for_status()

                with temp_path.open("wb") as file:

                    for chunk in response.iter_content(
                        chunk_size=1024 * 1024
                    ):

                        file.write(chunk)

            # Validar según el formato del fichero
            if file_path.suffix.lower() == ".zip":

                if not is_zipfile(temp_path):

                    raise ValueError("ZIP no válido")

            elif file_path.suffix.lower() == ".csv":

                with temp_path.open("rb") as file:

                    validate_csv(file.read(4096))

            # Una respuesta 200 idéntica no provoca otro procesamiento.
            identical = False
            if file_path.exists():
                with temp_path.open("rb") as incoming, file_path.open("rb") as previous:
                    identical = hashlib.file_digest(incoming, "sha256").digest() == hashlib.file_digest(previous, "sha256").digest()
            if identical:
                temp_path.unlink()
            else:
                temp_path.replace(file_path)
            metadata_temp = metadata_path.with_suffix(".json.part")
            metadata_temp.write_text(json.dumps({"etag": response.headers.get("ETag"),
                                                  "last_modified": response.headers.get("Last-Modified")}), encoding="utf-8")
            metadata_temp.replace(metadata_path)

            LOGGER.info(f"Descargado: {file_path.name}")

            return file_path

        except (requests.RequestException, ValueError) as error:

            temp_path.unlink(missing_ok=True)

            LOGGER.warning(
                f"Intento {attempt}/{attempts} fallido "
                f"para {file_path.name}: {error}"
            )

            if attempt < attempts:

                sleep(2 ** attempt)

            else:

                raise


def same_content(content, file_path):

    if not file_path.exists():

        return False

    new_hash = hashlib.sha256(content).hexdigest()

    old_hash = hashlib.sha256(
        file_path.read_bytes()
    ).hexdigest()

    return new_hash == old_hash


def save_content(content, file_path):

    file_path.parent.mkdir(
        parents=True,
        exist_ok=True
    )

    temp_path = file_path.with_suffix(
        file_path.suffix + ".part"
    )

    temp_path.write_bytes(content)

    temp_path.replace(file_path)

    LOGGER.info(f"Guardado: {file_path.name}")

    return file_path
