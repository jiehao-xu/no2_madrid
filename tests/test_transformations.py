"""Pruebas sin red: python -m unittest discover -s tests -v."""

import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

import numpy as np
import pandas as pd
from pandas.testing import assert_frame_equal

from no2_madrid.processing import air_quality, calendar, traffic, utils, weather
from no2_madrid.integration import merge


EXPECTED = {
    "air_quality": ["timestamp", "no2_mean", "no2_max", "no2_min", "no2_std",
                    "no2_median", "no2_valid_stations", "no2_coverage"],
    "weather": ["timestamp", "temperature_mean", "wind_speed_mean", "wind_direction_sin",
                "wind_direction_cos", "humidity_mean", "pressure_mean",
                "solar_radiation_mean", "precipitation_mean"],
    "traffic": ["timestamp", "traffic_intensity_mean", "traffic_intensity_std",
                "traffic_occupancy_mean", "traffic_occupancy_std", "traffic_load_mean",
                "traffic_load_std", "traffic_valid_sensors"],
    "calendar": ["date", "day_of_week", "is_weekend", "is_holiday", "is_working_day",
                 "holiday_type", "holiday_name"],
}
EXPECTED_INTEGRATED = (EXPECTED["air_quality"] + EXPECTED["weather"][1:]
                       + EXPECTED["traffic"][1:] + EXPECTED["calendar"])


def hourly_row(**changes):
    row = dict(ESTACION=1, MAGNITUD=8, ANO=2024, MES=1, DIA=1)
    for hour in range(1, 25):
        row[f"H{hour:02}"] = hour
        row[f"V{hour:02}"] = "V"
    row.update(changes)
    return row


def traffic_row(**changes):
    row = dict(id=1, fecha="01/02/2024 10:15:00", intensidad=100,
               ocupacion=20, carga=30, error="N")
    row.update(changes)
    return row


