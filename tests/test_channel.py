"""Generaciones coherentes, rechazo de retrocesos y continuidad ante fallos."""

import asyncio
from contextlib import suppress
import hashlib
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from starlette.requests import Request
from fastapi.testclient import TestClient

from no2_madrid.api.config import Settings
from no2_madrid.api.dependencies import get_settings
from no2_madrid.api.main import create_app
from no2_madrid.delivery.bundle import export_bundle
from no2_madrid.delivery.channel import SnapshotChannel, fetch_manifest, follow_channel, read_channel
import test_delivery


class ChannelTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.config = {"version": 1, "repository": "owner/repo", "refresh_seconds": 300,
                       "manifest_url": "https://raw.githubusercontent.com/owner/repo/operational-data/artifact.json",
                       "model_sha256": hashlib.sha256(b"fixture-model-not-loaded").hexdigest()}
        self.path = self.root/"channel.json"
        self.path.write_text(json.dumps(self.config))

    def fixture(self):
        fixture = test_delivery.DeliveryTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        result = export_bundle(fixture.source, fixture.archive, days=8)
        payload = fixture.archive.read_bytes()
        manifest = {"version": 1, "provider": "github_release", "repository": "owner/repo",
                    "tag": "operational-123-1", "asset_id": 123, "asset_name": "bundle.zip",
                    "size_bytes": len(payload), "sha256": result["sha256"],
                    "end_timestamp": result["manifest"]["end_timestamp"], "model_sha256": self.config["model_sha256"]}
        return payload, manifest

    def test_channel_cannot_use_another_host_or_unbounded_poll_interval(self):
        for field, value in [("manifest_url", "https://evil.example/data"), ("refresh_seconds", 1),
                             ("repository", "../bad"), ("model_sha256", "bad")]:
            with self.subTest(field=field):
                self.path.write_text(json.dumps({**self.config, field: value}))
                with self.assertRaises(ValueError):
                    read_channel(self.path)

    @patch("no2_madrid.delivery.channel.fetch_manifest")
    @patch("no2_madrid.delivery.releases.download_asset")
    def test_verified_snapshot_is_served_and_unchanged_snapshot_is_not_downloaded_again(self, download, fetch):
        payload, manifest = self.fixture()
        fetch.return_value = manifest
        download.side_effect = lambda manifest, path, token=None: path.write_bytes(payload)
        channel = SnapshotChannel(self.root/"serving", self.path)
        target = channel.refresh()
        self.assertTrue((target/"predictions/forecasts.sqlite").is_file())
        with TestClient(create_app(Settings(_env_file=None, environment="test", processed_dir=self.root/"serving"))) as client:
            client.app.state.active_processed_dir = target
            data = client.get("/dashboard/data").json()
            self.assertEqual(data["deployment_mode"], "scheduled")
            self.assertEqual(data["forecast"]["prediction"], 23.3)
            self.assertTrue(any("GitHub Actions" in item for item in data["warnings"]))
        self.assertEqual(channel.refresh(), target)
        download.assert_called_once()

    @patch("no2_madrid.delivery.channel.fetch_manifest")
    @patch("no2_madrid.delivery.releases.download_asset")
    def test_corruption_does_not_replace_previous_generation(self, download, fetch):
        payload, manifest = self.fixture()
        fetch.return_value = manifest
        download.side_effect = lambda manifest, path, token=None: path.write_bytes(payload)
        channel = SnapshotChannel(self.root/"serving", self.path)
        previous = channel.refresh()
        fetch.return_value = {**manifest, "sha256": "0"*64}
        with self.assertRaisesRegex(ValueError, "checksum"):
            channel.refresh()
        self.assertEqual(channel.active, previous)
        self.assertTrue((previous/"predictions/forecasts.sqlite").is_file())

    @patch("no2_madrid.delivery.channel.fetch_manifest")
    @patch("no2_madrid.delivery.releases.download_asset")
    def test_changed_model_and_older_data_are_rejected(self, download, fetch):
        payload, manifest = self.fixture()
        fetch.return_value = manifest
        download.side_effect = lambda manifest, path, token=None: path.write_bytes(payload)
        channel = SnapshotChannel(self.root/"serving", self.path)
        channel.config["model_sha256"] = "0"*64
        with self.assertRaisesRegex(ValueError, "modelo congelado"):
            channel.refresh()
        self.assertEqual(channel.active, channel.base)
        channel.config["model_sha256"] = self.config["model_sha256"]
        previous = channel.refresh()
        fetch.return_value = {**manifest, "sha256": "1"*64, "end_timestamp": "2020-01-01T00:00:00+00:00"}
        with self.assertRaisesRegex(ValueError, "retroceder"):
            channel.refresh()
        self.assertEqual(channel.active, previous)

    def test_request_captures_one_generation_even_if_channel_changes(self):
        app = create_app(Settings(_env_file=None, environment="test"))
        app.state.active_processed_dir = self.root/"one"
        settings = get_settings(Request({"type": "http", "app": app}))
        app.state.active_processed_dir = self.root/"two"
        self.assertEqual(settings.processed_dir, self.root/"one")
        self.assertEqual(settings.ledger_path.parent.parent, settings.observations_path.parent.parent)
        self.assertEqual(get_settings(Request({"type": "http", "app": app})).processed_dir, self.root/"two")

    def test_failed_background_refresh_retains_available_data(self):
        async def exercise():
            channel = SimpleNamespace(config={"refresh_seconds": 300}, refresh=lambda: (_ for _ in ()).throw(ValueError()))
            app = SimpleNamespace(state=SimpleNamespace(active_processed_dir=self.root/"previous"))
            task = asyncio.create_task(follow_channel(app, channel))
            await asyncio.sleep(.05)
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
            self.assertEqual(app.state.active_processed_dir, self.root/"previous")
        with self.assertLogs("no2_madrid.api", level="WARNING"):
            asyncio.run(exercise())
