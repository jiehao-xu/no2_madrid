"""Descarga de artefactos fijados en Git, sin exponer credenciales a redirecciones."""

import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener


MAX_BYTES = 256 * 1024 * 1024


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def load_manifest(path):
    return validate_manifest(json.loads(Path(path).read_text(encoding="utf-8")))


def validate_manifest(manifest):
    if not isinstance(manifest, dict):
        raise ValueError("El manifiesto debe ser un objeto JSON")
    if (manifest.get("version") != 1 or manifest.get("provider") != "github_release"
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*/[A-Za-z0-9][A-Za-z0-9_.-]*", manifest.get("repository", ""))
            or not re.fullmatch(r"[A-Za-z0-9_.-]+", manifest.get("tag", ""))
            or manifest["tag"].lower() == "latest"
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", manifest.get("asset_name", ""))
            or type(manifest.get("asset_id")) is not int or manifest["asset_id"] <= 0
            or type(manifest.get("size_bytes")) is not int or not 0 < manifest["size_bytes"] <= MAX_BYTES
            or not re.fullmatch(r"[0-9a-f]{64}", manifest.get("sha256", ""))):
        raise ValueError("Manifiesto de release inválido: se requiere versión, asset y SHA256 fijos")
    return manifest


def download_asset(manifest, destination, token=None):
    """Verifica tamaño/SHA antes de publicar el archivo; token sólo para api.github.com."""
    if token:
        url = f"https://api.github.com/repos/{manifest['repository']}/releases/assets/{manifest['asset_id']}"
    else:
        # La descarga pública no consume la cuota REST por IP, compartida en hosts cloud.
        url = (f"https://github.com/{manifest['repository']}/releases/download/"
               f"{quote(manifest['tag'], safe='')}/{quote(manifest['asset_name'], safe='')}")
    opener = build_opener(NoRedirect())
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        for _ in range(4):
            parsed = urlparse(url)
            hostname = parsed.hostname or ""
            if (parsed.scheme != "https" or parsed.username or parsed.password
                    or parsed.port not in (None, 443)
                    or not (hostname in {"api.github.com", "github.com"}
                            or hostname.endswith(".githubusercontent.com"))):
                raise ValueError("Redirección del artefacto fuera de GitHub")
            headers = {"Accept": "application/octet-stream", "User-Agent": "no2-madrid-artifacts"}
            if hostname == "api.github.com":
                headers["X-GitHub-Api-Version"] = "2026-03-10"
                if token:
                    headers["Authorization"] = "Bearer " + token
            try:
                response = opener.open(Request(url, headers=headers), timeout=30)
            except HTTPError as error:
                with error:
                    if error.code in {301, 302, 303, 307, 308} and error.headers.get("Location"):
                        url = error.headers["Location"]
                        continue
                    if error.code in {403, 429} and error.headers.get("X-RateLimit-Remaining") == "0":
                        raise ValueError("Cuota REST de GitHub agotada; usar descarga pública sin token o revisar su cuota") from None
                    detail = ("comprobar GITHUB_ARTIFACT_TOKEN y acceso al release" if token
                              else "comprobar que la release y el asset sean públicos y accesibles")
                    raise ValueError(f"GitHub HTTP {error.code}: {detail}") from None
            with response, tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as stream:
                temporary = Path(stream.name)
                try:
                    digest = hashlib.sha256()
                    count = 0
                    while block := response.read(64 * 1024):
                        count += len(block)
                        if count > manifest["size_bytes"]:
                            raise ValueError("El tamaño del artefacto supera el manifiesto")
                        digest.update(block)
                        stream.write(block)
                    if count != manifest["size_bytes"] or digest.hexdigest() != manifest["sha256"]:
                        raise ValueError("El tamaño o checksum del artefacto no coincide")
                    stream.close()
                    temporary.replace(destination)
                finally:
                    stream.close()
                    temporary.unlink(missing_ok=True)
            return destination
        raise ValueError("Demasiadas redirecciones al descargar el artefacto")
    except (URLError, TimeoutError, OSError):
        raise ValueError("No se pudo descargar el artefacto de GitHub; comprobar conexión y token") from None


def bootstrap_release(processed_dir, manifest_path, token=None):
    target = Path(processed_dir).resolve()
    if target.exists() and any(target.iterdir()):
        return {"status": "existing_data"}
    manifest = load_manifest(manifest_path)
    from no2_madrid.delivery.serve import bootstrap_snapshot
    with tempfile.TemporaryDirectory(prefix="no2-release-") as temporary:
        archive = Path(temporary) / "snapshot.zip"
        download_asset(manifest, archive, token=token if token is not None else os.environ.get("GITHUB_ARTIFACT_TOKEN"))
        archive.with_suffix(".zip.sha256").write_text(manifest["sha256"], encoding="ascii")
        return bootstrap_snapshot(target, archive)


def main():
    """Restauración local: misma verificación que el arranque en Render."""
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=Path("deployment/artifact.json"))
    parser.add_argument("--processed-dir", type=Path, default=Path("data/processed"))
    args = parser.parse_args()
    print(json.dumps(bootstrap_release(args.processed_dir, args.manifest)))


if __name__ == "__main__":
    main()
