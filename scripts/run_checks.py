"""Ejecutar los mismos tests localmente y en CI, conservando evidencia JSON."""

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import platform
import subprocess
import sys
from time import perf_counter
import unittest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("reports/ci/tests.json"))
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    started = datetime.now(timezone.utc).isoformat()
    clock = perf_counter()
    suite = unittest.defaultTestLoader.discover(str(root / "tests"))
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    try:
        commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True)
        dirty = subprocess.run(["git", "status", "--porcelain"], cwd=root, capture_output=True, text=True)
    except OSError:
        commit = dirty = None
    report = {"started_at": started, "finished_at": datetime.now(timezone.utc).isoformat(),
              "duration_seconds": round(perf_counter()-clock, 3), "python": platform.python_version(),
              "platform": platform.system(), "commit": commit.stdout.strip() if commit is not None and commit.returncode == 0 else None,
              "working_tree_dirty": bool(dirty.stdout.strip()) if dirty is not None and dirty.returncode == 0 else None,
              "tests_run": result.testsRun, "failures": len(result.failures), "errors": len(result.errors),
              "skipped": len(result.skipped), "passed": result.wasSuccessful(),
              "failed_tests": [str(test) for test, _ in result.failures + result.errors],
              "scope": "Datos sintéticos de tests; sin claves, llamadas de Gemini ni reevaluación del test real de 2026"}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=True))
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())