class HourlyTests(unittest.TestCase):
    def test_normalization_does_not_mutate_input(self):
        frame = pd.DataFrame({" año ": [2024], " estación ": [1]})
        result = utils.normalize_columns(frame)
        self.assertEqual(list(result), ["ANO", "ESTACIÓN"])
        self.assertEqual(list(frame), [" año ", " estación "])

    def test_utc_and_midnight_rollover(self):
        result = utils.hourly_to_long(pd.DataFrame([hourly_row()]), "Europe/Madrid")
        self.assertEqual(len(result), 24)
        self.assertEqual(result.timestamp.iloc[0], pd.Timestamp("2024-01-01T00:00Z"))
        self.assertEqual(result.timestamp.iloc[-1], pd.Timestamp("2024-01-01T23:00Z"))
        summer = utils.hourly_to_long(pd.DataFrame([hourly_row(MES=7)]), "Europe/Madrid")
        self.assertEqual(summer.timestamp.iloc[0], pd.Timestamp("2024-06-30T23:00Z"))

    def test_invalid_and_non_numeric_values(self):
        result = utils.hourly_to_long(pd.DataFrame([
            hourly_row(H01="bad", H02=99, V02="N", V03=" v ")
        ]), "Europe/Madrid")
        self.assertTrue(result.value.iloc[:2].isna().all())
        self.assertEqual(result.value.iloc[2], 3)

    def test_dst_discards_ambiguous_and_nonexistent_hours(self):
        for month, day in [(3, 31), (10, 27)]:
            with self.subTest(month=month):
                result = utils.hourly_to_long(pd.DataFrame([
                    hourly_row(MES=month, DIA=day)
                ]), "Europe/Madrid")
                self.assertEqual(len(result), 23)
                self.assertFalse(result.timestamp.isna().any())
                self.assertTrue(result.timestamp.is_unique)

    def test_missing_validity_or_hours_raise(self):
        frame = pd.DataFrame([hourly_row()]).drop(columns="V01")
        with self.assertRaisesRegex(ValueError, "V01"):
            utils.hourly_to_long(frame, "UTC")
        with self.assertRaisesRegex(ValueError, "columnas horarias"):
            utils.hourly_to_long(frame.drop(columns=[f"H{h:02}" for h in range(1, 25)]), "UTC")

    def test_csv_zip_and_parquet_roundtrip(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            frame = pd.DataFrame([hourly_row()])
            csv = root / "input.csv"
            frame.to_csv(csv, sep=";", index=False, encoding="utf-8-sig")
            archive = root / "input.zip"
            with ZipFile(archive, "w") as z:
                z.write(csv, "nested/input.CSV")
                z.writestr("ignore.txt", "ignore")
            assert_frame_equal(next(utils.read_csv_files(csv)), next(utils.read_csv_files(archive)))
            transformed = air_quality.process_file(archive)
            path = utils.save_parquet(transformed, root / "nested/result.parquet")
            assert_frame_equal(transformed, pd.read_parquet(path))
            self.assertFalse(path.with_suffix(".parquet.part").exists())


class AirQualityTests(unittest.TestCase):
    def test_only_no2_negative_values_and_validity(self):
        frame = pd.DataFrame([hourly_row(H01=-1, V02="N"), hourly_row(MAGNITUD=12)])
        result = air_quality.transform_air_quality(frame)
        self.assertEqual(len(result), 24)
        self.assertTrue(result.no2.iloc[:2].isna().all())
        self.assertNotIn("magnitude", result)
        with self.assertRaisesRegex(ValueError, "NO2"):
            air_quality.transform_air_quality(pd.DataFrame([hourly_row(MAGNITUD=12)]))

    def test_statistics_and_coverage_threshold(self):
        frame = pd.DataFrame(dict(timestamp=[pd.Timestamp("2024-01-01", tz="UTC")] * 3,
                                  station_id=[1, 2, 99], no2=[10., 30., 999.]))
        result = air_quality.aggregate_hourly(frame, [1, 2], min_coverage=1).iloc[0]
        self.assertEqual(result.no2_mean, 20)
        self.assertEqual(result.no2_min, 10)
        self.assertEqual(result.no2_max, 30)
        self.assertEqual(result.no2_median, 20)
        self.assertAlmostEqual(result.no2_std, np.sqrt(200))
        self.assertEqual(result.no2_coverage, 1)
        low = air_quality.aggregate_hourly(frame, [1, 2, 3]).iloc[0]
        self.assertTrue(pd.isna(low.no2_mean))
        self.assertEqual(low.no2_valid_stations, 2)
        with self.assertRaises(ValueError):
            air_quality.aggregate_hourly(frame, [])

    def test_duplicates_do_not_inflate_coverage_and_boundary_is_valid(self):
        frame = pd.DataFrame(dict(timestamp=[pd.Timestamp("2024-01-01", tz="UTC")] * 5,
                                  station_id=[1, 2, 3, 4, 4], no2=[10., 20., 30., 999., 40.]))
        result = air_quality.aggregate_hourly(frame, [1, 2, 3, 4, 5]).iloc[0]
        self.assertEqual(result.no2_coverage, .8)
        self.assertEqual(result.no2_valid_stations, 4)
        self.assertEqual(result.no2_mean, 25)


class WeatherTests(unittest.TestCase):
    def test_magnitudes_and_missing_columns(self):
        frame = pd.DataFrame([hourly_row(MAGNITUD=m) for m in [*weather.MAGNITUDES, 8]])
        result = weather.transform_weather(frame)
        self.assertEqual(set(result.variable), set(weather.MAGNITUDES.values()))
        self.assertEqual(len(result), 7 * 24)
        hourly = weather.aggregate_hourly(result)
        self.assertEqual(len(hourly), 24)
        self.assertEqual(hourly.temperature_mean.iloc[0], 1)
        with self.assertRaises(ValueError):
            weather.transform_weather(pd.DataFrame([hourly_row()]))

    def test_wind_circular_components_and_duplicates(self):
        timestamp = pd.Timestamp("2024-01-01", tz="UTC")
        frame = pd.DataFrame(dict(timestamp=[timestamp] * 5,
            station_id=[1, 1, 2, 1, 1],
            variable=["wind_direction", "wind_direction", "wind_direction", "temperature", "temperature"],
            value=[180., 350., 10., 999., 20.]))
        result = weather.aggregate_hourly(frame).iloc[0]
        self.assertAlmostEqual(result.wind_direction_sin, 0)
        self.assertAlmostEqual(result.wind_direction_cos, np.cos(np.deg2rad(10)))
        self.assertEqual(result.temperature_mean, 20)
        self.assertTrue(pd.isna(result.humidity_mean))

    def test_only_wind_invalid_direction(self):
        frame = pd.DataFrame(dict(timestamp=[pd.Timestamp("2024-01-01", tz="UTC")],
                                  station_id=[1], variable=["wind_direction"], value=[361.]))
        result = weather.aggregate_hourly(frame)
        self.assertEqual(len(result), 1)
        self.assertTrue(result.wind_direction_cos.isna().all())


class TrafficTests(unittest.TestCase):
    def test_normalization_and_invalid_rows(self):
        frame = pd.DataFrame([traffic_row(), traffic_row(id=2, intensidad=-1, ocupacion=101, carga=-1),
            traffic_row(error="S"), traffic_row(fecha="bad"), traffic_row(id="bad")])
        result = traffic.normalize_traffic(frame)
        self.assertEqual(len(result), 2)
        self.assertEqual(result.timestamp.iloc[0], pd.Timestamp("2024-02-01T09:15Z"))
        self.assertTrue(result[traffic.TRAFFIC_COLUMNS].iloc[1].isna().all())

    def test_sensor_deduplication_hour_end_and_city_mean(self):
        frame = pd.DataFrame([traffic_row(), traffic_row(intensidad=200),
            traffic_row(fecha="01/02/2024 10:30:00", intensidad=400), traffic_row(id=2, intensidad=100)])
        hourly = traffic.aggregate_sensor_hourly(traffic.normalize_traffic(frame))
        self.assertEqual(len(hourly), 2)
        self.assertEqual(hourly.timestamp.iloc[0], pd.Timestamp("2024-02-01T10:00Z"))
        self.assertEqual(hourly.traffic_intensity.iloc[0], 300)
        city = traffic.aggregate_city_hourly(hourly).iloc[0]
        self.assertEqual(city.traffic_intensity_mean, 200)
        self.assertEqual(city.traffic_valid_sensors, 2)

    def test_city_statistics_use_equal_sensor_weights_and_separate_valid_counts(self):
        frame = pd.DataFrame([
            traffic_row(ocupacion=10, carga=20),
            traffic_row(fecha="01/02/2024 10:30:00", ocupacion=30, carga=40),
            traffic_row(id=2, intensidad=300, ocupacion=40, carga=50),
            traffic_row(id=3, intensidad=-1, ocupacion=60, carga=70),
        ])
        result = traffic.aggregate_city_hourly(
            traffic.aggregate_sensor_hourly(traffic.normalize_traffic(frame))
        ).iloc[0]
        self.assertEqual(result.traffic_intensity_mean, 200)
        self.assertAlmostEqual(result.traffic_intensity_std, np.sqrt(20000))
        self.assertEqual(result.traffic_occupancy_mean, 40)
        self.assertEqual(result.traffic_occupancy_std, 20)
        self.assertEqual(result.traffic_load_mean, 50)
        self.assertEqual(result.traffic_load_std, 20)
        self.assertEqual(result.traffic_valid_sensors, 2)

    def test_zip_aggregation_matches_sensor_path_across_chunks(self):
        frame = pd.DataFrame([traffic_row(), traffic_row(fecha="01/02/2024 10:30:00", intensidad=400),
                              traffic_row(id=2, intensidad=-1)])
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "traffic.zip"
            with ZipFile(path, "w") as z:
                z.writestr("data.csv", frame.to_csv(sep=";", index=False))
            read_csv = pd.read_csv
            def small_chunks(*args, **kwargs):
                kwargs["chunksize"] = 1
                return read_csv(*args, **kwargs)
            with patch.object(traffic.pd, "read_csv", side_effect=small_chunks):
                actual = traffic.process_zip(path)
            expected = traffic.aggregate_sensor_hourly(traffic.normalize_traffic(frame))
            assert_frame_equal(actual, expected)

    def test_xml_and_missing_metadata(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "data.xml"
            path.write_text("<pms><fecha_hora>01/02/2024 10:15:00</fecha_hora><pm>"
                "<idelem>1</idelem><intensidad>100</intensidad><ocupacion>20</ocupacion>"
                "<carga>30</carga><error>N</error></pm></pms>", encoding="utf-8")
            self.assertEqual(len(traffic.normalize_traffic(traffic.read_xml(path))), 1)
            for xml in ["<pms/>", "<pms><fecha_hora>today</fecha_hora></pms>"]:
                path.write_text(xml, encoding="utf-8")
                with self.assertRaises(ValueError):
                    traffic.read_xml(path)


class CalendarTests(unittest.TestCase):
    def test_holiday_metadata_is_preserved_and_optional(self):
        frame = pd.DataFrame({"Dia": ["01/01/2024", "02/01/2024"],
            "Laborable / Festivo / Domingo festivo": ["Festivo", "Laborable"],
            "Tipo de festivo": [" Nacional ", ""], "Festividad": [" Año Nuevo ", ""]})
        result = calendar.transform_calendar(frame)
        self.assertEqual(list(result), EXPECTED["calendar"])
        self.assertEqual(result.holiday_type.iloc[0], "Nacional")
        self.assertEqual(result.holiday_name.iloc[0], "Año Nuevo")
        self.assertTrue(pd.isna(result.holiday_type.iloc[1]))
        self.assertTrue(pd.isna(result.holiday_name.iloc[1]))
        missing = calendar.transform_calendar(frame.drop(columns=["Tipo de festivo", "Festividad"]))
        self.assertTrue(missing[["holiday_type", "holiday_name"]].isna().all().all())

    def test_flags_filter_and_last_duplicate(self):
        frame = pd.DataFrame({" Dia ": ["31/12/2022", "01/01/2023", "02/01/2023", "07/01/2023", "02/01/2023"],
            "Laborable / Festivo / Domingo festivo": ["Festivo", "Domingo festivo", "Festivo", "Sábado", " laborable "]})
        result = calendar.transform_calendar(frame).reset_index(drop=True)
        self.assertEqual(len(result), 3)
        self.assertEqual(result.is_weekend.tolist(), [1, 0, 1])
        self.assertEqual(result.is_holiday.tolist(), [1, 0, 0])
        self.assertEqual(result.is_working_day.tolist(), [0, 1, 0])


class IntegrationTests(unittest.TestCase):
    def test_complete_pipeline_with_local_fixtures(self):
        with tempfile.TemporaryDirectory() as directory, ExitStack() as stack:
            root = Path(directory)
            processed = root / "processed"
            for name, module in [("air_quality", air_quality), ("weather", weather), ("traffic", traffic)]:
                historical = root / "raw/historical" / name / "2024"
                realtime = root / "raw/realtime" / name
                historical.mkdir(parents=True)
                realtime.mkdir(parents=True)
                stack.enter_context(patch.object(module, "HISTORICAL_DIR", historical.parent))
                stack.enter_context(patch.object(module, "REALTIME_DIR", realtime))
                stack.enter_context(patch.object(module, "OUTPUT_DIR", processed / name))
                if module is traffic:
                    with ZipFile(historical / "january.zip", "w") as archive:
                        archive.writestr("traffic.csv", pd.DataFrame([
                            traffic_row(fecha="01/01/2024 00:15:00")
                        ]).to_csv(sep=";", index=False))
                    (realtime / "snapshot.xml").write_text(
                        "<pms><fecha_hora>01/01/2024 00:15:00</fecha_hora><pm>"
                        "<idelem>1</idelem><intensidad>100</intensidad><ocupacion>20</ocupacion>"
                        "<carga>30</carga><error>N</error></pm></pms>", encoding="utf-8")
                else:
                    magnitudes = [8] if module is air_quality else weather.MAGNITUDES
                    frame = pd.DataFrame([hourly_row(MAGNITUD=m) for m in magnitudes])
                    frame.to_csv(historical / "january.csv", sep=";", index=False)
                    frame.to_csv(realtime / "snapshot.csv", sep=";", index=False)
                module.process_historical()
                module.process_realtime()
                historical_path = (
                    processed / name / "historical/2024/january.parquet"
                    if module is traffic else processed / name / "historical_hourly.parquet"
                )
                for path in [historical_path, processed / name / "realtime_hourly.parquet"]:
                    output = pd.read_parquet(path)
                    self.assertEqual(list(output), EXPECTED[name])
                    self.assertTrue(output.timestamp.is_unique)
                    self.assertEqual(str(output.timestamp.dt.tz), "UTC")
                if module is traffic:
                    sensor_path = processed / name / "historical_sensors/2024/january.parquet"
                    for path in [sensor_path, processed / name / "realtime_sensors.parquet"]:
                        sensors = pd.read_parquet(path)
                        self.assertEqual(list(sensors), ["timestamp", "sensor_id", "traffic_intensity",
                                                         "traffic_occupancy", "traffic_load"])
                        self.assertFalse(sensors.duplicated(["timestamp", "sensor_id"]).any())
                    with patch.object(traffic, "process_zip") as process_zip:
                        traffic.process_historical()
                        process_zip.assert_not_called()
                    # Una salida antigua no debe saltarse al volver a procesar.
                    pd.read_parquet(historical_path).drop(columns="traffic_load_std").to_parquet(
                        historical_path, index=False)
                    with patch.object(traffic, "process_zip", wraps=traffic.process_zip) as process_zip:
                        traffic.process_historical()
                        process_zip.assert_called_once()
                else:
                    for mode in ["historical", "realtime"]:
                        stations = pd.read_parquet(processed / name / f"{mode}_stations.parquet")
                        keys = ["timestamp", "station_id"]
                        if module is weather:
                            keys.append("variable")
                        self.assertFalse(stations.duplicated(keys).any())

            calendar_file = root / "calendar.csv"
            pd.DataFrame({"Dia": ["01/01/2024", "02/01/2024"],
                "Laborable / Festivo / Domingo festivo": ["Festivo", "Laborable"]}).to_csv(
                    calendar_file, sep=";", index=False)
            stack.enter_context(patch.object(calendar, "INPUT_FILE", calendar_file))
            stack.enter_context(patch.object(calendar, "OUTPUT_FILE", processed / "calendar/calendar.parquet"))
            calendar.process_calendar()
            self.assertEqual(list(pd.read_parquet(calendar.OUTPUT_FILE)), EXPECTED["calendar"])
            stack.enter_context(patch.object(merge, "PROCESSED_DIR", processed))
            stack.enter_context(patch.object(merge, "OUTPUT_DIR", processed / "integrated"))
            for mode in ["historical", "realtime"]:
                result = pd.read_parquet(merge.integrate_datasets(mode))
                self.assertEqual(len(result), 24)
                self.assertEqual(result.no2_mean.iloc[0], 1)
                self.assertEqual(list(result), EXPECTED_INTEGRATED)
                self.assertEqual(len(result.columns), 30)
                self.assertEqual(result.temperature_mean.iloc[0], 1)
                self.assertEqual(result.traffic_intensity_mean.iloc[0], 100)
                self.assertEqual(result.is_holiday.tolist(), [1] * 23 + [0])

    def test_merge_continuous_hours_local_calendar_and_duplicate_rejection(self):
        timestamps = pd.to_datetime(["2024-06-30T22:00Z", "2024-07-01T00:00Z"])
        air = pd.DataFrame(dict(timestamp=timestamps, no2_mean=[10., 30.])).reindex(columns=EXPECTED["air_quality"])
        met = pd.DataFrame(dict(timestamp=timestamps, temperature_mean=[20., 22.])).reindex(columns=EXPECTED["weather"])
        tr = pd.DataFrame(dict(timestamp=timestamps, traffic_intensity_mean=[100., 200.])).reindex(columns=EXPECTED["traffic"])
        cal = pd.DataFrame(dict(date=pd.to_datetime(["2024-07-01"]), is_working_day=[1])).reindex(columns=EXPECTED["calendar"])
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(merge, "OUTPUT_DIR", Path(directory)), \
             patch.object(merge, "load_air_quality", return_value=air), \
             patch.object(merge, "load_weather", return_value=met), \
             patch.object(merge, "load_traffic", return_value=tr), \
             patch.object(merge, "load_calendar", return_value=cal):
            for mode in ["historical", "realtime"]:
                result = pd.read_parquet(merge.integrate_datasets(mode))
                self.assertEqual(len(result), 3)
                self.assertTrue(pd.isna(result.no2_mean.iloc[1]))
                self.assertEqual(result.is_working_day.tolist(), [1, 1, 1])
                self.assertTrue(result.timestamp.is_unique)
            with patch.object(merge, "load_weather", return_value=pd.concat([met, met])):
                with self.assertRaisesRegex(ValueError, "duplicados"):
                    merge.integrate_datasets("historical")
            with patch.object(merge, "load_weather", return_value=met.rename(columns={"temperature_mean": "temperature"})):
                with self.assertRaisesRegex(ValueError, "Esquema incorrecto en weather"):
                    merge.integrate_datasets("historical")
            with patch.object(merge, "load_air_quality", return_value=air.iloc[:0]):
                with self.assertRaisesRegex(ValueError, "No hay horas"):
                    merge.integrate_datasets("historical")


if __name__ == "__main__":
    unittest.main()
