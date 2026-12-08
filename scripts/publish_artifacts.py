"""Publicar una versión fija y verificar su descarga antes de actualizar el manifiesto."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen
from zipfile import ZipFile

from no2_madrid.delivery.releases import download_asset


def github_request(token, url, method="GET", data=None, content_type="application/json", missing_ok=False):
    headers = {"Authorization": "Bearer " + token, "User-Agent": "no2-madrid-publisher",
               "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2026-03-10",
               "Content-Type": content_type}
    body = json.dumps(data).encode() if isinstance(data, dict) else data
    try:
        with urlopen(Request(url, data=body, headers=headers, method=method), timeout=60) as response:
            return json.load(response)
    except HTTPError as error:
        with error:
            if missing_ok and error.code == 404:
                return None
            raise ValueError(f"GitHub HTTP {error.code} al publicar; no se modificó el manifiesto") from None
    except (URLError, TimeoutError):
        raise ValueError("No se pudo contactar con GitHub al publicar") from None


def publishing_token(repository):
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if not token:
        result = subprocess.run(
            ["git", "credential", "fill"],
            input=f"protocol=https\nhost=github.com\npath={repository}.git\n\n",
            text=True, capture_output=True, timeout=20,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never"})
        credentials = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
        token = credentials.get("password")
    if not token:
        raise ValueError("Configurar GH_TOKEN con Contents:write o iniciar sesión con Git")
    return token


def publish(repository, tag, archive, output):
    if (not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*/[A-Za-z0-9][A-Za-z0-9_.-]*", repository)
            or not re.fullmatch(r"[A-Za-z0-9_.-]+", tag) or tag.lower() == "latest"):
        raise ValueError("Repositorio o tag fijo inválido")
    archive = Path(archive)
    payload = archive.read_bytes()
    checksum = hashlib.sha256(payload).hexdigest()
    expected = archive.with_suffix(archive.suffix + ".sha256").read_text().split()[0]
    if checksum != expected:
        raise ValueError("El checksum local no coincide; no se publicará")
    with ZipFile(archive) as source:
        snapshot = json.loads(source.read("manifest.json"))
    token = publishing_token(repository)
    base = f"https://api.github.com/repos/{repository}"

    def request(url, method="GET", data=None, content_type="application/json", missing_ok=False):
        return github_request(token, url, method, data, content_type, missing_ok)

    release = request(base + "/releases/tags/" + quote(tag, safe=""), missing_ok=True)
    if release is None:
        commit = os.environ.get("GITHUB_SHA")
        provenance = {"target_commitish": commit} if commit and re.fullmatch(r"[0-9a-f]{40}", commit) else {}
        release = request(base + "/releases", "POST", {
            **provenance,
            "tag_name": tag, "name": "NO2 Madrid · " + tag, "draft": True,
            "body": "Instantánea real para demo: modelo congelado, datos horarios y predicciones archivadas. "
                    "Fechas originales; no es ingesta continua. Integridad SHA256 fijada en deployment/artifact.json."})
    # Nunca reemplazar assets: cada actualización utiliza un tag nuevo.
    assets = {asset["name"]: asset for asset in request(base + f"/releases/{release['id']}/assets?per_page=100")}
    asset = assets.get(archive.name)
    upload_url = f"https://uploads.github.com/repos/{repository}/releases/{release['id']}/assets?name="
    if asset is None:
        if not release["draft"]:
            raise ValueError("La release publicada no tiene este paquete: utilizar un tag nuevo")
        asset = request(upload_url + quote(archive.name), "POST", payload, "application/zip")
    manifest = {"version": 1, "provider": "github_release", "repository": repository, "tag": tag,
                "asset_id": asset["id"], "asset_name": archive.name, "size_bytes": len(payload),
                "sha256": checksum, "model_sha256": snapshot["model_sha256"],
                "start_timestamp": snapshot["start_timestamp"], "end_timestamp": snapshot["end_timestamp"]}
    if os.environ.get("GITHUB_SHA"):
        manifest["producer_commit"] = os.environ["GITHUB_SHA"]
    with tempfile.TemporaryDirectory() as temporary:
        download_asset(manifest, Path(temporary) / "verified.zip", token)
    checksum_name = archive.name + ".sha256"
    checksum_bytes = f"{checksum}  {archive.name}\n".encode("ascii")
    if checksum_name not in assets:
        if not release["draft"]:
            raise ValueError("Falta el checksum en la release publicada; utilizar un tag nuevo")
        request(upload_url + quote(checksum_name), "POST", checksum_bytes, "text/plain")
    else:
        checksum_manifest = {**manifest, "asset_id": assets[checksum_name]["id"],
                             "size_bytes": len(checksum_bytes),
                             "sha256": hashlib.sha256(checksum_bytes).hexdigest()}
        with tempfile.TemporaryDirectory() as temporary:
            download_asset(checksum_manifest, Path(temporary) / "verified.sha256", token)
    if release["draft"]:
        release = request(base + f"/releases/{release['id']}", "PATCH", {"draft": False, "make_latest": "false"})
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary_output = output.with_suffix(".tmp")
    temporary_output.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    temporary_output.replace(output)
    return {"release": release["html_url"], "sha256": checksum, "download_verified": True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", default="jiehao-xu/no2_madrid")
    parser.add_argument("--tag", required=True)
    parser.add_argument("--archive", type=Path, default=Path("artifacts/render/demo_bundle.zip"))
    parser.add_argument("--output", type=Path, default=Path("deployment/artifact.json"))
    args = parser.parse_args()
    try:
        print(json.dumps(publish(args.repository, args.tag, args.archive, args.output), indent=2))
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        parser.exit(1, f"Publicación fallida: {error}\n")


if __name__ == "__main__":
    main()
