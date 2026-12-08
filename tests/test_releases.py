"""Descarga verificada: pruebas offline, incluyendo redirecciones y fallos."""

import hashlib
from io import BytesIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from no2_madrid.delivery.releases import bootstrap_release, download_asset, load_manifest
from no2_madrid.delivery.bundle import export_bundle
import test_delivery


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.payload = b"verified-artifact"
        self.manifest = {"version": 1, "provider": "github_release", "repository": "owner/repo",
                         "tag": "demo-v1", "asset_id": 123, "asset_name": "demo_bundle.zip", "size_bytes": len(self.payload),
                         "sha256": hashlib.sha256(self.payload).hexdigest()}

    def test_requires_fixed_asset_version_and_checksum(self):
        path = self.root/"manifest.json"
        for field, value in [("tag", "latest"), ("repository", "../bad"), ("asset_id", True),
                             ("size_bytes", 300*1024*1024), ("sha256", "bad"), ("asset_name", "../bad.zip")]:
            with self.subTest(field=field):
                path.write_text(json.dumps({**self.manifest, field: value}))
                with self.assertRaises(ValueError):
                    load_manifest(path)

    @patch("no2_madrid.delivery.releases.build_opener")
    def test_public_download_uses_release_url_without_rest_api_or_token(self, build):
        build.return_value.open.side_effect = [
            HTTPError("https://github.com/asset", 302, "redirect",
                      {"Location": "https://release-assets.githubusercontent.com/asset"}, None),
            BytesIO(self.payload)]
        download_asset(self.manifest, self.root/"download.zip")
        requests = [call.args[0] for call in build.return_value.open.call_args_list]
        self.assertEqual(requests[0].full_url, "https://github.com/owner/repo/releases/download/demo-v1/demo_bundle.zip")
        self.assertTrue(all("api.github.com" not in request.full_url for request in requests))
        self.assertTrue(all(request.get_header("Authorization") is None for request in requests))

    @patch("no2_madrid.delivery.releases.build_opener")
    def test_api_rate_limit_is_reported_without_request_details(self, build):
        build.return_value.open.side_effect = HTTPError("https://api.github.com/private", 403, "secret",
                                                       {"X-RateLimit-Remaining": "0"}, None)
        with self.assertRaisesRegex(ValueError, "Cuota REST") as caught:
            download_asset(self.manifest, self.root/"download.zip", "secret")
        self.assertNotIn("secret", str(caught.exception))

    @patch("no2_madrid.delivery.releases.build_opener")
    def test_redirect_never_receives_github_token(self, build):
        build.return_value.open.side_effect = [
            HTTPError("https://api.github.com/asset", 302, "redirect",
                      {"Location": "https://release-assets.githubusercontent.com/asset?signed=private"}, None),
            BytesIO(self.payload)]
        target = self.root/"download.zip"
        download_asset(self.manifest, target, "test-secret")
        calls = build.return_value.open.call_args_list
        self.assertEqual(calls[0].args[0].get_header("Authorization"), "Bearer test-secret")
        self.assertIsNone(calls[1].args[0].get_header("Authorization"))
        self.assertEqual(target.read_bytes(), self.payload)

    @patch("no2_madrid.delivery.releases.build_opener")
    def test_untrusted_or_http_redirect_is_rejected(self, build):
        for url in ["https://evil.example/asset", "http://api.github.com/asset",
                    "https://api.github.com.evil.example/asset"]:
            with self.subTest(url=url):
                build.return_value.open.side_effect = HTTPError("https://api.github.com", 302, "",
                                                               {"Location": url}, None)
                with self.assertRaisesRegex(ValueError, "fuera de GitHub"):
                    download_asset(self.manifest, self.root/"download.zip", "test-secret")

    @patch("no2_madrid.delivery.releases.build_opener")
    def test_corruption_and_truncation_leave_no_partial_file(self, build):
        for payload in [b"bad", b"x"*len(self.payload), self.payload+b"extra"]:
            build.return_value.open.side_effect = None
            build.return_value.open.return_value = BytesIO(payload)
            with self.assertRaises(ValueError):
                download_asset(self.manifest, self.root/"download.zip")
            self.assertEqual(list(self.root.iterdir()), [])

    @patch("no2_madrid.delivery.releases.build_opener")
    def test_private_asset_failure_does_not_expose_credentials(self, build):
        build.return_value.open.side_effect = HTTPError("https://private?token=test-secret", 404, "test-secret", {}, None)
        with self.assertRaisesRegex(ValueError, "GITHUB_ARTIFACT_TOKEN") as caught:
            download_asset(self.manifest, self.root/"download.zip", "test-secret")
        self.assertNotIn("test-secret", str(caught.exception))

    @patch("no2_madrid.delivery.releases.download_asset")
    def test_existing_data_skips_download_even_without_manifest(self, download):
        (self.root/"keep").write_text("existing")
        self.assertEqual(bootstrap_release(self.root, self.root/"missing.json")["status"], "existing_data")
        download.assert_not_called()

    @patch("no2_madrid.delivery.releases.build_opener")
    def test_download_and_restore_roundtrip(self, build):
        fixture = test_delivery.DeliveryTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        exported = export_bundle(fixture.source, fixture.archive, days=8)
        payload = fixture.archive.read_bytes()
        path = self.root/"manifest.json"
        path.write_text(json.dumps({**self.manifest, "size_bytes": len(payload), "sha256": exported["sha256"]}))
        build.return_value.open.return_value = BytesIO(payload)
        target = self.root/"processed"
        result = bootstrap_release(target, path, "test-secret")
        self.assertEqual(result["status"], "restored")
        self.assertTrue((target/"predictions/forecasts.sqlite").is_file())
        self.assertEqual((target/"models/final_24h.joblib").read_bytes(), b"fixture-model-not-loaded")
