"""Actualizar la generación servida sin mezclar archivos ni sobrescribir la pipeline."""

import asyncio
import hashlib
import json
import logging
from pathlib import Path
import re
import shutil
import tempfile
import time
from urllib.request import Request, build_opener

from no2_madrid.delivery.releases import NoRedirect, bootstrap_release, validate_manifest


LOGGER = logging.getLogger("no2_madrid.api")


def read_channel(path):
    config = json.loads(Path(path).read_text(encoding="utf-8"))
    repository = config.get("repository", "")
    expected = f"https://raw.githubusercontent.com/{repository}/operational-data/artifact.json"
    if (config.get("version") != 1
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*/[A-Za-z0-9][A-Za-z0-9_.-]*", repository)
            or config.get("manifest_url") != expected
            or not re.fullmatch(r"[0-9a-f]{64}", config.get("model_sha256", ""))
            or type(config.get("refresh_seconds")) is not int or not 60 <= config["refresh_seconds"] <= 3600):
        raise ValueError("Canal de actualización inválido")
    return config


def fetch_manifest(config):
    request = Request(config["manifest_url"], headers={"User-Agent": "no2-madrid-channel", "Cache-Control": "no-cache"})
    try:
        with build_opener(NoRedirect()).open(request, timeout=20) as response:
            payload = response.read(16 * 1024 + 1)
        if len(payload) > 16 * 1024:
            raise ValueError("Manifiesto remoto demasiado grande")
        manifest = validate_manifest(json.loads(payload))
    except Exception:
        # No imprimir cuerpos HTTP, URLs firmadas ni variables del entorno.
        raise ValueError("Canal no disponible o manifiesto remoto inválido") from None
    if manifest["repository"] != config["repository"] or manifest.get("model_sha256") != config["model_sha256"]:
        raise ValueError("El canal no corresponde al repositorio/modelo autorizado")
    return manifest


class SnapshotChannel:
    def __init__(self, processed_dir, config_path):
        self.config = read_channel(config_path)
        self.base = Path(processed_dir).resolve()
        self.root = self.base.parent / (self.base.name + "-releases")
        self.active = self.base
        self.digest = None
        self.end = None
        initial = self.base / "manifest.json"
        if initial.is_file():
            from datetime import datetime
            self.end = datetime.fromisoformat(json.loads(initial.read_text(encoding="utf-8"))["end_timestamp"])
        self.retired = []

    def refresh(self):
        """Devuelve un destino completo. Ante un fallo, el llamante conserva el anterior."""
        manifest = fetch_manifest(self.config)
        if manifest["sha256"] == self.digest:
            return self.active
        from datetime import datetime
        end = datetime.fromisoformat(manifest["end_timestamp"])
        if end.tzinfo is None or (self.end is not None and end < self.end):
            raise ValueError("El canal intenta retroceder a datos anteriores")
        target = self.root / manifest["sha256"]
        self.root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="manifest-", dir=self.root) as temporary:
            path = Path(temporary) / "artifact.json"
            path.write_text(json.dumps(manifest), encoding="utf-8")
            bootstrap_release(target, path, token="")  # Canal público: no heredar un token viejo del entorno.
        model = target / "models/final_24h.joblib"
        with model.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        if digest != self.config["model_sha256"]:
            raise ValueError("El paquete intenta cambiar el modelo congelado")
        previous = self.active
        self.active, self.digest, self.end = target, manifest["sha256"], end
        if previous != self.base:
            self.retired.append((previous, time.monotonic()))
        # Una hora de margen protege consultas/llamadas de Gemini en curso.
        for directory, retired_at in list(self.retired):
            if time.monotonic() - retired_at < 3600 or directory == self.active:
                continue
            if directory.resolve().parent != self.root.resolve() or not re.fullmatch(r"[0-9a-f]{64}", directory.name):
                raise ValueError("Generación fuera del almacén de despliegue")
            shutil.rmtree(directory)
            self.retired.remove((directory, retired_at))
        return target


async def follow_channel(app, channel):
    while True:
        try:
            target = await asyncio.to_thread(channel.refresh)
            # Cada petición captura esta configuración una sola vez con Depends.
            app.state.active_processed_dir = target
            app.state.channel_active = True
        except Exception as error:
            LOGGER.warning("Actualización remota fallida (%s); se conserva la última generación", type(error).__name__)
        await asyncio.sleep(channel.config["refresh_seconds"])
