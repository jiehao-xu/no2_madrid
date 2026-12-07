"""Búsqueda temporal, selección de fuentes y evaluación final congelada."""

import argparse
from pathlib import Path

from no2_madrid.modeling.tuning import run_search
from no2_madrid.processing.utils import PROCESSED_DIR, PROJECT_ROOT


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=PROCESSED_DIR / "features/features_24h.parquet")
    parser.add_argument("--manifest", type=Path, default=PROCESSED_DIR / "features/manifest_24h.json")
    parser.add_argument("--output", type=Path, default=PROJECT_ROOT / "reports/modeling/tuning")
    parser.add_argument("--model", type=Path, default=PROCESSED_DIR / "models/final_24h.joblib")
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--search-only", action="store_true")
    parser.add_argument("--no-mlflow", action="store_true")
    args = parser.parse_args()
    search = run_search(args.input, args.manifest, args.output, args.workers)
    if not args.search_only:
        from no2_madrid.modeling.finalize import finalize
        finalize(args.input, args.manifest, search, args.output, args.model,
                 log_to_mlflow=not args.no_mlflow)


if __name__ == "__main__":
    main()
