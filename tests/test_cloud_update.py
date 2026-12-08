"""El canal sólo avanza después de publicar; un fallo no reinicia el estado."""

import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch, Mock


SCRIPTS = Path(__file__).resolve().parents[1]/"scripts"
with patch.object(sys, "path", [str(SCRIPTS), *sys.path]):
    spec = importlib.util.spec_from_file_location("cloud_update_script", SCRIPTS/"update_cloud.py")
    cloud = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cloud)


class CloudUpdateTests(unittest.TestCase):
    @patch.object(cloud, "github_request")
    def test_channel_update_is_a_single_non_forced_ref_change(self, request):
        request.side_effect = [{"object": {"sha": "previous"}}, {"sha": "tree"}, {"sha": "next"}, {}]
        manifest = {"repository": "owner/repo", "end_timestamp": "2026-12-08T14:00:00+00:00"}
        cloud.advance_channel(manifest, "synthetic-token")
        commit = request.call_args_list[2]
        self.assertEqual(commit.args[3]["parents"], ["previous"])
        final = request.call_args_list[3]
        self.assertTrue(final.args[1].endswith("/git/refs/heads/operational-data"))
        self.assertEqual(final.args[3], {"sha": "next", "force": False})
        content = request.call_args_list[1].args[3]["tree"]
        self.assertEqual([item["path"] for item in content], ["artifact.json"])

    @patch.object(cloud, "github_request")
    def test_failed_release_does_not_change_channel_ref(self, request):
        request.side_effect = [{"object": {"sha": "previous"}}, RuntimeError("network")]
        with self.assertRaises(RuntimeError):
            cloud.advance_channel({"repository": "owner/repo", "end_timestamp": "now"}, "synthetic-token")
        self.assertTrue(all(call.args[2] != "PATCH" for call in request.call_args_list if len(call.args) > 2))

    @patch.object(cloud, "publishing_token", return_value="synthetic-token")
    @patch.object(cloud, "github_request", return_value={"object": {"sha": "existing"}})
    @patch.object(cloud, "fetch_manifest", side_effect=ValueError("temporary outage"))
    @patch.object(cloud, "read_channel", return_value={"repository": "owner/repo"})
    @patch.object(cloud, "bootstrap_release")
    def test_existing_channel_failure_never_falls_back_to_old_seed(self, bootstrap, *_):
        with self.assertRaisesRegex(ValueError, "conservar el estado"):
            cloud.restore_latest("channel", "seed", "processed")
        bootstrap.assert_not_called()

    def test_cloud_cycle_refuses_a_local_processed_directory(self):
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary)
            (target/"keep").write_text("local")
            with patch.object(cloud, "PROCESSED_DIR", target), self.assertRaisesRegex(ValueError, "checkout limpio"):
                cloud.run_update("channel", "seed", target/"output")
            self.assertEqual((target/"keep").read_text(), "local")
