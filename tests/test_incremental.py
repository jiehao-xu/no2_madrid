"""Correcciones tardías, precedencia, reinicios y trabajo acotado, sin red."""

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, MagicMock
from zipfile import ZipFile

import pandas as pd
from pandas.testing import assert_frame_equal

from no2_madrid.processing.incremental import IncrementalProcessor, read_store
from no2_madrid.processing import air_quality, traffic
from no2_madrid.ingestion import downloader
from test_transformations import hourly_row, traffic_row


class IncrementalTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        self.processed = self.base / "processed"
        self.raw = self.base / "raw"
        self.processor = IncrementalProcessor(self.processed, self.raw)
        station_path = self.processed / "air_quality/stations.parquet"
        station_path.parent.mkdir(parents=True)
        pd.DataFrame({"station_id": [1, 2]}).to_parquet(station_path)
        calendar_path = self.raw / "calendar/calendar.csv"
        calendar_path.parent.mkdir(parents=True)
        pd.DataFrame({"dia": ["01/01/2024", "02/01/2024"],
                      "laborable / festivo / domingo festivo": ["festivo", "laborable"]}).to_csv(calendar_path, sep=";", index=False)
        self.processor.process_file(calendar_path, "calendar")
        self.now = pd.Timestamp("2024-01-01T23:10Z")

    def station_file(self, name="snapshot.csv", **changes):
        path = self.raw / name
        path.parent.mkdir(parents=True, exist_ok=True)
        pd.DataFrame([hourly_row(**changes), hourly_row(ESTACION=2, **changes)]).to_csv(path, sep=";", index=False)
        return path

    def xml(self, name, minute, value, error="N"):
        path = self.raw / name
        path.write_text(f"<root><fecha_hora>01/01/2024 10:{minute}:00</fecha_hora>"
                        f"<pm><idelem>1</idelem><intensidad>{value}</intensidad>"
                        f"<ocupacion>20</ocupacion><carga>30</carga><error>{error}</error></pm></root>", encoding="utf-8")
        return path

    def test_unchanged_files_do_no_transform_or_partition_write(self):
        path = self.station_file()
        self.assertEqual(self.processor.process_file(path, "air_quality"), 24)
        self.processor.integrate(self.now)
        files = list((self.processed / "integrated/operational").glob("*.parquet"))
        times = {p: p.stat().st_mtime_ns for p in files}
        with patch.object(air_quality, "transform_air_quality", side_effect=AssertionError("No transformar sin cambios")):
            self.assertEqual(self.processor.process_file(path, "air_quality"), 0)
            self.assertEqual(self.processor.integrate(self.now)[1], 0)
        self.assertEqual(times, {p: p.stat().st_mtime_ns for p in files})

    def test_old_correction_transforms_and_integrates_only_one_hour(self):
        path = self.station_file()
        self.processor.process_file(path, "air_quality")
        self.processor.integrate(self.now)
        before = read_store(self.processed / "integrated/operational")
        self.station_file(H02=99)
        with patch.object(air_quality, "aggregate_hourly", wraps=air_quality.aggregate_hourly) as aggregate:
            self.assertEqual(self.processor.process_file(path, "air_quality"), 1)
            self.assertEqual(aggregate.call_args.args[0].timestamp.nunique(), 1)
        self.assertEqual(self.processor.integrate(self.now)[1], 1)
        after = read_store(self.processed / "integrated/operational")
        corrected = pd.Timestamp("2024-01-01T01:00Z")
        self.assertEqual(after.loc[after.timestamp == corrected, "no2_mean"].iloc[0], 99)
        assert_frame_equal(before.loc[before.timestamp != corrected].reset_index(drop=True),
                           after.loc[after.timestamp != corrected].reset_index(drop=True))
        self.assertTrue(after.timestamp.is_unique)

    def test_validated_overrides_provisional_and_cannot_be_replaced_by_it(self):
        provisional = self.station_file("provisional.csv", H01=80)
        validated = self.station_file("validated.csv", H01=12)
        self.processor.process_file(provisional, "air_quality")
        self.processor.process_file(validated, "air_quality", historical=True)
        later = self.station_file("later.csv", H01=150)
        self.assertEqual(self.processor.process_file(later, "air_quality"), 0)
        frame = read_store(self.processor.root / "air_quality/hourly")
        self.assertEqual(frame.no2_mean.iloc[0], 12)
        self.assertIn("validated_through", self.processor.state["watermarks"]["air_quality"])

    def test_removed_station_invalidates_coverage_and_removes_canonical_record(self):
        path = self.station_file()
        self.processor.process_file(path, "air_quality")
        pd.DataFrame([hourly_row()]).to_csv(path, sep=";", index=False)
        self.processor.process_file(path, "air_quality")
        hourly = read_store(self.processor.root / "air_quality/hourly")
        self.assertTrue(hourly.no2_mean.isna().all())
        self.assertTrue((hourly.no2_valid_stations == 1).all())
        records = read_store(self.processor.root / "air_quality/records")
        self.assertEqual(set(records.station_id), {1})

    def test_deleted_hour_clears_old_measurements(self):
        path = self.station_file()
        self.processor.process_file(path, "air_quality")
        raw = pd.read_csv(path, sep=";").drop(columns=["H02", "V02"])
        raw.to_csv(path, sep=";", index=False)
        self.assertEqual(self.processor.process_file(path, "air_quality"), 1)
        frame = read_store(self.processor.root / "air_quality/hourly")
        row = frame.loc[frame.timestamp == pd.Timestamp("2024-01-01T01Z")].iloc[0]
        self.assertTrue(pd.isna(row.no2_mean))
        self.assertEqual(row.no2_valid_stations, 0)

    def test_repeated_snapshot_new_name_does_not_duplicate_or_reaggregate(self):
        self.processor.process_file(self.station_file("one.csv"), "air_quality")
        with patch.object(air_quality, "aggregate_hourly", wraps=air_quality.aggregate_hourly) as aggregate:
            self.assertEqual(self.processor.process_file(self.station_file("two.csv"), "air_quality"), 0)
        self.assertEqual(len(read_store(self.processor.root / "air_quality/hourly")), 24)
        # La lectura de un snapshot nuevo es necesaria para compararlo; no se
        # deben agregar horas cuyo hash ya coincide con el estado canónico.
        self.assertEqual(aggregate.call_count, 0)

    def test_restart_replays_pending_integration_after_write_failure(self):
        path = self.station_file()
        self.processor.process_file(path, "air_quality")
        with patch("no2_madrid.processing.incremental.replace_hours", side_effect=OSError("Disco temporalmente no disponible")):
            with self.assertRaises(OSError):
                self.processor.integrate(self.now)
        restarted = IncrementalProcessor(self.processed, self.raw)
        self.assertTrue(restarted.state["pending_hours"])
        self.assertEqual(restarted.integrate(self.now)[1], 24)
        self.assertEqual(restarted.state["pending_hours"], [])
        self.assertEqual(restarted.process_file(path, "air_quality"), 0)

    def test_calendar_changes_only_local_day_and_removed_date_becomes_unknown(self):
        self.processor.process_file(self.station_file(), "air_quality")
        self.processor.integrate(self.now)
        path = self.raw / "calendar/calendar.csv"
        pd.DataFrame({"dia": ["02/01/2024"], "laborable / festivo / domingo festivo": ["laborable"]}).to_csv(path, sep=";", index=False)
        self.assertEqual(self.processor.process_file(path, "calendar"), 1)
        self.assertEqual(self.processor.integrate(self.now)[1], 23)
        frame = read_store(self.processed / "integrated/operational")
        self.assertTrue(frame.loc[frame.date == pd.Timestamp("2024-01-01"), "is_working_day"].isna().all())

    def test_xml_aggregates_intervals_and_revision_removes_invalid_sensor(self):
        first = self.xml("first.xml", "15", 100)
        second = self.xml("second.xml", "30", 300)
        self.processor.process_file(first, "traffic")
        self.processor.process_file(second, "traffic")
        frame = read_store(self.processor.root / "traffic/hourly")
        self.assertEqual(frame.traffic_intensity_mean.iloc[0], 200)
        self.xml("second.xml", "30", 300, error="S")
        self.processor.process_file(second, "traffic")
        frame = read_store(self.processor.root / "traffic/hourly")
        self.assertEqual(frame.traffic_intensity_mean.iloc[0], 100)
        self.assertEqual(frame.traffic_valid_sensors.iloc[0], 1)

    def test_historical_traffic_correction_aggregates_only_affected_hour(self):
        path = self.raw / "month.zip"
        rows = [traffic_row(fecha="2024-01-01 10:15:00"), traffic_row(fecha="2024-01-01 11:15:00")]
        def write():
            with ZipFile(path, "w") as archive:
                archive.writestr("traffic.csv", pd.DataFrame(rows).to_csv(sep=";", index=False))
        write()
        self.processor.process_file(path, "traffic", True)
        rows[0]["intensidad"] = 777
        write()
        with patch.object(traffic, "process_zip", wraps=traffic.process_zip) as process:
            self.assertEqual(self.processor.process_file(path, "traffic", True), 1)
            self.assertEqual(process.call_args.kwargs["hours"], [pd.Timestamp("2024-01-01T10Z")])
        self.assertEqual(read_store(self.processor.root / "traffic/hourly").traffic_intensity_mean.iloc[0], 777)
        provisional = self.xml("snapshot.xml", "15", 9999)
        self.assertEqual(self.processor.process_file(provisional, "traffic"), 0)

    def test_older_xml_cannot_replace_newer_revision_of_same_event(self):
        newest = self.xml("newest.xml", "15", 300)
        self.processor.process_file(newest, "traffic")
        older = self.xml("older.xml", "15", 100)
        os.utime(older, ns=(newest.stat().st_atime_ns, newest.stat().st_mtime_ns - 1_000_000_000))
        self.assertEqual(self.processor.process_file(older, "traffic"), 0)
        self.assertEqual(read_store(self.processor.root / "traffic/hourly").traffic_intensity_mean.iloc[0], 300)

    def test_weather_uses_delta_and_keeps_circular_wind_aggregation(self):
        path = self.station_file("weather.csv", MAGNITUD=82, H01=350)
        self.processor.process_file(path, "weather")
        self.station_file("weather.csv", MAGNITUD=82, H01=10)
        self.assertEqual(self.processor.process_file(path, "weather"), 1)
        self.assertGreater(read_store(self.processor.root / "weather/hourly").wind_direction_sin.iloc[0], 0)

    def test_calendar_reintegrates_23_or_25_hours_at_dst_boundaries(self):
        for day, expected in [("2024-03-31", 23), ("2024-10-27", 25)]:
            with self.subTest(day=day):
                root = self.base / day
                processor = IncrementalProcessor(root / "processed", root / "raw")
                local_start = pd.Timestamp(day).tz_localize("Europe/Madrid")
                timestamps = pd.date_range(local_start - pd.Timedelta(days=1), local_start + pd.Timedelta(days=2), freq="h").tz_convert("UTC")
                measurements = pd.DataFrame({"timestamp": timestamps, "station_id": 1, "no2": 10.})
                processor.apply("air_quality", air_quality.aggregate_hourly(measurements, [1]), 1, 1, None)
                raw = root / "raw/calendar/calendar.csv"
                raw.parent.mkdir(parents=True)
                daily = pd.DataFrame({"dia": [pd.Timestamp(day).strftime("%d/%m/%Y")],
                                      "laborable / festivo / domingo festivo": ["laborable"]})
                daily.to_csv(raw, sep=";", index=False)
                processor.process_file(raw, "calendar")
                now = timestamps.max()
                processor.integrate(now)
                daily.iloc[0, 1] = "festivo"
                daily.to_csv(raw, sep=";", index=False)
                processor.process_file(raw, "calendar")
                self.assertEqual(processor.integrate(now)[1], expected)


