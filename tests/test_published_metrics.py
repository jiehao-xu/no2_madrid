"""Impedir que una release publique métricas de otro modelo."""

import json
from pathlib import Path
import tempfile
import unittest

from no2_madrid.modeling.published_metrics import export_metrics


class PublishedMetricsTests(unittest.TestCase):
    def test_wrong_model_does_not_replace_published_metrics(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "evaluation.json"
            target = Path(directory) / "metrics.json"
            source.write_text(json.dumps({"identity": {"model_sha256": "a" * 64}}))
            target.write_text("previous")
            with self.assertRaisesRegex(ValueError, "no corresponde"):
                export_metrics(source, "b" * 64, target)
            self.assertEqual(target.read_text(), "previous")

    def test_delivered_metrics_match_deployed_model_and_include_weakness(self):
        root = Path(__file__).resolve().parents[1]
        summary = json.loads((root / "artifacts/models/metrics.json").read_text(encoding="utf-8"))
        deployment = json.loads((root / "deployment/artifact.json").read_text(encoding="utf-8"))
        metadata = json.loads((root / "artifacts/models/metadata.json").read_text(encoding="utf-8"))
        self.assertEqual(summary["identity"]["model_sha256"], deployment["model_sha256"])
        self.assertEqual(summary["identity"]["model_sha256"], metadata["model_sha256"])
        high = {row["model"]: row for row in summary["high_no2_metrics"]}
        self.assertGreater(high["selected_model"]["mae"], high["persistence"]["mae"])
        self.assertLess(high["selected_model"]["bias"], 0)
