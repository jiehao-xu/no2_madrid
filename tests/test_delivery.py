"""Integridad, portabilidad y protección contra sobrescritura del paquete real."""

import json
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile

import pandas as pd

from no2_madrid.delivery.bundle import export_bundle, import_bundle
from no2_madrid.modeling.ledger import record_forecast
from no2_madrid.processing.incremental import replace_hours, read_store
from no2_madrid.processing.incremental import atomic_json
from no2_madrid.processing.schemas import INTEGRATED_COLUMNS
import test_api


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        temporary=tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root=Path(temporary.name)
        self.source=self.root/"source"
        model=self.source/"models/final_24h.joblib"
        model.parent.mkdir(parents=True)
        # Sólo se verifica transporte de bytes; no es el modelo de producción.
        model.write_bytes(b"fixture-model-not-loaded")
        calendar=self.source/"calendar/calendar.parquet"
        calendar.parent.mkdir(parents=True)
        pd.DataFrame({"date":pd.date_range("2026-12-01",periods=10)}).to_parquet(calendar,index=False)
        hours=pd.date_range("2026-11-25",periods=240,freq="h",tz="UTC")
        frame=pd.DataFrame({name:1. for name in INTEGRATED_COLUMNS},index=range(len(hours)))
        frame["timestamp"]=hours
        frame["date"]=hours.tz_convert("Europe/Madrid").tz_localize(None).normalize()
        replace_hours(self.source/"integrated/operational",frame,hours)
        record=test_api.forecast_fixture().model_dump(mode="json")
        record.pop("forecast_id")
        record_forecast(self.source/"predictions/forecasts.sqlite",record)
        # Un archivo con secretos deliberadamente fuera de la lista permitida.
        (self.source/".env").write_text("GOOGLE_API_KEY=must-not-be-exported",encoding="utf-8")
        self.archive=self.root/"demo.zip"

    def test_roundtrip_preserves_real_values_and_excludes_secrets(self):
        exported=export_bundle(self.source,self.archive,days=8)
        with ZipFile(self.archive) as archive:
            self.assertNotIn(".env",archive.namelist())
            self.assertFalse(any("must-not-be-exported" in archive.read(name).decode("utf-8",errors="ignore") for name in archive.namelist()))
        target=self.root/"imported"
        imported=import_bundle(self.archive,target)
        frame=read_store(target/"integrated/operational")
        self.assertEqual(len(frame),8*24)
        self.assertEqual(len(frame.columns),30)
        self.assertEqual((target/"models/final_24h.joblib").read_bytes(),b"fixture-model-not-loaded")
        self.assertEqual(exported["manifest"]["model_sha256"],imported["manifest"]["model_sha256"])

    def test_nonempty_destination_is_not_overwritten(self):
        export_bundle(self.source,self.archive,days=8)
        target=self.root/"existing"
        target.mkdir()
        (target/"keep.txt").write_text("keep")
        with self.assertRaisesRegex(ValueError,"vacío"):
            import_bundle(self.archive,target)
        self.assertEqual((target/"keep.txt").read_text(),"keep")

    def test_cloud_checkpoint_preserves_file_hashes_and_rebases_index_paths(self):
        raw = self.source.parent/"raw/realtime/air_quality/current.csv"
        raw.parent.mkdir(parents=True)
        raw.write_text("source bytes")
        index = self.source/"incremental/indexes/fixture.parquet"
        index.parent.mkdir(parents=True)
        index.write_bytes(b"transported-index")
        atomic_json(self.source/"incremental/state.json", {"files": {str(raw.resolve()): {
            "size": raw.stat().st_size, "mtime_ns": raw.stat().st_mtime_ns,
            "sha256": "known-input-digest", "index": str(index.resolve()), "source": "air_quality"}}})
        export_bundle(self.source, self.archive, days=8)
        with ZipFile(self.archive) as archive:
            state = json.loads(archive.read("incremental/state.json"))
            self.assertIn("@raw/realtime/air_quality/current.csv", state["files"])
            self.assertNotIn(str(self.root), json.dumps(state))
        target = self.root/"other-machine/processed"
        import_bundle(self.archive, target)
        state = json.loads((target/"incremental/state.json").read_text())
        entry = state["files"][str((target.parent/"raw/realtime/air_quality/current.csv").resolve())]
        self.assertEqual(entry["sha256"], "known-input-digest")
        self.assertNotIn("mtime_ns", entry)
        self.assertEqual(Path(entry["index"]).read_bytes(), b"transported-index")

    def test_path_traversal_is_rejected(self):
        with ZipFile(self.archive,"w") as archive:
            archive.writestr("../outside.txt","malicious")
        with self.assertRaisesRegex(ValueError,"Ruta"):
            import_bundle(self.archive,self.root/"imported")
        self.assertFalse((self.root/"outside.txt").exists())

    def test_corrupted_member_fails_before_extraction(self):
        export_bundle(self.source,self.archive,days=8)
        corrupt=self.root/"corrupt.zip"
        with ZipFile(self.archive) as source,ZipFile(corrupt,"w") as destination:
            for name in source.namelist():
                payload=source.read(name)
                if name=="models/final_24h.joblib":
                    payload=b"modified-model"
                destination.writestr(name,payload)
        target=self.root/"imported"
        with self.assertRaisesRegex(ValueError,"Checksum"):
            import_bundle(corrupt,target)
        self.assertFalse(target.exists())