class HistoricalDownloadTests(unittest.TestCase):
    def test_http_304_preserves_local_file_without_body_download(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "historical.csv"
            path.write_bytes(b"old")
            before = path.stat().st_mtime_ns
            response = MagicMock(status_code=304)
            response.__enter__.return_value = response
            with patch.object(downloader.requests, "get", return_value=response) as get:
                self.assertEqual(downloader.download_file("https://example.test/data", path, revalidate=True), path)
                self.assertIn("If-Modified-Since", get.call_args.kwargs["headers"])
            response.iter_content.assert_not_called()
            self.assertEqual(path.stat().st_mtime_ns, before)

    def test_identical_http_200_preserves_mtime_and_stores_etag(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "historical.csv"
            path.write_bytes(b"column\nvalue\n")
            before = path.stat().st_mtime_ns
            response = MagicMock(status_code=200)
            response.headers = {"ETag": '"revision-1"'}
            response.iter_content.return_value = [path.read_bytes()]
            response.__enter__.return_value = response
            with patch.object(downloader.requests, "get", return_value=response):
                downloader.download_file("https://example.test/data", path, revalidate=True)
            self.assertEqual(path.stat().st_mtime_ns, before)
            self.assertIn("revision-1", path.with_suffix(".csv.http.json").read_text())

    def test_changed_http_200_replaces_local_content(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "historical.csv"
            path.write_bytes(b"old\nvalue\n")
            response = MagicMock(status_code=200)
            response.headers = {"ETag": '"revision-2"'}
            response.iter_content.return_value = [b"new\nvalue\n"]
            response.__enter__.return_value = response
            with patch.object(downloader.requests, "get", return_value=response):
                downloader.download_file("https://example.test/data", path, revalidate=True)
            self.assertEqual(path.read_bytes(), b"new\nvalue\n")


if __name__ == "__main__":
    unittest.main()
