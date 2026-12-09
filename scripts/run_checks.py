"""Ejecutar los mismos tests localmente y en CI, conservando evidencia JSON."""

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import platform
import subprocess
import sys
from time import perf_counter
import pytest


class TestResults:
    def __init__(self):
        self.executed, self.failures, self.errors, self.skipped = set(), set(), set(), set()

    def pytest_runtest_logreport(self, report):
        self.executed.add(report.nodeid)
        if report.failed:
            (self.failures if report.when == "call" else self.errors).add(report.nodeid)
        if report.skipped:
            self.skipped.add(report.nodeid)

    def pytest_collectreport(self, report):
        if report.failed:
            self.errors.add(report.nodeid)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("reports/ci/tests.json"))
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    started = datetime.now(timezone.utc).isoformat()
    clock = perf_counter()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    result = TestResults()
    exit_code = int(pytest.main([str(root / "tests"), "-q",
                                "--junitxml", str(args.output.with_suffix(".xml"))], plugins=[result]))
    try:
        commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True)
        dirty = subprocess.run(["git", "status", "--porcelain"], cwd=root, capture_output=True, text=True)
    except OSError:
        commit = dirty = None
    report = {"started_at": started, "finished_at": datetime.now(timezone.utc).isoformat(),
              "duration_seconds": round(perf_counter()-clock, 3), "python": platform.python_version(),
              "platform": platform.system(), "commit": commit.stdout.strip() if commit is not None and commit.returncode == 0 else None,
              "working_tree_dirty": bool(dirty.stdout.strip()) if dirty is not None and dirty.returncode == 0 else None,
              "runner": "pytest", "pytest_exit_code": exit_code,
              "tests_run": len(result.executed), "failures": len(result.failures), "errors": len(result.errors),
              "skipped": len(result.skipped), "passed": exit_code == 0,
              "failed_tests": sorted(result.failures | result.errors),
              "scope": "Datos sintéticos de tests; sin claves, llamadas de Gemini ni reevaluación del test real de 2026"}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=True))
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
