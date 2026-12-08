"""Ciclo horario de Actions: continuar desde la última release y publicar el canal."""

import argparse
from datetime import datetime, timezone
from functools import partial
import json
import os
from pathlib import Path
import re
import tempfile

from no2_madrid.delivery.bundle import export_bundle
from no2_madrid.delivery.channel import fetch_manifest, read_channel
from no2_madrid.delivery.releases import bootstrap_release, load_manifest
from no2_madrid.processing.utils import PROCESSED_DIR, PROJECT_ROOT
from no2_madrid.modeling.runtime import write_status
from publish_artifacts import github_request, publish, publishing_token


def advance_channel(manifest, token):
    """Una rama con un único JSON; el ref cambia sólo después de publicar/verificar el ZIP."""
    base = f"https://api.github.com/repos/{manifest['repository']}"
    request = partial(github_request, token)
    ref = request(base + "/git/ref/heads/operational-data", missing_ok=True)
    tree = request(base + "/git/trees", "POST", {"tree": [
        {"path": "artifact.json", "mode": "100644", "type": "blob", "content": json.dumps(manifest, indent=2) + "\n"}]})
    commit = request(base + "/git/commits", "POST", {
        "message": "Actualiza datos operativos " + manifest["end_timestamp"], "tree": tree["sha"],
        "parents": [ref["object"]["sha"]] if ref else []})
    if ref:
        request(base + "/git/refs/heads/operational-data", "PATCH", {"sha": commit["sha"], "force": False})
    else:
        request(base + "/git/refs", "POST", {"ref": "refs/heads/operational-data", "sha": commit["sha"]})


def restore_latest(channel_path, seed_path, processed_dir):
    config = read_channel(channel_path)
    try:
        manifest = fetch_manifest(config)
    except ValueError:
        # Sólo el primer arranque puede usar la semilla. Un fallo del canal ya
        # existente NO debe retroceder y perder los pronósticos de los últimos ciclos.
        token = publishing_token(config["repository"])
        ref = github_request(token, f"https://api.github.com/repos/{config['repository']}/git/ref/heads/operational-data", missing_ok=True)
        if ref is not None:
            raise ValueError("El canal existe pero no se pudo leer; se cancela para conservar el estado") from None
        manifest = load_manifest(seed_path)
    if manifest.get("model_sha256") != config["model_sha256"] or manifest["repository"] != config["repository"]:
        raise ValueError("El estado inicial no pertenece al modelo/repositorio autorizado")
    with tempfile.TemporaryDirectory() as temporary:
        path = Path(temporary)/"artifact.json"
        path.write_text(json.dumps(manifest), encoding="utf-8")
        bootstrap_release(processed_dir, path, token="")
    return manifest


def run_update(channel_path, seed_path, output_dir, *, publish_result=False):
    from no2_madrid.orchestration.realtime import run_cycle
    from no2_madrid.ingestion import calendar as calendar_ingestion, traffic as traffic_ingestion
    from no2_madrid.ingestion import air_quality as air_ingestion, weather as weather_ingestion
    processed = PROCESSED_DIR
    if processed.exists() and any(processed.iterdir()):
        raise ValueError("Este comando requiere un checkout limpio sin data/processed; no modifica la pipeline local")
    previous = restore_latest(channel_path, seed_path, processed)
    # El modelo congelado no necesita tráfico, pero se sigue manteniendo la cuarta
    # fuente integrada. El calendario se revalida para recoger correcciones/festivos.
    calendar_ingestion.download_calendar()
    # Nombre estable + índice anterior portátil: permite comparar incluso horas
    # retiradas de un snapshot, sin volver a transformar el mes entero.
    for source in [air_ingestion, weather_ingestion]:
        path = source.download_realtime()
        path.replace(path.with_name("current.csv"))
    try:
        path = traffic_ingestion.download_realtime()
        path.replace(path.with_name("current.xml"))
    except Exception:
        # Tráfico no participa en los 61 predictores del modelo congelado.
        # Su indisponibilidad no bloquea la actualización de aire/meteorología.
        print("::warning::Tráfico no disponible; se conservan sus datos anteriores sin imputar mediciones")
    result = run_cycle(download=False, monitoring_dir=output_dir/"monitoring")
    result["checked_at"] = datetime.now(timezone.utc).isoformat()
    write_status(processed/"predictions/latest_cycle.json", result)
    output_dir.mkdir(parents=True, exist_ok=True)
    write_status(output_dir/"cycle.json", result)
    archive = output_dir/"operational_bundle.zip"
    exported = export_bundle(processed, archive)
    if exported["manifest"]["model_sha256"] != previous["model_sha256"]:
        raise ValueError("El ciclo ha cambiado el modelo congelado")
    summary = {"status": result["status"], "sha256": exported["sha256"],
               "integrated_hours": (result.get("processing") or {}).get("integrated_hours"),
               "end_timestamp": exported["manifest"]["end_timestamp"], "published": False}
    if publish_result:
        run = os.environ.get("GITHUB_RUN_ID", datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S"))
        attempt = os.environ.get("GITHUB_RUN_ATTEMPT", "1")
        if not re.fullmatch(r"[0-9]+", run) or not re.fullmatch(r"[0-9]+", attempt):
            raise ValueError("ID de ejecución inválido")
        tag = f"operational-{run}-{attempt}"
        manifest_path = output_dir/"artifact.json"
        publication = publish(previous["repository"], tag, archive, manifest_path)
        manifest = load_manifest(manifest_path)
        advance_channel(manifest, publishing_token(previous["repository"]))
        summary.update(published=True, release=publication["release"])
    write_status(output_dir/"summary.json", summary)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--publish", action="store_true", help="Publicar release y avanzar operational-data")
    args = parser.parse_args()
    result = run_update(PROJECT_ROOT/"deployment/channel.json", PROJECT_ROOT/"deployment/artifact.json",
                        PROJECT_ROOT/"reports/cloud", publish_result=args.publish)
    print(json.dumps(result, indent=2))
    if result["status"] == "unavailable":
        print("::warning::Sin predicción nueva: controles de calidad no superados; se publica el estado real y se conserva la anterior")


if __name__ == "__main__":
    main()
