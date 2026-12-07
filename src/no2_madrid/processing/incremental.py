"""Estado incremental en JSON y particiones Parquet; sin base de datos de medidas.

El watermark informa del avance, pero no descarta correcciones anteriores.
Los índices por contenido permiten comparar horas, incluso al cambiar un ZIP.
"""

import argparse
from contextlib import contextmanager
from concurrent.futures import ProcessPoolExecutor, as_completed
import hashlib
import json
import logging
from pathlib import Path
import threading
from uuid import uuid4
from zipfile import ZipFile

import numpy as np
import pandas as pd

from no2_madrid.processing import air_quality, weather, traffic, calendar
from no2_madrid.processing.schemas import AIR_QUALITY_COLUMNS, WEATHER_COLUMNS, TRAFFIC_HOURLY_COLUMNS, INTEGRATED_COLUMNS
from no2_madrid.processing.utils import PROCESSED_DIR, read_csv_files, normalize_columns


LOGGER = logging.getLogger(__name__)
SCHEMAS = {"air_quality": AIR_QUALITY_COLUMNS, "weather": WEATHER_COLUMNS, "traffic": TRAFFIC_HOURLY_COLUMNS}
THREAD_LOCK = threading.RLock()


def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + f".{uuid4().hex}.part")
    temporary.write_text(json.dumps(value, indent=2, sort_keys=True), encoding="utf-8")
    temporary.replace(path)


def atomic_parquet(path, frame):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + f".{uuid4().hex}.part")
    frame.to_parquet(temporary, index=False)
    temporary.replace(path)


@contextmanager
def locked(processed_dir):
    """Serializa jobs/hilos y procesos; el sistema libera el bloqueo al morir."""
    path = Path(processed_dir) / "incremental/writer.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    with THREAD_LOCK, path.open("a+b") as stream:
        stream.seek(0, 2)
        if stream.tell() == 0:
            stream.write(b"0")
            stream.flush()
        stream.seek(0)
        import os
        if os.name == "nt":
            import msvcrt
            # LK_LOCK tiene un límite de espera de 10 s; reintentar sin soltar el hilo.
            while True:
                try:
                    msvcrt.locking(stream.fileno(), msvcrt.LK_LOCK, 1)
                    break
                except OSError as error:
                    if error.errno not in (13, 36):
                        raise
        else:
            import fcntl
            fcntl.flock(stream, fcntl.LOCK_EX)
        try:
            yield
        finally:
            stream.seek(0)
            if os.name == "nt":
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(stream, fcntl.LOCK_UN)


def read_store(root, columns=None, *, start=None, end=None, hours=None):
    root = Path(root)
    files = sorted(root.glob("*.parquet")) if root.is_dir() else ([root] if root.exists() else [])
    selected = None if hours is None else set(pd.DatetimeIndex(hours).strftime("%Y-%m"))
    frames = []
    for path in files:
        if selected is not None and path.stem not in selected:
            continue
        if root.is_dir() and ((start is not None and path.stem < pd.Timestamp(start).strftime("%Y-%m")) or
                              (end is not None and path.stem > pd.Timestamp(end).strftime("%Y-%m"))):
            continue
        frame = pd.read_parquet(path, columns=columns)
        if start is not None:
            frame = frame.loc[frame.timestamp >= start]
        if end is not None:
            frame = frame.loc[frame.timestamp <= end]
        if hours is not None:
            frame = frame.loc[frame.timestamp.isin(hours)]
        frames.append(frame)
    if frames:
        return pd.concat(frames, ignore_index=True)
    result = pd.DataFrame(columns=columns or ["timestamp"])
    result["timestamp"] = pd.to_datetime(result.timestamp, utc=True)
    return result


def replace_hours(root, frame, hours):
    """Reemplaza horas completas: también elimina estaciones/sensores retirados."""
    root = Path(root)
    hours = pd.DatetimeIndex(hours)
    for month in sorted(set(hours.strftime("%Y-%m"))):
        affected = hours[hours.strftime("%Y-%m") == month]
        path = root / f"{month}.parquet"
        old = pd.read_parquet(path) if path.exists() else frame.iloc[:0].copy()
        old = old.loc[~old.timestamp.isin(affected)]
        new = frame.loc[frame.timestamp.isin(affected)]
        result = pd.concat([old, new], ignore_index=True) if not old.empty else new.copy()
        atomic_parquet(path, result.sort_values("timestamp").reset_index(drop=True))


