"""Arranque portable, configuración de Render e integridad de sus artefactos."""

import hashlib
import json
from pathlib import Path
import tempfile
import unittest
import os
from unittest.mock import patch
from zipfile import ZipFile

from pydantic import ValidationError

from no2_madrid.api.config import Settings
from no2_madrid.delivery.serve import bootstrap_snapshot, server_command, main


class RenderStartupTests(unittest.TestCase):
    def test_server_uses_render_port_and_one_worker(self):
        command = server_command({"PORT": "10000"})
        self.assertEqual(command[command.index("--host")+1], "0.0.0.0")
        self.assertEqual(command[command.index("--port")+1], "10000")
        self.assertEqual(command[command.index("--workers")+1], "1")
        self.assertIn("--no-access-log", command)

    def test_local_docker_keeps_port_8000_by_default(self):
        command = server_command({})
        self.assertEqual(command[command.index("--port")+1], "8000")

    def test_invalid_port_fails_before_starting(self):
        for value in ["abc", "0", "65536", "-1", ""]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                server_command({"PORT": value})

    def test_invalid_production_config_does_not_log_provider_credentials(self):
        with patch.dict(os.environ, {"NO2_API_ENVIRONMENT":"production", "NO2_API_API_KEY":"short-secret",
                                     "GOOGLE_API_KEY":"never-log-this-provider-key", "NO2_API_BOOTSTRAP_BUNDLE":""}), \
             patch("no2_madrid.delivery.serve.os.execv") as execute, \
             self.assertLogs("no2_madrid.delivery.serve", level="ERROR") as captured:
            self.assertEqual(main(), 2)
        self.assertNotIn("never-log-this-provider-key", " ".join(captured.output))
        self.assertNotIn("short-secret", " ".join(captured.output))
        execute.assert_not_called()

    def test_assigned_hostname_is_added_without_wildcards(self):
        settings = Settings(_env_file=None, environment="production", api_key="x"*32,
                            render_external_hostname="no2-example.onrender.com", allowed_hosts=["localhost"])
        self.assertEqual(settings.allowed_hosts, ["localhost", "no2-example.onrender.com"])
        with self.assertRaises(ValidationError):
            Settings(_env_file=None, render_external_hostname="https://bad.example/path")

    def test_existing_processed_data_is_never_replaced(self):
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary)/"processed"
            target.mkdir()
            (target/"keep.txt").write_text("existing")
            result = bootstrap_snapshot(target, Path(temporary)/"missing.zip")
            self.assertEqual(result["status"], "existing_data")
            self.assertEqual((target/"keep.txt").read_text(), "existing")

    def test_invalid_checksum_rejected_before_import(self):
        with tempfile.TemporaryDirectory() as temporary:
            archive = Path(temporary)/"snapshot.zip"
            archive.write_bytes(b"not-the-expected-snapshot")
            archive.with_suffix(".zip.sha256").write_text("0"*64+" snapshot.zip\n")
            target = Path(temporary)/"processed"
            with self.assertRaisesRegex(ValueError, "checksum"):
                bootstrap_snapshot(target, archive)
            self.assertFalse(target.exists())

    def test_committed_snapshot_and_model_have_matching_checksums(self):
        root = Path(__file__).resolve().parents[1]
        archive = root/"artifacts/render/demo_bundle.zip"
        expected = archive.with_suffix(".zip.sha256").read_text().split()[0]
        self.assertEqual(hashlib.sha256(archive.read_bytes()).hexdigest(), expected)
        with ZipFile(archive) as zip_file:
            manifest = json.loads(zip_file.read("manifest.json"))
            for name, checksum in manifest["files"].items():
                self.assertEqual(hashlib.sha256(zip_file.read(name)).hexdigest(), checksum)
                self.assertFalse(name.startswith(".env"))
            self.assertEqual(zip_file.read("models/final_24h.joblib"), (root/"artifacts/models/final_24h.joblib").read_bytes())
            self.assertEqual(manifest["kind"], "real_operational_snapshot")
            self.assertEqual(manifest["columns"], 30)

    def test_fresh_directory_bootstraps_real_archived_predictions(self):
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary)/"processed"
            result = bootstrap_snapshot(target, root/"artifacts/render/demo_bundle.zip")
            self.assertEqual(result["status"], "restored")
            self.assertTrue((target/"predictions/forecasts.sqlite").is_file())
            self.assertTrue(any((target/"integrated/operational").glob("*.parquet")))
            self.assertEqual(bootstrap_snapshot(target, root/"artifacts/render/demo_bundle.zip")["status"], "existing_data")


if __name__ == "__main__":
    unittest.main()
