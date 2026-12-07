"""Actualizar artefactos versionables de Render con una instantánea real local."""

import argparse
import json
from pathlib import Path
from zipfile import ZipFile

import joblib

from no2_madrid.delivery.bundle import export_bundle
from no2_madrid.processing.utils import PROCESSED_DIR


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--processed-dir", type=Path, default=PROCESSED_DIR)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    snapshot = root / "artifacts/render/demo_bundle.zip"
    result = export_bundle(args.processed_dir, snapshot)
    with ZipFile(snapshot) as archive:
        model_bytes = archive.read("models/final_24h.joblib")
    model_path = root / "artifacts/models/final_24h.joblib"
    model_path.parent.mkdir(parents=True, exist_ok=True)
    model_path.write_bytes(model_bytes)
    model_path.with_suffix(".joblib.sha256").write_text(
        f"{result['manifest']['model_sha256']}  {model_path.name}\n", encoding="ascii")
    bundle = joblib.load(model_path)  # Sólo el modelo local de confianza, no descargas externas.
    metadata = {"model_sha256": result["manifest"]["model_sha256"], "model_name": bundle["metadata"]["model_name"],
                "horizon_hours": bundle["metadata"]["horizon_hours"],
                "availability_delay_hours": bundle["metadata"]["availability_delay_hours"],
                "predictor_count": len(bundle["predictors"]), "predictors": bundle["predictors"]}
    model_path.with_name("metadata.json").write_text(json.dumps(metadata, indent=2, ensure_ascii=False), encoding="utf-8")
    manifest = result["manifest"]
    (snapshot.parent / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({"snapshot": "artifacts/render/demo_bundle.zip", "snapshot_sha256": result["sha256"],
                      "model": "artifacts/models/final_24h.joblib", "model_sha256": manifest["model_sha256"],
                      "rows": manifest["rows"], "start_timestamp": manifest["start_timestamp"],
                      "end_timestamp": manifest["end_timestamp"]}, indent=2))


if __name__ == "__main__":
    main()