def digest_file(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def fingerprints(frame, periods):
    """Dos hashes independientes, suma y recuento: independientes del orden/chunk."""
    if frame.empty:
        return pd.DataFrame(columns=["timestamp", "n", "h1", "h2"])
    hashes = pd.DataFrame({"timestamp": periods.to_numpy(), "n": np.ones(len(frame), dtype="uint64")})
    for key, name in [("0123456789abcdef", "h1"), ("fedcba9876543210", "h2")]:
        hashes[name] = pd.util.hash_pandas_object(frame, index=False, hash_key=key).to_numpy()
    return hashes.dropna(subset=["timestamp"]).groupby("timestamp", as_index=False)[["n", "h1", "h2"]].sum()


def station_index(path, source):
    """Lee columnas horarias sin limpiar ni agregar las mediciones."""
    frames = []
    magnitudes = [8] if source == "air_quality" else list(weather.MAGNITUDES)
    raw_frames = [normalize_columns(frame) for frame in read_csv_files(path)]
    for raw in [pd.concat(raw_frames, ignore_index=True).drop_duplicates(
            ["ESTACION", "MAGNITUD", "ANO", "MES", "DIA"], keep="last")]:
        raw = raw.loc[pd.to_numeric(raw.MAGNITUD, errors="coerce").isin(magnitudes)]
        day = pd.to_datetime(dict(year=raw.ANO, month=raw.MES, day=raw.DIA))
        for hour in range(1, 25):
            if f"H{hour:02d}" not in raw:
                continue
            period = (day + pd.Timedelta(hours=hour)).dt.tz_localize(
                "Europe/Madrid", ambiguous="NaT", nonexistent="NaT").dt.tz_convert("UTC")
            values = raw[["ESTACION", "MAGNITUD", f"H{hour:02d}", f"V{hour:02d}"]].copy()
            values.columns = ["station_id", "magnitude", "value", "validity"]
            for name in ["station_id", "magnitude", "value"]:
                values[name] = pd.to_numeric(values[name], errors="coerce").astype(float)
            values["validity"] = values.validity.astype("string").str.strip().str.upper()
            frames.append(fingerprints(values, period))
    if not frames:
        raise ValueError(f"No hay mediciones horarias: {path}")
    return pd.concat(frames).groupby("timestamp", as_index=False)[["n", "h1", "h2"]].sum()


def traffic_index(path):
    partial = []
    with ZipFile(path) as archive:
        for name in archive.namelist():
            if not name.lower().endswith(".csv"):
                continue
            with archive.open(name) as stream:
                for chunk in pd.read_csv(stream, sep=";", encoding="utf-8-sig", chunksize=500_000,
                                         usecols=["id", "fecha", "intensidad", "ocupacion", "carga", "error"]):
                    timestamp = traffic.parse_timestamps(chunk.fecha)
                    values = chunk.drop(columns="fecha").copy()
                    for column in ["id", "intensidad", "ocupacion", "carga"]:
                        values[column] = pd.to_numeric(values[column], errors="coerce").astype(float)
                    values["error"] = values.error.astype("string").str.strip().str.upper()
                    values["timestamp"] = timestamp
                    partial.append(fingerprints(values, timestamp.dt.floor("h") + pd.Timedelta(hours=1)))
    if not partial:
        raise ValueError(f"No hay mediciones de tráfico: {path}")
    return pd.concat(partial).groupby("timestamp", as_index=False)[["n", "h1", "h2"]].sum()


def hash_text(index):
    return {pd.Timestamp(row.timestamp).isoformat(): f"{row.n}:{row.h1}:{row.h2}" for row in index.itertuples()}


def index_location(root, path, digest):
    key = str(Path(path).resolve())
    return Path(root) / "indexes" / f"{hashlib.sha256(key.encode()).hexdigest()}-{digest}.parquet"


def prepare_traffic_index(path, root):
    """Worker sin acceso al estado mutable: publica sólo un índice inmutable."""
    path = Path(path)
    before = path.stat()
    digest = digest_file(path)
    output = index_location(root, path, digest)
    if not output.exists():
        index = traffic_index(path)
        after = path.stat()
        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise RuntimeError(f"El archivo cambió mientras se indexaba: {path}")
        atomic_parquet(output, index)
    return path.name


class IncrementalProcessor:
    def __init__(self, processed_dir=PROCESSED_DIR, raw_dir=None):
        self.processed = Path(processed_dir)
        self.raw = Path(raw_dir) if raw_dir is not None else self.processed.parent / "raw"
        self.root = self.processed / "incremental"
        self.state_path = self.root / "state.json"
        self.state = json.loads(self.state_path.read_text(encoding="utf-8")) if self.state_path.exists() else {
            "version": 1, "files": {}, "watermarks": {}, "pending_hours": [], "pending_dates": [], "initialized": False}

    def save(self):
        atomic_json(self.state_path, self.state)

    def queue(self, hours):
        self.state["pending_hours"] = sorted(set(self.state["pending_hours"]) | {pd.Timestamp(h).isoformat() for h in hours})
        self.save()  # WAL: persiste antes de modificar las particiones, se repara al reintentar.

    def bootstrap(self):
        if self.state["initialized"]:
            return
        historical = self.processed / "integrated/historical.parquet"
        legacy = self.processed / "integrated/operational_history.parquet"
        for source, columns in SCHEMAS.items():
            for kind, rank in [("historical", 2), ("realtime", 1)]:
                if kind == "realtime" and legacy.exists():
                    self.apply(source, pd.read_parquet(legacy, columns=columns), 1, 0, None)
                candidate = self.processed / source / f"{kind}_hourly.parquet"
                if source == "traffic" and kind == "historical":
                    paths = sorted((self.processed / "traffic/historical").rglob("*.parquet"))
                else:
                    paths = [candidate] if candidate.exists() else []
                if not paths and kind == "historical" and historical.exists():
                    paths = [historical]
                for path in paths:
                    frame = pd.read_parquet(path, columns=columns)
                    self.apply(source, frame, rank, 0, None)
        # La integración se reconstruye desde las fuentes, también para corregir
        # provisionales antiguos que el merge anterior pudiera haber superpuesto.
        self.state["initialized"] = True
        self.save()

    def apply(self, source, hourly, rank, revision, hashes, records=None):
        if hourly.empty:
            return 0
        hours = pd.DatetimeIndex(hourly.timestamp)
        meta_root = self.root / source / "versions"
        old = read_store(meta_root, ["timestamp", "rank", "revision", "fingerprint"], hours=hours).set_index("timestamp")
        accepted, revision_only = [], []
        for hour in hours:
            if hour not in old.index:
                accepted.append(hour)
                continue
            previous = old.loc[hour]
            fingerprint = None if hashes is None else hashes.get(hour.isoformat(), "deleted")
            if rank > previous["rank"] or (rank == previous["rank"] and revision >= previous["revision"]):
                if rank == previous["rank"] and fingerprint == previous.fingerprint and revision != 0:
                    if revision > previous["revision"]:
                        revision_only.append(hour)
                else:
                    accepted.append(hour)
        if revision_only:
            metadata = pd.DataFrame({"timestamp": revision_only, "rank": rank, "revision": revision,
                                     "fingerprint": [hashes.get(h.isoformat(), "deleted") for h in revision_only]})
            replace_hours(meta_root, metadata, revision_only)
        if not accepted:
            return 0
        self.queue(accepted)
        selected = hourly.loc[hourly.timestamp.isin(accepted)].drop_duplicates("timestamp", keep="last")
        replace_hours(self.root / source / "hourly", selected[SCHEMAS[source]], accepted)
        if records is not None:
            replace_hours(self.root / source / "records", records, accepted)
        metadata = pd.DataFrame({"timestamp": accepted, "rank": rank, "revision": revision,
                                 "fingerprint": [None if hashes is None else hashes.get(h.isoformat(), "deleted") for h in accepted]})
        # Versiones se escriben después de datos y registros: un fallo reintenta.
        replace_hours(meta_root, metadata, accepted)
        current = self.state["watermarks"].get(source, {})
        maximum = max([current.get("max_event_timestamp", ""), max(accepted).isoformat()])
        current.update(max_event_timestamp=maximum, last_processed_at=pd.Timestamp.now(tz="UTC").isoformat())
        if rank == 2:
            current["validated_through"] = max(current.get("validated_through", ""), max(accepted).isoformat())
        self.state["watermarks"][source] = current
        self.save()
        return len(accepted)

    def station_records(self, path, source, hours):
        module = air_quality if source == "air_quality" else weather
        frames = [module.transform_air_quality(raw, hours=hours) if source == "air_quality" else
                  module.transform_weather(raw, hours=hours) for raw in read_csv_files(path)]
        result = pd.concat(frames, ignore_index=True)
        keys = ["timestamp", "station_id"] + ([] if source == "air_quality" else ["variable"])
        return result.drop_duplicates(keys, keep="last")

    def process_file(self, path, source, historical=False):
        path = Path(path)
        key = str(path.resolve())
        stat = path.stat()
        signature = {"size": stat.st_size, "mtime_ns": stat.st_mtime_ns}
        prior = self.state["files"].get(key, {})
        if all(prior.get(k) == v for k, v in signature.items()):
            return 0
        digest = digest_file(path)
        if digest == prior.get("sha256"):
            self.state["files"][key].update(signature)
            self.save()
            return 0
        LOGGER.info("Índice incremental: %s", path.name)
        if source == "calendar":
            return self.process_calendar_file(path, key, signature, digest)
        if source == "traffic" and not historical:
            return self.process_xml(path, key, signature, digest)
        index_path = index_location(self.root, path, digest)
        index = pd.read_parquet(index_path) if index_path.exists() else (traffic_index(path) if source == "traffic" else station_index(path, source))
        hashes = hash_text(index)
        old_hashes = hash_text(pd.read_parquet(prior["index"])) if prior.get("index") else {}
        dirty = sorted(pd.Timestamp(hour) for hour in set(hashes) | set(old_hashes) if hashes.get(hour) != old_hashes.get(hour))
        rank = 2 if historical else 1
        if dirty:
            versions = read_store(self.root / source / "versions", ["timestamp", "rank", "revision", "fingerprint"], hours=dirty).set_index("timestamp")
            candidates, identical = [], []
            for hour in dirty:
                if hour not in versions.index:
                    candidates.append(hour)
                    continue
                previous = versions.loc[hour]
                if rank > previous["rank"] or (rank == previous["rank"] and stat.st_mtime_ns >= previous.revision):
                    if rank == previous["rank"] and hashes.get(hour.isoformat(), "deleted") == previous.fingerprint:
                        identical.append(hour)
                    else:
                        candidates.append(hour)
            if identical:
                current = read_store(self.root / source / "hourly", SCHEMAS[source], hours=identical)
                self.apply(source, current, rank, stat.st_mtime_ns, hashes)
            dirty = candidates
        if dirty:
            records = None
            # Reutilizar la transformación histórica ya verificada sólo en el arranque.
            cached = self.processed / source / "historical_hourly.parquet"
            if source == "traffic":
                cached = self.processed / "traffic/historical" / path.parent.name / f"{path.stem}.parquet"
            reusable = historical and not prior and cached.exists() and cached.stat().st_mtime_ns >= stat.st_mtime_ns
            if source == "traffic":
                version = cached.with_suffix(".version")
                reusable = reusable and version.exists() and version.read_text(encoding="utf-8") == traffic.PROCESSING_VERSION
            if reusable:
                hourly = pd.read_parquet(cached)
                hourly = hourly.loc[hourly.timestamp.isin(dirty)]
            elif source == "traffic":
                records = traffic.process_zip(path, hours=dirty)
                hourly = traffic.aggregate_city_hourly(records)
            else:
                records = self.station_records(path, source, dirty)
                if source == "air_quality":
                    station_ids = pd.read_parquet(self.processed / "air_quality/stations.parquet").station_id.tolist()
                    hourly = air_quality.aggregate_hourly(records, station_ids)
                else:
                    hourly = weather.aggregate_hourly(records)
            hourly = hourly.set_index("timestamp").reindex(pd.DatetimeIndex(dirty, name="timestamp")).reset_index()
            for column in ["no2_valid_stations", "no2_coverage", "traffic_valid_sensors"]:
                if column in hourly:
                    hourly[column] = hourly[column].fillna(0)
            changed = self.apply(source, hourly, rank, stat.st_mtime_ns, hashes, records)
        else:
            changed = 0
        if not index_path.exists():
            atomic_parquet(index_path, index)
        self.state["files"][key] = {**signature, "sha256": digest, "index": str(index_path), "source": source,
                                    "kind": "validated" if historical else "provisional"}
        self.save()
        return changed

    def process_xml(self, path, key, signature, digest):
        raw = traffic.read_xml(path)
        event = traffic.parse_timestamps(raw.fecha_hora).iloc[0]
        if pd.isna(event):
            raise ValueError(f"Fecha XML ambigua o inexistente: {path}")
        hour = event.floor("h") + pd.Timedelta(hours=1)
        period_meta = read_store(self.root / "traffic/versions", ["timestamp", "rank", "revision", "fingerprint"], hours=[hour])
        event_root = self.root / "traffic/events"
        event_meta = read_store(event_root, ["timestamp", "revision", "sha256"], hours=[event])
        changed = 0
        fresh_event = event_meta.empty or signature["mtime_ns"] >= event_meta.revision.max()
        if fresh_event and (period_meta.empty or period_meta["rank"].max() < 2):
            interval_root = self.root / "traffic/intervals"
            intervals = read_store(interval_root, hours=[event])
            # Cada XML es un snapshot completo de un instante, incluso con sensores inválidos.
            fresh = traffic.normalize_traffic(raw)
            intervals = intervals.loc[intervals.timestamp != event]
            intervals = pd.concat([intervals, fresh], ignore_index=True) if not intervals.empty else fresh
            replace_hours(interval_root, intervals, [event])
            # La partición de intervalos se etiqueta por su instante, no por el fin de hora.
            records = read_store(interval_root, start=hour-pd.Timedelta(hours=1), end=hour-pd.Timedelta(nanoseconds=1))
            sensor_hourly = traffic.aggregate_sensor_hourly(records)
            hourly = traffic.aggregate_city_hourly(sensor_hourly).set_index("timestamp").reindex(pd.DatetimeIndex([hour], name="timestamp")).reset_index()
            hourly["traffic_valid_sensors"] = hourly.traffic_valid_sensors.fillna(0)
            # Hash de todos los intervalos de esa hora; acepta llegadas fuera de orden.
            combined = hash_text(fingerprints(records, records.timestamp.dt.floor("h") + pd.Timedelta(hours=1)))
            revision = max(signature["mtime_ns"], int(period_meta.revision.max()) if not period_meta.empty else 0)
            changed = self.apply("traffic", hourly, 1, revision, combined, sensor_hourly)
            replace_hours(event_root, pd.DataFrame({"timestamp": [event], "revision": [signature["mtime_ns"]],
                                                     "sha256": [digest]}), [event])
        self.state["files"][key] = {**signature, "sha256": digest, "source": "traffic", "kind": "provisional"}
        self.save()
        return changed

    def process_calendar_file(self, path, key, signature, digest):
        output = self.processed / "calendar/calendar.parquet"
        new = calendar.transform_calendar(next(read_csv_files(path)))
        old = pd.read_parquet(output) if output.exists() else new.iloc[:0]
        def by_date(frame):
            return {row.date.isoformat(): hashlib.sha256(repr(tuple(row)).encode()).hexdigest() for row in frame.itertuples(index=False)}
        before, after = by_date(old), by_date(new)
        dates = sorted(day for day in set(before) | set(after) if before.get(day) != after.get(day))
        self.state["pending_dates"] = sorted(set(self.state["pending_dates"]) | set(dates))
        self.save()
        atomic_parquet(output, new)
        self.state["files"][key] = {**signature, "sha256": digest, "source": "calendar", "kind": "daily"}
        self.state["watermarks"]["calendar"] = {"max_date": new.date.max().isoformat(), "last_processed_at": pd.Timestamp.now(tz="UTC").isoformat()}
        self.save()
        return len(dates)

    def process(self, sources=None, historical=True, realtime=True):
        self.bootstrap()
        result = {}
        for source in sources or [*SCHEMAS, "calendar"]:
            count = 0
            if source == "calendar":
                files = [self.raw / "calendar/calendar.csv"]
                for path in files:
                    if path.exists():
                        count += self.process_file(path, source)
            else:
                if historical:
                    files = sorted(path for path in (self.raw / "historical" / source).rglob("*") if path.suffix.lower() in (".zip", ".csv"))
                    pending = [path for path in files if self.state["files"].get(str(path.resolve()), {}).get("mtime_ns") != path.stat().st_mtime_ns
                               or self.state["files"].get(str(path.resolve()), {}).get("size") != path.stat().st_size]
                    if source == "traffic" and len(pending) > 1:
                        with ProcessPoolExecutor(max_workers=min(4, len(pending))) as executor:
                            futures = [executor.submit(prepare_traffic_index, path, self.root) for path in pending]
                            for future in as_completed(futures):
                                LOGGER.info("Índice de tráfico preparado: %s", future.result())
                    for path in files:
                        count += self.process_file(path, source, True)
                if realtime:
                    suffix = "*.xml" if source == "traffic" else "*.csv"
                    files = sorted((self.raw / "realtime" / source).glob(suffix), key=lambda path: path.stat().st_mtime_ns)
                    for path in files:
                        count += self.process_file(path, source)
            result[source] = count
        return result

    def integrate(self, now=None):
        """Join de horas sucias y horas recién transcurridas; confirma al terminar."""
        origin = pd.Timestamp.now(tz="UTC").floor("h") if now is None else pd.Timestamp(now).tz_convert("UTC").floor("h")
        root = self.processed / "integrated/operational"
        dirty = {pd.Timestamp(hour) for hour in self.state["pending_hours"] if pd.Timestamp(hour) <= origin}
        latest = self.state.get("integrated_through")
        if latest:
            dirty.update(pd.date_range(pd.Timestamp(latest) + pd.Timedelta(hours=1), origin, freq="h"))
        for day in self.state["pending_dates"]:
            start = pd.Timestamp(day).tz_localize("Europe/Madrid").tz_convert("UTC")
            end = (pd.Timestamp(day) + pd.Timedelta(days=1)).tz_localize("Europe/Madrid").tz_convert("UTC")
            lower = pd.Timestamp(self.state.get("integrated_start", origin.isoformat()))
            dirty.update(hour for hour in pd.date_range(start, end, freq="h", inclusive="left") if lower <= hour <= origin)
        if not dirty:
            return root, 0
        # Sólo se genera el rango completo una vez, durante la inicialización.
        if not latest:
            dirty.update(pd.date_range(min(dirty), origin, freq="h"))
        hours = pd.DatetimeIndex(sorted(dirty))
        self.queue(hours)
        result = pd.DataFrame({"timestamp": hours})
        for source, columns in SCHEMAS.items():
            frame = read_store(self.root / source / "hourly", columns, hours=hours)
            result = result.merge(frame, on="timestamp", how="left", validate="one_to_one")
        result["date"] = result.timestamp.dt.tz_convert("Europe/Madrid").dt.tz_localize(None).dt.normalize()
        calendar_path = self.processed / "calendar/calendar.parquet"
        daily = pd.read_parquet(calendar_path)
        result = result.merge(daily, on="date", how="left", validate="many_to_one")[INTEGRATED_COLUMNS]
        replace_hours(root, result, hours)
        self.state["pending_hours"] = sorted(set(self.state["pending_hours"]) - {hour.isoformat() for hour in hours})
        self.state["pending_dates"] = []
        self.state["integrated_through"] = max(origin.isoformat(), latest or "")
        self.state["integrated_start"] = min(hours.min().isoformat(), self.state.get("integrated_start", hours.min().isoformat()))
        self.save()
        return root, len(hours)


def update(processed_dir=PROCESSED_DIR, raw_dir=None, *, sources=None, historical=True, realtime=True, now=None):
    with locked(processed_dir):
        processor = IncrementalProcessor(processed_dir, raw_dir)
        changed = processor.process(sources, historical, realtime)
        path, integrated = processor.integrate(now)
        return {"changed_periods": changed, "integrated_hours": integrated, "path": str(path)}


def main():
    parser = argparse.ArgumentParser(description="Actualizar sólo periodos nuevos/corregidos, con estado JSON y Parquet")
    parser.add_argument("--processed-dir", type=Path, default=PROCESSED_DIR)
    parser.add_argument("--raw-dir", type=Path)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    print(json.dumps(update(args.processed_dir, args.raw_dir), indent=2))


if __name__ == "__main__":
    main()
