"""Archivo transaccional de pronósticos inmutables y observaciones posteriores."""

import hashlib
import json
import sqlite3
from pathlib import Path

import pandas as pd


def connect(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, timeout=30)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA journal_mode = WAL")
    connection.executescript("""
        CREATE TABLE IF NOT EXISTS forecasts (
            forecast_id TEXT PRIMARY KEY,
            issued_at TEXT NOT NULL, origin_timestamp TEXT NOT NULL, target_timestamp TEXT NOT NULL,
            horizon_hours INTEGER NOT NULL, availability_delay_hours INTEGER NOT NULL,
            model_version TEXT NOT NULL, model_name TEXT NOT NULL,
            prediction REAL NOT NULL, persistence REAL NOT NULL, predictor_count INTEGER NOT NULL,
            latest_observation_timestamp TEXT NOT NULL, input_sha256 TEXT NOT NULL, quality_json TEXT NOT NULL,
            UNIQUE(model_version, origin_timestamp, horizon_hours)
        );
        CREATE TABLE IF NOT EXISTS observations (
            forecast_id TEXT PRIMARY KEY REFERENCES forecasts(forecast_id),
            status TEXT NOT NULL, observed_no2 REAL, observed_coverage REAL,
            matched_at TEXT NOT NULL, error REAL, absolute_error REAL, squared_error REAL,
            persistence_error REAL
        );
    """)
    return connection


def record_forecast(path, record):
    identity = f"{record['model_version']}|{record['origin_timestamp']}|{record['horizon_hours']}"
    forecast_id = hashlib.sha256(identity.encode()).hexdigest()
    row = dict(record, forecast_id=forecast_id)
    row["quality_json"] = json.dumps(row.pop("quality"), sort_keys=True, allow_nan=False)
    columns = list(row)
    connection = connect(path)
    try:
        with connection:
            cursor = connection.execute(
                f"INSERT OR IGNORE INTO forecasts ({','.join(columns)}) VALUES ({','.join('?' for _ in columns)})",
                [row[column] for column in columns])
            inserted = cursor.rowcount == 1
            saved = dict(connection.execute("SELECT * FROM forecasts WHERE forecast_id = ?", (forecast_id,)).fetchone())
    finally:
        connection.close()
    saved["quality"] = json.loads(saved.pop("quality_json"))
    return saved, inserted


def forecasts_frame(path):
    connection = connect(path)
    try:
        return pd.read_sql_query("SELECT * FROM forecasts ORDER BY origin_timestamp, model_version", connection)
    finally:
        connection.close()


def matched_frame(path):
    connection = connect(path)
    try:
        return pd.read_sql_query("""
            SELECT f.*, o.observed_no2, o.observed_coverage, o.matched_at,
                   o.error, o.absolute_error, o.squared_error, o.persistence_error
            FROM forecasts f JOIN observations o USING (forecast_id)
            WHERE o.status = 'matched' ORDER BY f.target_timestamp
        """, connection)
    finally:
        connection.close()
