"""Arranque Docker/Render: restauración opcional y Uvicorn como proceso principal."""

import hashlib
import logging
import os
from pathlib import Path
import sys


LOGGER = logging.getLogger(__name__)


def server_command(environment):
    try:
        port = int(environment.get("PORT", "8000"))
    except ValueError:
        raise ValueError("PORT debe ser un número entero") from None
    if not 1 <= port <= 65535:
        raise ValueError("PORT debe estar entre 1 y 65535")
    return [sys.executable, "-m", "uvicorn", "no2_madrid.api.main:app", "--host", "0.0.0.0",
            "--port", str(port), "--workers", "1", "--no-access-log", "--no-proxy-headers"]


def bootstrap_snapshot(processed_dir, bundle_path):
    """Inicializa sólo un destino vacío; no reemplaza datos ya existentes."""
    target = Path(processed_dir).resolve()
    if target.exists() and any(target.iterdir()):
        LOGGER.info("Directorio procesado existente; se conservan sus datos")
        return {"status": "existing_data"}
    bundle = Path(bundle_path).resolve()
    checksum_path = bundle.with_suffix(bundle.suffix + ".sha256")
    if not checksum_path.is_file():
        raise ValueError("Falta el archivo SHA256 de la instantánea de despliegue")
    expected = checksum_path.read_text(encoding="ascii").split()[0]
    with bundle.open("rb") as stream:
        actual = hashlib.file_digest(stream, "sha256").hexdigest()
    if expected != actual:
        raise ValueError("El checksum de la instantánea de despliegue no coincide")
    from no2_madrid.delivery.bundle import import_bundle
    result = import_bundle(bundle, target)
    manifest = result["manifest"]
    LOGGER.info("Instantánea real restaurada: %s horas, periodo %s — %s",
                manifest["rows"], manifest["start_timestamp"], manifest["end_timestamp"])
    return {"status": "restored", "rows": manifest["rows"], "end_timestamp": manifest["end_timestamp"]}


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if os.environ.get("RENDER_EXTERNAL_HOSTNAME"):
        os.environ.setdefault("NO2_API_ENVIRONMENT", "production")
    bundle = os.environ.get("NO2_API_BOOTSTRAP_BUNDLE")
    release_manifest = os.environ.get("NO2_API_ARTIFACT_MANIFEST")
    if bundle and release_manifest:
        LOGGER.error("Configurar sólo NO2_API_ARTIFACT_MANIFEST o NO2_API_BOOTSTRAP_BUNDLE")
        return 2
    if bundle or release_manifest:
        os.environ.setdefault("NO2_API_DEPLOYMENT_MODE", "snapshot")
    command = server_command(os.environ)
    from no2_madrid.api.config import Settings
    from pydantic import ValidationError
    try:
        settings = Settings()
    except ValidationError as error:
        messages = [item["msg"] for item in error.errors(include_input=False, include_context=False)]
        LOGGER.error("Configuración inválida: %s", "; ".join(messages))
        return 2  # No imprimir el ValidationError: podría incluir variables privadas.
    try:
        if release_manifest:
            from no2_madrid.delivery.releases import bootstrap_release
            bootstrap_release(settings.processed_dir, release_manifest)
        elif bundle:
            bootstrap_snapshot(settings.processed_dir, bundle)
    except (ValueError, OSError) as error:
        # Errores sanitizados del descargador; no imprimir URLs firmadas ni tokens.
        LOGGER.error("No se pudo restaurar la instantánea: %s", error)
        return 2
    # Reemplazar el proceso: Uvicorn recibe SIGTERM directamente en despliegues/reinicios.
    os.execv(sys.executable, command)


if __name__ == "__main__":
    sys.exit(main())
