"""Conciliación de pronósticos emitidos y seguimiento local de sus errores."""

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from no2_madrid.modeling.ledger import connect, forecasts_frame, matched_frame
from no2_madrid.modeling.metrics import calculate_metrics
from no2_madrid.modeling.runtime import utc_now, timestamp_text, write_status
from no2_madrid.processing.utils import PROCESSED_DIR, PROJECT_ROOT


def reconcile_observations(ledger_path, observations, now=None):
    now = utc_now(now)
    source = observations.copy()
    source["timestamp"] = pd.to_datetime(source.timestamp, utc=True)
    if source.timestamp.isna().any() or source.timestamp.duplicated().any():
        raise ValueError("Las observaciones deben tener fechas únicas y no nulas")
    source = source.set_index("timestamp")
    forecasts = forecasts_frame(ledger_path)
    updated = 0
    connection = connect(ledger_path)
    try:
        with connection:
            for forecast in forecasts.to_dict(orient="records"):
                target = pd.Timestamp(forecast["target_timestamp"])
                cutoff = now.floor("h") - pd.Timedelta(hours=forecast["availability_delay_hours"])
                if target > cutoff or pd.Timestamp(forecast["issued_at"]) > now or target not in source.index:
                    continue
                row = source.loc[target]
                value, coverage = row.no2_mean, row.no2_coverage
                valid = pd.notna(value) and np.isfinite(value) and value >= 0 and pd.notna(coverage) and .8 <= coverage <= 1
                value, coverage = (float(value), float(coverage)) if valid else (None, None)
                error = forecast["prediction"] - value if valid else None
                baseline_error = forecast["persistence"] - value if valid else None
                # Revisiones de la fuente actualizan la observación, nunca el pronóstico.
                connection.execute("""
                    INSERT INTO observations VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(forecast_id) DO UPDATE SET
                        status=excluded.status, observed_no2=excluded.observed_no2,
                        observed_coverage=excluded.observed_coverage, matched_at=excluded.matched_at,
                        error=excluded.error, absolute_error=excluded.absolute_error,
                        squared_error=excluded.squared_error, persistence_error=excluded.persistence_error
                """, (forecast["forecast_id"], "matched" if valid else "pending", value, coverage,
                       timestamp_text(now), error, abs(error) if valid else None,
                       error ** 2 if valid else None, baseline_error))
                updated += 1
    finally:
        connection.close()
    return updated


def monitoring_report(ledger_path, output_dir=PROJECT_ROOT / "reports/monitoring", now=None,
                      minimum_recent_samples=24, deterioration_ratio=1.1):
    now = utc_now(now)
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    forecasts = forecasts_frame(ledger_path)
    forecasts = forecasts.loc[pd.to_datetime(forecasts.issued_at, utc=True) <= now].copy()
    matched = matched_frame(ledger_path)
    if not matched.empty:
        matched["target_timestamp"] = pd.to_datetime(matched.target_timestamp, utc=True)
        matched["issued_at"] = pd.to_datetime(matched.issued_at, utc=True)
        published = matched.target_timestamp + pd.to_timedelta(matched.availability_delay_hours, unit="h")
        matched = matched.loc[(matched.issued_at <= now) & (published <= now.floor("h"))
                              & (pd.to_datetime(matched.matched_at, utc=True) <= now)]
    rows, monthly, states = [], [], []
    for version, pending in forecasts.groupby("model_version"):
        data = matched.loc[matched.model_version == version].copy()
        state = {"model_version": version, "model_name": pending.model_name.iloc[0],
                 "issued": len(pending), "matched": len(data), "pending": len(pending) - len(data)}
        if not data.empty:
            for name, column in [("model", "prediction"), ("persistence", "persistence")]:
                rows.append({"model_version": version, "estimator": name,
                             **calculate_metrics(data.observed_no2, data[column])})
            for month, group in data.groupby(data.target_timestamp.dt.strftime("%Y-%m")):
                for name, column in [("model", "prediction"), ("persistence", "persistence")]:
                    monthly.append({"model_version": version, "month_utc": month, "estimator": name,
                                    **calculate_metrics(group.observed_no2, group[column])})
        recent = data.loc[data.target_timestamp >= now - pd.Timedelta(days=7)] if not data.empty else data
        state["recent_samples"] = len(recent)
        state["status"] = "insufficient_data"
        if len(recent) >= minimum_recent_samples:
            model_mae = float(recent.absolute_error.mean())
            baseline_mae = float(recent.persistence_error.abs().mean())
            state.update(recent_mae=model_mae, recent_persistence_mae=baseline_mae,
                         status="review" if model_mae > baseline_mae * deterioration_ratio else "ok")
        states.append(state)
    metrics = pd.DataFrame(rows, columns=["model_version", "estimator", "mae", "rmse", "r2", "bias", "samples"])
    metrics.to_csv(output_dir / "metrics.csv", index=False)
    pd.DataFrame(monthly, columns=["model_version", "month_utc", "estimator", "mae", "rmse", "r2", "bias", "samples"]).to_csv(
        output_dir / "monthly_metrics.csv", index=False)
    matched.to_parquet(output_dir / "matched_predictions.parquet", index=False)
    summary = {"checked_at": timestamp_text(now), "forecasts": len(forecasts), "matched": len(matched),
               "pending": len(forecasts) - len(matched), "models": states,
               "rule": {"window_days": 7, "minimum_samples": minimum_recent_samples,
                        "review_if_model_mae_exceeds_persistence_ratio": deterioration_ratio},
               "policy": "Solo seguimiento; no reajusta modelos ni usa el test histórico para seleccionar"}
    write_status(output_dir / "summary.json", summary)
    return summary


def run_monitoring(ledger_path, observations, output_dir=PROJECT_ROOT / "reports/monitoring", now=None):
    now = utc_now(now)
    reconcile_observations(ledger_path, observations, now)
    return monitoring_report(ledger_path, output_dir, now)


def main():
    parser = argparse.ArgumentParser(description="Comparar pronosticos emitidos con NO2 observado")
    parser.add_argument("--ledger", type=Path, default=PROCESSED_DIR / "predictions/forecasts.sqlite")
    parser.add_argument("--observations", type=Path, default=PROCESSED_DIR / "integrated/operational")
    parser.add_argument("--output", type=Path, default=PROJECT_ROOT / "reports/monitoring")
    args = parser.parse_args()
    from no2_madrid.processing.incremental import read_store
    targets = pd.to_datetime(forecasts_frame(args.ledger).target_timestamp, utc=True)
    result = run_monitoring(args.ledger, read_store(args.observations, ["timestamp", "no2_mean", "no2_coverage"], hours=targets), args.output)
    print(json.dumps(result, indent=2, ensure_ascii=True))


if __name__ == "__main__":
    main()
