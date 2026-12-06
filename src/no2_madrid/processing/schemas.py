"""Columnas y orden de las salidas agregadas del preprocesamiento."""

AIR_QUALITY_COLUMNS = [
    "timestamp", "no2_mean", "no2_max", "no2_min", "no2_std",
    "no2_median", "no2_valid_stations", "no2_coverage",
]

WEATHER_COLUMNS = [
    "timestamp", "temperature_mean", "wind_speed_mean", "wind_direction_sin",
    "wind_direction_cos", "humidity_mean", "pressure_mean",
    "solar_radiation_mean", "precipitation_mean",
]

TRAFFIC_HOURLY_COLUMNS = [
    "timestamp", "traffic_intensity_mean", "traffic_intensity_std",
    "traffic_occupancy_mean", "traffic_occupancy_std", "traffic_load_mean",
    "traffic_load_std", "traffic_valid_sensors",
]

CALENDAR_COLUMNS = [
    "date", "day_of_week", "is_weekend", "is_holiday", "is_working_day",
    "holiday_type", "holiday_name",
]

INTEGRATED_COLUMNS = (
    AIR_QUALITY_COLUMNS + WEATHER_COLUMNS[1:]
    + TRAFFIC_HOURLY_COLUMNS[1:] + CALENDAR_COLUMNS
)
