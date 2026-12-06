# NO₂ Madrid

El preprocesamiento produce cuatro datasets agregados en Parquet y conserva
las mediciones por estación y las medias horarias por sensor. Los archivos
originales permanecen en `data/raw/`.

| Dataset | Columnas | Granularidad | Clave |
| --- | ---: | --- | --- |
| Calidad del aire | 8 | Horaria, UTC | `timestamp` |
| Meteorología | 9 | Horaria, UTC | `timestamp` |
| Tráfico | 8 | Horaria, UTC | `timestamp` |
| Calendario laboral | 7 | Diaria, fecha local de Madrid | `date` |
| Integrado | 30 | Horaria, UTC | `timestamp` |

## Esquemas de salida

**Calidad del aire**

```text
timestamp
no2_mean
no2_max
no2_min
no2_std
no2_median
no2_valid_stations
no2_coverage
```

Se selecciona la magnitud NO₂ (8). Las mediciones inválidas y las negativas
pasan a nulo. Cada estación aporta como máximo una medición por hora.
`no2_coverage` es el número de estaciones con NO₂ válido dividido por el número
de estaciones seleccionadas en el histórico; se utiliza esa misma selección
en tiempo real. Con cobertura inferior al 80 %, las cinco estadísticas pasan
a nulo y se conservan el recuento y la cobertura. El umbral es inclusivo:
una cobertura de 0,8 se considera suficiente.

**Meteorología**

```text
timestamp
temperature_mean
wind_speed_mean
wind_direction_sin
wind_direction_cos
humidity_mean
pressure_mean
solar_radiation_mean
precipitation_mean
```

Las variables escalares son medias entre estaciones con mediciones válidas.
Para el viento se promedian el seno y el coseno de las direcciones válidas
de cada estación, evitando la media aritmética de ángulos. Las variables
ausentes conservan su columna con valores nulos.

**Tráfico**

```text
timestamp
traffic_intensity_mean
traffic_intensity_std
traffic_occupancy_mean
traffic_occupancy_std
traffic_load_mean
traffic_load_std
traffic_valid_sensors
```

Primero se calculan medias horarias por sensor y después estadísticas entre
sensores: cada sensor tiene el mismo peso. Cada variable utiliza sus propias
mediciones válidas; `traffic_valid_sensors` cuenta exclusivamente los sensores
con intensidad válida. Las desviaciones estándar de aire y tráfico son
muestrales (`ddof=1`); con menos de dos mediciones válidas quedan en nulo.
Se excluyen registros con error, valores negativos y ocupaciones/cargas fuera
de 0–100. No se incluye velocidad de vehículos.

**Calendario laboral**

```text
date
day_of_week
is_weekend
is_holiday
is_working_day
holiday_type
holiday_name
```

`date` es una fecha local sin zona horaria. Lunes es 0 y domingo es 6.
Los indicadores son 0/1. Se conserva el tipo y el nombre del festivo de la
fuente; quedan nulos en días no festivos o cuando la fuente no los proporciona.
Por defecto se conservan fechas desde 2023.

## Archivos

```text
data/processed/
  air_quality/
    stations.parquet
    historical_stations.parquet
    realtime_stations.parquet
    historical_hourly.parquet
    realtime_hourly.parquet
  weather/
    historical_stations.parquet
    realtime_stations.parquet
    historical_hourly.parquet
    realtime_hourly.parquet
  traffic/
    historical/<año>/<archivo>.parquet
    historical_sensors/<año>/<archivo>.parquet
    realtime_sensors.parquet
    realtime_hourly.parquet
  calendar/
    calendar.parquet
  integrated/
    historical.parquet
    realtime.parquet
```

Las claves de las salidas desagregadas son:

- Aire: `timestamp`, `station_id`; conserva `no2` y `validity`.
- Meteorología: `timestamp`, `station_id`, `variable`; conserva `magnitude`,
  `value` y `validity`.
- Tráfico: `timestamp`, `sensor_id`; conserva `traffic_intensity`,
  `traffic_occupancy` y `traffic_load` como medias horarias por sensor.
  Los intervalos originales siguen disponibles en los CSV/XML de `data/raw/`.

Los históricos de tráfico solo se omiten si existen las salidas de ciudad y
de sensores, son al menos tan recientes como el ZIP y la salida de ciudad
tiene el esquema vigente. Las salidas antiguas deben reprocesarse.

## Integración

Se crea una secuencia continua de horas entre el primer y el último timestamp
del aire y se unen aire, meteorología y tráfico por `timestamp` en UTC. El
calendario se une por la fecha obtenida al convertir cada hora a
`Europe/Madrid`. El orden final es: las 8 columnas de aire, las 8 variables
meteorológicas, las 7 variables de tráfico y las 7 columnas del calendario.

Se comprueban los esquemas, las claves únicas, las fechas no nulas y la
alineación horaria. Los huecos se mantienen como nulos; no se imputan. En
tiempo real se excluyen las horas que todavía no han finalizado. Las salidas
agregadas de cada fuente no insertan horas completamente ausentes; la serie
continua se construye durante la integración.

La conversión de datos locales descarta las horas ambiguas o inexistentes
durante los cambios de horario. No se reconstruye la hora repetida de otoño.

`no2_mean` conserva el valor observado de su hora. La creación de objetivos
como `target_no2_1h` o `target_no2_24h` corresponde a la preparación del modelo,
una vez elegido el horizonte. No se desplaza la variable durante la integración.

## Ejecución

Con el entorno instalado y los datos descargados, desde la raíz del proyecto:

```powershell
.venv/Scripts/python.exe -m no2_madrid.ingestion.calendar
.venv/Scripts/python.exe -m no2_madrid.processing.calendar
.venv/Scripts/python.exe -m no2_madrid.processing.air_quality historical
.venv/Scripts/python.exe -m no2_madrid.processing.weather historical
.venv/Scripts/python.exe -m no2_madrid.processing.traffic historical
.venv/Scripts/python.exe -m no2_madrid.integration.merge historical
```

Para tiempo real, el histórico de aire debe haber generado `stations.parquet`:

```powershell
.venv/Scripts/python.exe -m no2_madrid.processing.air_quality realtime
.venv/Scripts/python.exe -m no2_madrid.processing.weather realtime
.venv/Scripts/python.exe -m no2_madrid.processing.traffic realtime
.venv/Scripts/python.exe -m no2_madrid.integration.merge realtime
```

## Validación

```powershell
.venv/Scripts/python.exe -W error -m unittest discover -s tests -v
.venv/Scripts/python.exe tests/check_local_data.py --skip-full-traffic
```

La suite automática usa datos de prueba y no requiere red. Comprueba los
esquemas exactos y el flujo completo histórico y en tiempo real, incluidos
los Parquet desagregados, la cobertura, las estadísticas y el calendario.
La segunda comprobación usa los datos locales y salidas temporales. Sin
`--skip-full-traffic`, procesa además el ZIP de tráfico más pequeño completo;
esa ejecución puede tardar varios minutos.
