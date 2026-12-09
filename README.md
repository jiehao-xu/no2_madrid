# NO₂ Madrid

Aplicación end-to-end de datos e inteligencia artificial para predecir la
**concentración media horaria de NO₂ de la red municipal de Madrid para un
instante situado a 24 horas del origen**, en µg/m³.

La referencia municipal es la media aritmética de las mediciones válidas de las
estaciones seleccionadas. Cada estación pesa igual: no es una media ponderada
por superficie o población ni una estimación de la exposición de cada barrio.
El resultado corresponde a una fecha y hora explícitas; no representa la media
diaria de mañana ni una curva de las 24 horas siguientes.

El flujo completo es:

```text
Ingesta → Procesamiento incremental → Integración horaria → Feature engineering
       → Modelo XGBoost → Predicciones archivadas → API → Dashboard y Gemini
```

El preprocesamiento produce cuatro datasets agregados en Parquet y conserva
las mediciones por estación y las medias horarias por sensor. Los archivos
originales permanecen en `data/raw/`.

## Descargar y comprobar desde cero

Necesitas Git, Python 3.13 y uv. Los siguientes pasos se ejecutan desde la raíz
del repositorio.

### Descargar e instalar

Si todavía no tienes uv:

```bash
python -m pip install uv==0.12.9
```

Después:

```bash
git clone https://github.com/jiehao-xu/no2_madrid.git
cd no2_madrid
uv sync --frozen --group analysis --group dev
```

Alternativa con pip (Python 3.13, desde la raíz):

```bash
python -m pip install -r requirements.txt
python -m pip install --no-deps -e .
```

`requirements.txt` incluye dependencias de ejecución, análisis y tests, con las
versiones y marcadores de plataforma de `uv.lock`. No se mantiene a mano:

```bash
uv export --frozen --all-groups --no-emit-project --no-hashes --output-file requirements.txt
```

Para probar los cambios de una entrega, éstos deben estar publicados en la rama
clonada. La configuración actual exige Python 3.13 o superior; los ejemplos se
han validado con Python 3.13.

### Probar la demo real sin reconstruir datos ni entrenar

En un clon con `data/processed` vacío:

```bash
uv run --no-sync python -m no2_madrid.delivery.releases
NO2_API_DEPLOYMENT_MODE=snapshot uv run --no-sync python -m uvicorn \
  no2_madrid.api.main:app --host 127.0.0.1 --port 8000 \
  --no-access-log --no-proxy-headers
```

Abrir **http://127.0.0.1:8000/**. El dashboard consulta predicciones y observaciones
reales archivadas. El primer comando descarga el paquete de GitHub Releases y
verifica su tamaño y SHA256 antes de restaurarlo. Esta consulta no descarga las fuentes, no reentrena el modelo
ni llama a Gemini automáticamente. La instantánea conserva sus fechas originales;
el panel puede indicar que está desactualizada. Su periodo y las firmas SHA256
están en `deployment/artifact.json` y `artifacts/render/manifest.json`.
El repositorio y la release son públicos: no hace falta token para descargar.

El importador no sobrescribe un directorio con datos existentes. Si ya tienes
una pipeline preparada, inicia directamente Uvicorn y conserva sus archivos.

En otra terminal, comprobar la integración HTTP y ejecutar las pruebas:

```bash
uv run --no-sync python scripts/smoke_api.py \
  --expect-data --allow-archived-snapshot
uv run --no-sync python -W error scripts/run_checks.py
```

El primer comando compara el pronóstico del dashboard con `/forecast`. El
segundo ejecuta pytest con pruebas unitarias e integración, incluidas las
respuestas simuladas de Google. No necesita claves ni evalúa de nuevo el test
real de 2026. Genera evidencia JSON y JUnit XML en `reports/ci/`.

Para ejecutar pytest directamente o seleccionar la integración de entrenamiento,
persistencia y carga/inferencia de un modelo sklearn pequeño:

```bash
uv run --no-sync python -m pytest -q
uv run --no-sync python -m pytest -q -m integration
```

### Actualizar datos y generar una predicción

Con el modelo operativo instalado:

```bash
uv run --no-sync python -m no2_madrid.orchestration.realtime
```

Este ciclo descarga los snapshots necesarios, procesa los cambios, integra,
construye las variables causales y emite una predicción si pasan los controles
de disponibilidad. No reentrena el modelo. Con `--no-download` utiliza los
archivos brutos locales; las fechas y disponibilidad siguen comprobándose.

Para programar las actualizaciones:

```bash
uv run --no-sync python -m no2_madrid.orchestration.scheduler
```

El planificador debe mantenerse activo en otra terminal. Abrir la API o pulsar
**Actualizar datos** en el dashboard sólo consulta el backend y no lo inicia.

### Probar Gemini real

Crear `.env` sólo si no existe, para conservar cualquier clave ya configurada.
En Git Bash:

```bash
if [ ! -f .env ]; then cp .env.example .env; fi
```

En PowerShell:

```powershell
if (-not (Test-Path -LiteralPath .env)) {
    Copy-Item -LiteralPath .env.example -Destination .env
}
```

Configurar, sin subir el archivo a Git:

```dotenv
AI_PROVIDER=google
GOOGLE_MODEL=gemini-3.1-flash-lite
GOOGLE_API_KEY=tu_clave_privada
```

Reiniciar Uvicorn y pulsar **Analizar con Gemini** en el dashboard. El backend
envía un resumen de evidencias y valida la respuesta estructurada. Gemini explica
el resultado numérico de XGBoost; no sustituye al modelo. Si falla el proveedor,
se comunica su indisponibilidad y el pronóstico sigue visible. No se etiqueta
una plantilla o una respuesta simulada como análisis real.

En producción, configurar las variables en el servicio de alojamiento; no
subir `.env`. El panel es público y no pide contraseña. La clave de Google sigue
sólo en el servidor. Ver [AI_USAGE.md](AI_USAGE.md) para proveedor, tarea y modelo.

### Reconstruir datos y entrenamiento completos

La instantánea permite demostrar el producto, pero no sustituye al dataset
completo para entrenar. Para reconstruirlo, seguir los apartados de ejecución,
features, entrenamiento y selección temporal de este README y la guía de
[reproducibilidad](docs/REPRODUCIBILIDAD.md). El histórico de tráfico contiene
archivos grandes y su preparación inicial puede tardar.

Los módulos se ejecutan con `python -m no2_madrid.<módulo>`, como se muestra
en los ejemplos de cada etapa.

## Aplicación, despliegue y documentación

Dashboard: **http://127.0.0.1:8000/**. API interactiva: `/docs` si está habilitada.
Para desplegar en Render: [configuración y pasos](docs/RENDER.md). El repositorio
incluye `render.yaml` y un manifiesto que fija la versión, asset y SHA256 de una
instantánea real publicada en GitHub Releases. El servicio descarga y restaura
esos datos al arrancar y los identifica como demo. El ZIP y el modelo `.joblib`
quedan fuera de Git y de la imagen Docker; no se entrena durante el despliegue.
En un clon limpio, descargar la release con el comando anterior o reconstruir
la pipeline según [reproducibilidad](docs/REPRODUCIBILIDAD.md).
Aplicación desplegada: **https://no2-madrid.onrender.com/**. Render Free puede tardar
en reactivarse tras un periodo sin visitas.

**Actualización preparada, desactivada:** [GitHub Actions + canal opcional de Render](docs/ACTUALIZACION_AUTOMATICA.md).
El código puede recuperar el estado incremental y generar paquetes nuevos, pero
el workflow sólo se ejecuta manualmente y no publica. Render sigue con la
instantánea fija; subir estos cambios no activa una publicación horaria.

### Limitación del despliegue actual: actualización de datos

La aplicación de Render carga una **instantánea fija de datos y predicciones**
desde GitHub Releases. No ejecuta APScheduler ni la ingesta periódica. El botón
**Actualizar datos** vuelve a consultar el backend; no descarga mediciones nuevas
ni genera otro pronóstico. El simulador calcula escenarios con el historial
disponible y conserva sus fechas de referencia, aunque sean antiguas.

La pipeline local ya permite descargar datos, procesar únicamente los periodos
nuevos o modificados y emitir predicciones mediante APScheduler. Para mantener
ese flujo activo en la nube hace falta un proceso permanente independiente de
la API y almacenamiento persistente compartido para los datos, los watermarks y
el registro de predicciones. También hay que configurar reinicios y comprobar
que el planificador se ejecuta y que la API recoge los resultados nuevos.

El servicio **Render Free utilizado puede suspenderse por inactividad y no
admite disco persistente**, por lo que el despliegue actual no proporciona esa
arquitectura. Puede implantarse en un alojamiento de pago adecuado o en un
servidor propio. Véanse las [limitaciones oficiales de Render Free](https://render.com/docs/free).
Las peticiones periódicas a `/health` no sustituyen la ejecución de la pipeline.

La actualización programada reutilizaría el modelo entrenado para generar
pronósticos con observaciones recientes; **no implica reentrenar automáticamente
el modelo**. La alternativa con GitHub Actions y publicación de paquetes también
permanece desactivada, según la configuración documentada.

| Entregable | Documento o comando |
|---|---|
| Preparar datos/modelo en otro equipo | [Reproducibilidad y paquete de demo](docs/REPRODUCIBILIDAD.md) |
| Entrenar | `python -m no2_madrid.modeling.train` y protocolo de selección descrito más abajo |
| Actualizar e inferir | `python -m no2_madrid.orchestration.realtime` |
| CI Linux/Windows y contenedor | [Workflow](.github/workflows/ci.yml) · [ejecuciones remotas](https://github.com/jiehao-xu/no2_madrid/actions/workflows/ci.yml) |
| Evidencia local y distinción frente a CI remota | [Validación de entrega](docs/EVIDENCIAS.md) |
| Declaración de uso de IA y referencias | [Proveedor, tarea y modelo](AI_USAGE.md) · [Declaración ampliada](docs/USO_IA.md) |
| Exposición de 5–7 minutos y contingencias | [Guion de demo](docs/DEMO.md) |

La CI se activa al subir el workflow. Tener tests verdes localmente no equivale
a una ejecución verde en GitHub: debe conservarse el enlace del commit entregado.

## Organización del código

```text
src/no2_madrid/
  __init__.py
  ingestion/
  processing/
  integration/
  orchestration/
    realtime.py
    scheduler.py
  analysis/
    __init__.py
    eda.py
  features/
    __init__.py
    engineering.py
  modeling/
    __init__.py
    baselines.py
    dataset.py
    metrics.py
    models.py
    tuning.py
    tune.py
    finalize.py
    train.py
    evaluate.py
    predict.py
    runtime.py
    ledger.py
    monitor.py
    explain.py
  delivery/
    bundle.py
    serve.py
  api/
    main.py
    config.py
    dependencies.py
    routers/
    schemas/
    services/
    repositories/
    static/
```

`analysis/eda.py` contiene el EDA y el informe; `features/engineering.py`
construye las variables y particiones; `modeling/baselines.py` compara las
referencias predictivas. `dataset.py` valida las particiones, `models.py`
define los pipelines y `metrics.py` calcula las métricas. `train.py` entrena
y compara los candidatos; `evaluate.py` evalúa un modelo de forma explícita;
`predict.py` guarda/carga el pipeline y aplica la misma política de predicción.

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
También se comprueba la versión de transformación mediante un archivo `.version`;
las versiones anteriores a la corrección explícita de fechas ISO se regeneran.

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
uv run --no-sync python -W error -m pytest -q
.venv/Scripts/python.exe tests/check_local_data.py --skip-full-traffic
```

La suite automática usa datos de prueba y no requiere red. Comprueba los
esquemas exactos y el flujo completo histórico y en tiempo real, incluidos
los Parquet desagregados, la cobertura, las estadísticas y el calendario.
La segunda comprobación usa los datos locales y salidas temporales. Sin
`--skip-full-traffic`, procesa además el ZIP de tráfico más pequeño completo;
esa ejecución puede tardar varios minutos.

## EDA y variables para predicción a 24 horas

```powershell
uv sync --group analysis
.venv/Scripts/python.exe -m no2_madrid.processing.traffic historical --workers 2
.venv/Scripts/python.exe -m no2_madrid.integration.merge historical
.venv/Scripts/python.exe -m no2_madrid.analysis.eda
```

El análisis genera `reports/eda_report.html`, un informe autónomo con gráficos
incrustados; las figuras originales quedan en `reports/figures/`, las tablas
en `reports/tables/` y las conclusiones calculadas en `reports/summary.json`.
El EDA de relaciones y patrones utiliza exclusivamente 2023–2024. Las
referencias predictivas se comparan sobre 2025; 2026 queda reservado para test.
La auditoría mecánica de disponibilidad sí cubre todo el histórico.

El horizonte elegido es **24 horas transcurridas en UTC**: al origen `t` se
predice `NO₂(t+24h)`. Se supone una latencia conservadora de una hora, de modo
que las observaciones explicativas llegan como máximo hasta `t−1h`. Es una
hipótesis configurable, no una latencia real medida. El calendario de la hora
objetivo sí se considera conocido. No se utilizan observaciones meteorológicas
ni de tráfico del futuro. Al cambiar el horario de verano, 24 horas UTC no
siempre conservan la misma hora local.

Las variables incluyen retardos, ventanas pasadas, dispersión espacial,
disponibilidad y ciclos temporales. No se eliminan filas horarias antes de
desplazar ni se interpola la variable objetivo. Se mantiene una versión con
nulos y se preparan particiones imputadas con medianas ajustadas exclusivamente
en train. Se purgan los orígenes cuyo objetivo cruza a otro bloque temporal.
Se exige un calentamiento de 169 horas, objetivo válido y último NO₂ disponible
para incluir una fila en una partición supervisada.

```text
data/processed/features/
  features_24h.parquet      # Variables causales, metadatos y objetivo; conserva nulos
  train_24h.parquet         # 2023–2024, filas elegibles, imputación ajustada en train
  validation_24h.parquet    # 2025, transformación con medianas de train
  test_24h.parquet          # 2026, reservado para evaluación final
  manifest_24h.json         # Predictores, medianas, particiones e hipótesis
```

Para construir solo las variables, sin regenerar el informe:

```powershell
.venv/Scripts/python.exe -m no2_madrid.features.engineering --horizon 24 --availability-delay 1
```

Las columnas `timestamp`, `target_timestamp`, `split`, `eligible` y `target_no2`
son metadatos/objetivo, no predictores. El manifiesto enumera explícitamente
las columnas que deben entrar al modelo. El integrado original sigue teniendo
30 columnas. Las referencias de validación son persistencia y estacionalidad;
el entrenamiento compara candidatos en validación y mantiene test reservado.

El control de estabilidad del tráfico enmascara sus estadísticas cuando el
recuento de sensores cae por debajo del 50% de la mediana de las 168 horas
anteriores, con un mínimo de 24 observaciones. Se conserva el recuento y se
añaden la razón relativa y un indicador. Esa razón no es cobertura sobre un
inventario fijo; es una regla causal inicial para evitar medias basadas en una
parte muy pequeña de la red reciente. El integrado de 30 columnas conserva
sus mediciones originales; el enmascarado se aplica solo al construir variables.

## Entrenamiento y comparación temporal

```powershell
uv sync
.venv/Scripts/python.exe -m no2_madrid.modeling.train
```

El comando usa `features_24h.parquet`, la versión que conserva nulos. Se
descartan las filas no elegibles, los objetivos ausentes y las fronteras
purgadas. Se comprueban horizonte, columnas, orden, fechas y particiones.
Los metadatos y el objetivo nunca se incluyen entre los predictores.
Para un entrenamiento parcial se puede usar `--models ridge xgboost`.

Se comparan Ridge, HistGradientBoosting y XGBoost sobre las mismas filas
elegibles de 2025 y se recalcula persistencia sobre esas mismas horas.
Los Parquet imputados del feature engineering siguen siendo útiles como
exportación; no son la entrada del ajuste temporal interno. Cada modelo
incluye su propio imputador de medianas. Ridge incorpora también escalado.

Para los árboles se reserva dentro de 2023–2024 el último tramo de hasta
90 días (20% de la duración si es menor). Se purgan por tiempo las etiquetas
que aún no estarían disponibles al inicio de ese tramo, considerando horizonte
y latencia. El imputador de esta etapa se ajusta solo al subentrenamiento.
La parada temprana utiliza MAE y no realiza divisiones aleatorias. Una vez
elegidas las iteraciones, se reajusta un pipeline nuevo sobre todo train.
El periodo de 2025 no decide las iteraciones; permite comparar los modelos.
2026 no se usa para ajustar, parar, seleccionar ni evaluar en este comando.

Las predicciones se limitan a un mínimo de cero en entrenamiento, evaluación
e inferencia mediante `predict_model`. Se guardan los modelos completos,
incluyendo imputación, escalado cuando corresponde, orden de columnas y
metadatos de entrenamiento:

```text
data/processed/models/
  ridge_24h.joblib
  histgradient_24h.joblib
  xgboost_24h.joblib
reports/modeling/
  validation_metrics.csv
  validation_monthly_metrics.csv
  training_summary.json
  <modelo>_validation.parquet
  mlflow/
    mlflow.sqlite
    artifacts/
```

MLflow utiliza explícitamente SQLite y artefactos locales en `reports/modeling/mlflow/`.
No utiliza un servidor de tracking remoto configurado en el entorno. Con
`--no-mlflow` se guardan igualmente modelos, predicciones y resultados, sin
registrar runs. Las métricas se identifican como `train_*` y `validation_*`.
`training_summary.json` registra protocolo, parámetros, iteraciones,
fronteras temporales y hashes del dataset y manifiesto.

Para predecir con un artefacto existente:

```python
from no2_madrid.modeling.predict import predict_from_artifact

predictions = predict_from_artifact("data/processed/models/xgboost_24h.joblib", X)
```

`X` debe contener las variables ya construidas para cada origen de predicción,
con los nombres del manifiesto. El pipeline guardado aplica su imputación y
mantiene el orden de entrada. Esta comparación inicial no sustituye a una
búsqueda de hiperparámetros con validación temporal progresiva ni a la evaluación
final, una vez fijado el modelo, sobre 2026.

## Selección temporal y evaluación final

```powershell
uv sync --group analysis
.venv/Scripts/python.exe -m no2_madrid.modeling.tune --workers 2
```

Este procedimiento completa la etapa anterior. Compara 36 candidatos: seis
configuraciones de XGBoost y tres de HistGradientBoosting, cada una con cuatro
grupos de variables: aire/calendario (44), más meteorología (61), más tráfico
(63) y todas (80). Es una búsqueda acotada y reproducible, no exhaustiva.

Se utiliza entrenamiento expansivo y cuatro ventanas de validación:

| Ventana | Entrenamiento | Validación |
| --- | --- | --- |
| 2024 H1 | Histórico disponible desde 2023 | Enero–junio 2024 |
| 2024 H2 | Histórico anterior a julio 2024 | Julio–diciembre 2024 |
| 2025 H1 | Histórico anterior a 2025 | Enero–junio 2025 |
| 2025 H2 | Histórico anterior a julio 2025 | Julio–diciembre 2025 |

Las fronteras se aplican por timestamp y fecha del objetivo, incluyendo la
latencia, no por número de filas: las filas elegibles no son equidistantes.
Cada entrenamiento ajusta su imputación y su parada temporal interna sin
consultar la ventana de validación exterior. Todos los candidatos se comparan
sobre las mismas horas fuera de muestra de 2024–2025.

La regla fijada antes de abrir test minimiza MAE agregado por observación.
Entre candidatos a menos del 1% del mejor MAE se elige el de menos variables;
después se desempata por MAE y RMSE. El resultado de cada candidato queda en
caché con la versión del procedimiento, las versiones de las librerías, los
datos de desarrollo y la configuración. Si cambia el algoritmo o los valores
por defecto de los modelos, debe actualizarse `SEARCH_VERSION` para una nueva
búsqueda. Las búsquedas nuevas después de usar el test requieren otra evaluación
independiente, no reutilizar 2026 para elegir de nuevo.

Se reajusta el pipeline seleccionado con desarrollo 2023–2025. Al reunir ambos
periodos se recuperan las filas de la antigua purga de diciembre de 2024 que
tienen objetivo válido: ya no separan dos particiones distintas. Se conserva
la purga con 2026 y se ajustan las iteraciones finales con un tramo interno del
desarrollo. El imputador final aprende exclusivamente de ese desarrollo.

Antes de extraer el test se guarda `frozen_selection.json`, con variables,
parámetros, iteraciones y hashes del artefacto y los datos. Solo ese modelo se
evalúa sobre las filas elegibles de 2026. Se comparan persistencia y referencias
estacionales sin información futura; los casos comunes se presentan por
separado cuando hay nulos en las referencias. Los episodios altos se definen
con el percentil 95 de los objetivos de desarrollo, no con el test.

La evaluación se registra con una identidad del modelo, selección y datos.
Al ejecutar de nuevo con la misma identidad se devuelve el resultado guardado
sin volver a predecir test. Se rechaza otra selección o artefacto sobre esa
evaluación ya registrada. No hay un modo automático de volver a ajustar a partir
del resultado del test. Con `--search-only` se realiza solo la búsqueda y con
`--no-mlflow` se mantienen los artefactos locales sin registrar un run.

```text
data/processed/models/final_24h.joblib
data/processed/tuning/development_<firma>.parquet
reports/modeling/tuning/
  cv_results.csv
  cv_folds.csv
  feature_groups.csv
  search_summary.json
  frozen_selection.json
  test_predictions.parquet
  test_metrics.csv
  test_common_baselines.csv
  test_monthly_metrics.csv
  test_high_no2_metrics.csv
  test_evaluation.json
  final_summary.json
  final_model_report.html
  figures/
  mlflow/
```

El artefacto de esta etapa es `final_24h.joblib`; incluye el pipeline ajustado
y su lista de variables seleccionadas. La tabla de episodios altos y su sesgo
deben revisarse junto al error global. El informe HTML es autónomo y exportable.

### Resultados del modelo distribuido

La evaluación guardada se publica en [artifacts/models/metrics.json](artifacts/models/metrics.json).
Su `identity.model_sha256` coincide con `metadata.json` y con el modelo fijado en
`deployment/artifact.json`. El test comprende objetivos de enero a octubre de 2026;
estas métricas no son una medición del rendimiento posterior al despliegue.

| Evaluación | Casos | MAE XGBoost | MAE persistencia | RMSE XGBoost | RMSE persistencia |
|---|---:|---:|---:|---:|---:|
| Test completo | 7.248 | 7,95 | 9,66 | 11,11 | 14,08 |
| Episodios altos | 157 | 30,64 | 25,11 | 33,25 | 31,59 |

Los errores se expresan en µg/m³. El modelo reduce el MAE global un 17,7 %, pero
**pierde contra persistencia en episodios altos y subestima sus concentraciones**:
el sesgo en ese subconjunto es −30,64 µg/m³. Los episodios se definen mediante
el percentil 95 de desarrollo (61,40 µg/m³), fijado sin usar el test. La mejora
global no permite presentar el modelo como fiable para anticipar picos.
Una mejora futura requiere validación anterior al test y una evaluación nueva
independiente; no se ajustará el modelo para mejorar retrospectivamente 2026.

`scripts/prepare_render.py` exporta ese resumen desde la evaluación existente y
rechaza un hash diferente. No vuelve a inferir ni a evaluar el test.

```python
from no2_madrid.modeling.predict import predict_from_artifact

predictions = predict_from_artifact("data/processed/models/final_24h.joblib", X)
```

## Predicción operativa y seguimiento

Para actualizar las fuentes y emitir un pronóstico con el modelo final:

```powershell
.venv/Scripts/python.exe -m no2_madrid.orchestration.realtime
```

El ciclo descarga aire y meteorología, actualiza las cuatro fuentes locales
con el procesador incremental y construye las variables con `build_features`.
El modelo final de 61 variables requiere aire y meteorología. El trabajo de
tráfico descarga y procesa sus XML cada cinco minutos; sus ausencias no bloquean
la predicción de este modelo.
Con `--no-download` se procesan solo los snapshots locales existentes.

El origen es la hora UTC actual truncada a la hora. Se predice el objetivo
`origen + 24h`, usando observaciones como máximo hasta `origen − 1h`, según
la latencia asumida en entrenamiento. La hora efectiva de emisión también se
guarda: si se ejecuta a los 16 minutos de la hora, el plazo desde la emisión
es algo menor que 24 horas. El objetivo siempre conserva su hora explícita.
No se requiere conocer la etiqueta futura ni que `eligible` sea verdadero:
ese indicador pertenece a la preparación supervisada, no a la inferencia.

Los controles operativos exigen:

- Al menos 169 horas de contexto para el modelo final y un 80% de NO₂ válido
  en ese contexto; los huecos restantes conservan el tratamiento del pipeline.
- NO₂ válido exactamente en la última hora utilizable y cobertura de estaciones
  de al menos el 80%; no se sustituye por una hora antigua para aparentar actualidad.
- Meteorología reciente: como máximo 25% de variables ausentes en la última
  hora y al menos 80% de disponibilidad en el contexto.
- Calendario conocido del instante objetivo y como máximo 10% de predictores
  ausentes. Los nulos permitidos se imputan con el pipeline ya entrenado.

Son reglas operativas iniciales explícitas; no representan una latencia medida
ni nuevos hiperparámetros ajustados sobre el test. Todas las observaciones
posteriores al corte temporal se eliminan antes de construir variables.
Si falla un control, no se escribe un pronóstico; el estado indica el motivo
y los comandos terminan con código 2. Un error de descarga tampoco emite un
pronóstico basado silenciosamente en una actualización fallida.

```text
data/processed/integrated/operational/
  YYYY-MM.parquet
data/processed/predictions/
  forecasts.sqlite
  latest_forecast.json
  latest_cycle.json
reports/monitoring/
  summary.json
  metrics.csv
  monthly_metrics.csv
  matched_predictions.parquet
```

SQLite guarda cada pronóstico con su emisión, origen, objetivo, valor, referencia
de persistencia, SHA256 del modelo, SHA256 de las variables y controles de calidad.
La primera predicción por modelo/origen/horizonte es inmutable. Repetir el comando
dentro de la misma hora devuelve `already_issued` y no duplica ni reemplaza ese
pronóstico, aunque posteriormente se revise una medición de entrada.

Para emitir usando el historial operativo ya preparado, sin descargar ni procesar:

```powershell
.venv/Scripts/python.exe -m no2_madrid.modeling.predict
```

Para conciliar los pronósticos con las observaciones disponibles:

```powershell
.venv/Scripts/python.exe -m no2_madrid.modeling.monitor
```

Cada ciclo completo ejecuta también esa conciliación. Una observación solo se
puntúa después de su hora objetivo y la latencia configurada. Las revisiones de
la fuente actualizan las observaciones y sus errores, nunca el pronóstico emitido;
si la medición se invalida, deja de contribuir a las métricas. Se informa MAE,
RMSE, sesgo y comparación con persistencia, por versión y mes. El estado pasa a
`review` si, con al menos 24 observaciones en los últimos 7 días, el MAE supera
en más del 10% el de persistencia. Con menos datos se indica `insufficient_data`.
El seguimiento es local: no envía alertas externas ni reentrena automáticamente.

Para mantener el proceso periódico activo:

```powershell
.venv/Scripts/python.exe -m no2_madrid.orchestration.scheduler
```

El planificador ejecuta el ciclo completo a los minutos 16, 36 y 56. Utiliza
un ejecutor de una sola tarea para ese ciclo, `max_instances=1` y `coalesce=True`.
La descarga y el procesamiento están ordenados dentro del mismo trabajo; no se
programan como trabajos de aire/meteorología separados que puedan adelantarse
a la integración. El calendario mensual también se procesa tras descargarlo.
El servicio permanece activo mientras ese proceso esté en ejecución; no se
instala un servicio del sistema ni se inicia al arrancar Windows.

Estas predicciones operativas no modifican el modelo congelado ni vuelven a
evaluar el test de 2026. La limitación observada en episodios altos sigue vigente.

## Procesamiento incremental con archivos

Las mediciones continúan en CSV/XML/ZIP originales y Parquet procesados.
No se introduce una base de datos de mediciones. `forecasts.sqlite` conserva
su función existente de registro de pronósticos y observaciones de seguimiento.

```powershell
.venv/Scripts/python.exe -m no2_madrid.processing.incremental
```

La primera ejecución importa las agregaciones existentes y crea índices de
contenido por hora. La indexación inicial de los ZIP de tráfico usa hasta cuatro
procesos; no vuelve a calcular las agregaciones históricas que siguen vigentes.
Los datos desagregados históricos existentes se conservan. Tras el arranque:

- Se omiten archivos con tamaño y fecha de modificación sin cambios. Si cambian,
  se comprueba SHA256 y se comparan huellas por hora; el watermark no excluye
  correcciones antiguas. Un archivo cambiado debe leerse para localizar cambios.
- Aire y meteorología limpian y agregan únicamente las horas cuyo contenido ha
  cambiado. Se conserva el conjunto fijo de estaciones utilizado al entrenar.
- Tráfico mantiene los intervalos de cada sensor y recalcula las horas afectadas,
  primero por sensor y después para Madrid. Una revisión del mismo instante
  reemplaza su snapshot, incluidos los sensores invalidados o retirados.
- Los históricos tienen prioridad sobre los provisionales para cada fuente y
  hora. Una llegada provisional posterior no revierte un histórico ya aplicado.
  Las revisiones posteriores del histórico sí pueden corregirlo o invalidarlo.
- La integración actualiza las horas modificadas y las recién transcurridas.
  Un cambio de calendario afecta sólo a las horas de esa fecha local de Madrid,
  respetando días de 23 o 25 horas. Una fecha retirada queda desconocida.
- Los joins validan claves únicas. Los registros de una hora se reemplazan en
  lugar de añadirse, para evitar duplicados y retirar mediciones eliminadas.
- Un bloqueo del sistema serializa escritores. Las escrituras se publican por
  reemplazo atómico y una cola persistente permite repetir integraciones fallidas.
  Es un mecanismo local recuperable, sin transacciones entre todos los archivos.

```text
data/processed/incremental/
  state.json                   # archivos, watermarks y periodos pendientes
  writer.lock                  # bloqueo entre jobs y procesos
  indexes/                     # huellas por hora y contenido de cada archivo
  air_quality/{hourly,versions,records}/YYYY-MM.parquet
  weather/{hourly,versions,records}/YYYY-MM.parquet
  traffic/{hourly,versions,records,intervals,events}/YYYY-MM.parquet
data/processed/integrated/operational/YYYY-MM.parquet
```

`records` conserva las horas desagregadas incorporadas o corregidas por este
procesador; para el histórico inicial siguen disponibles los archivos originales
`historical_stations.parquet` y `historical_sensors/`. `versions` distingue la
prioridad histórica/provisional y el orden local de recepción. No se presupone
que todos los periodos anteriores al watermark estén completos o validados.

Se reescribe físicamente sólo la partición mensual que contiene cambios;
Parquet no permite modificar una fila dentro del archivo. El calendario es un
archivo diario pequeño y se reemplaza entero al cambiar, aunque sólo se vuelven
a integrar las fechas afectadas. La inferencia lee el contexto reciente de las
particiones necesarias, y el seguimiento sólo lee las horas objetivo archivadas.
Los antiguos Parquet monolíticos siguen disponibles como salidas de preparación
por lotes y no son la salida operativa actualizada automáticamente.

APScheduler ejecuta descarga y procesamiento incremental de tráfico cada cinco
minutos, el ciclo de inferencia a los minutos 16/36/56, la actualización histórica
de tráfico/meteorología/aire a las 02:00/03:00/04:00 y el calendario el día 1 a
las 05:00, hora de Madrid. Los históricos existentes se revalidan mediante HTTP
condicional (ETag/Last-Modified); si el servidor no lo admite, se compara el
contenido descargado. Un 200 con contenido idéntico conserva el archivo local.
El planificador debe mantenerse en ejecución para que estas tareas se automaticen.

## API de consulta con FastAPI

La API sirve las predicciones archivadas y las observaciones reales. El modelo
actual predice **un valor para origen + 24 horas**, no una curva con 24 valores.
Se ha sustituido el repositorio de demostración que devolvía 24 valores fijos
por consultas al registro existente. Las peticiones GET no ejecutan ingestas,
feature engineering ni entrenamientos: APScheduler mantiene esos resultados.

Instalar las dependencias y arrancar desde la raíz del proyecto:

```powershell
uv sync --frozen --group dev --group analysis
.venv/Scripts/python.exe -m uvicorn no2_madrid.api.main:app --host 127.0.0.1 --port 8000 --no-access-log --no-proxy-headers
```

Documentación interactiva: `http://127.0.0.1:8000/docs`. Contrato OpenAPI:
`http://127.0.0.1:8000/openapi.json`. `--reload` puede añadirse para desarrollo;
no se utiliza en producción. La API y APScheduler son procesos independientes:
iniciar varios workers de Uvicorn no duplica el planificador.

| Endpoint GET | Resultado |
|---|---|
| `/health` | Proceso vivo; no depende de que haya datos |
| `/health/ready` | 200 con predicción y observación recientes; 503 si faltan o están desactualizadas |
| `/forecast` o `/forecast/latest` | Última predicción emitida, hora objetivo, versión, calidad e indicador `is_stale` |
| `/forecast/history` | Histórico paginado y filtrable por fecha objetivo |
| `/forecast/{forecast_id}` | Predicción archivada identificada por su SHA256 |
| `/observations/latest` | Última observación válida de NO₂ según el corte de disponibilidad |
| `/observations` | Serie horaria de NO₂, incluidos huecos como `null` |
| `/pipeline/status` | Estado del último ciclo, su antigüedad y periodos actualizados |

Las fechas de `start` y `end` deben incluir zona horaria. El histórico de
predicciones filtra por **hora objetivo**; se ordena de más reciente a más antiguo.
`limit` admite 1–1.000 y `offset` 0–100.000. Las observaciones admiten intervalos
de hasta 31 días; por defecto se consultan las últimas 24 horas hasta el corte
de disponibilidad (ambos extremos incluidos). Los datos posteriores al corte se
excluyen. `hours=24` es el único horizonte aceptado en `/forecast`.

```powershell
Invoke-RestMethod http://127.0.0.1:8000/forecast
Invoke-RestMethod 'http://127.0.0.1:8000/forecast/history?limit=10'
Invoke-RestMethod 'http://127.0.0.1:8000/observations?start=2026-12-05T00:00:00Z&end=2026-12-06T00:00:00Z'
```

La respuesta de pronóstico contiene `prediction` en `ug/m3`, `origin_timestamp`,
`issued_at`, `target_timestamp` en UTC, `target_madrid` con el cambio horario de
Madrid, versión del modelo y calidad de entrada. `is_stale` permite identificar
una predicción antigua sin presentarla como recién emitida. Por defecto, la
antigüedad máxima es 2 horas desde el origen del pronóstico y 3 horas desde la
observación. Estos umbrales son configurables y no modifican el modelo.

```text
src/no2_madrid/api/
  main.py                 # factory FastAPI y lifecycle
  config.py               # Settings y variables de entorno
  dependencies.py         # inyección y autenticación
  exceptions.py
  exception_handlers.py
  middleware.py           # request ID, cabeceras y logging
  routers/                # health, forecast, observations, pipeline
  schemas/                # contratos Pydantic
  services/               # disponibilidad, consultas y validaciones
  repositories/           # SQLite de pronósticos, Parquet y simulados de tests
```

`repositories/memory.py` permite probar mediante `app.dependency_overrides` sin
red, modelo ni datos reales. La configuración de producción usa los repositorios
reales; un registro ausente produce 503 y un registro vacío produce 404. La API
abre SQLite con `mode=ro` y no crea ni modifica pronósticos. Las observaciones
continúan en las particiones Parquet: no se migran a SQLite. Cada partición se
publica de forma atómica; una consulta de varios meses puede coincidir con
actualizaciones de distintas particiones, sin una transacción global entre ellas.

Los errores siguen el formato `code`, `message`, `request_id`; los errores
inesperados no exponen rutas ni trazas al cliente. Las respuestas llevan
`X-Request-ID`, `Cache-Control: no-store` y `X-Content-Type-Options: nosniff`.
El logging de la aplicación registra método, plantilla de ruta, estado y duración;
no registra la clave API ni los valores de la consulta. Se desactiva el access
log de Uvicorn en los comandos suministrados para evitar duplicar esa información.

### Configuración y seguridad de la API

Copiar `.env.example` a `.env` y ajustar las variables `NO2_API_*`.
Las variables del entorno tienen prioridad sobre `.env`. Se pueden configurar
el directorio procesado, hosts permitidos, orígenes CORS, documentación, logging,
latencia de observaciones y umbrales de antigüedad. CORS está desactivado por
defecto; sólo se habilitan los orígenes explícitamente configurados.

Por defecto, `NO2_API_PUBLIC_ACCESS=true`: dashboard, datos y asistente se usan
sin contraseña, aunque quede una antigua `NO2_API_API_KEY` configurada en Render.
Producción sigue rechazando comodines de hosts/CORS. Para una API privada opcional,
establecer `NO2_API_PUBLIC_ACCESS=false` y una clave de al menos 32 caracteres:

```powershell
$env:NO2_API_API_KEY = & .venv/Scripts/python.exe -c 'import secrets; print(secrets.token_urlsafe(32))'
$env:NO2_API_ENVIRONMENT = 'production'
$env:NO2_API_PUBLIC_ACCESS = 'false'
```

Después de iniciar Uvicorn con ese entorno:

```powershell
Invoke-RestMethod http://127.0.0.1:8000/forecast -Headers @{'X-API-Key'=$env:NO2_API_API_KEY}
```

El modo privado utiliza la cabecera `X-API-Key`; el dashboard público no incluye
formulario de acceso. Para acceso remoto, configurar el dominio permitido y un proxy
con HTTPS. Los comandos y Compose suministrados sólo publican el puerto en
localhost. El estado de salud informa de disponibilidad de datos; no acredita
por sí solo que el proceso de APScheduler siga vivo.

### Pruebas y despliegue de la API

```powershell
uv run --no-sync python -W error -m pytest tests/test_api.py -q
uv run --no-sync python -W error -m pytest -q
```

Se incluyen pruebas de contratos, consultas reales de SQLite/Parquet, paginación,
zonas horarias, datos futuros y desactualizados, ausencia/corrupción de datos,
autenticación, errores, middleware, CORS y ocultación de datos privados en logs.
El grupo `dev` instala `httpx2`, utilizado por el TestClient de Starlette instalado.

`Dockerfile` y `compose.yaml` preparan una ejecución con usuario sin privilegios,
reinicio automático, healthcheck, documentación desactivada y acceso público:

```powershell
docker compose up --build -d
docker compose logs -f api
docker compose down
```

El montaje comparte `data/processed` con la pipeline del host. El contenedor
incluye sólo el servicio API: el planificador debe ejecutarse por separado y
actualizar ese directorio. Aunque las consultas usan `mode=ro`, SQLite puede
necesitar crear archivos auxiliares WAL/SHM; el montaje permite esa escritura.
En Linux, `NO2_API_UID`/`NO2_API_GID` deben coincidir con un usuario con permisos
en el directorio compartido. La imagen incluye el manifiesto para descargar la demo de Releases;
Compose utiliza por defecto los datos del volumen local, sin restaurarla. El despliegue
requiere Docker Engine activo; crear los archivos de despliegue no publica un
servicio externo ni configura el arranque automático del planificador.

## Dashboard y asistente Gemini

El apartado **Simular predicción** permite introducir NO₂ medio, temperatura,
velocidad del viento, humedad y presión. Al cargar el formulario, el backend
recupera la referencia archivada más reciente, su modelo y el historial necesario.
Los valores se aplican sólo a la última hora de observación de esa referencia;
el mismo feature engineering reconstruye las entradas y el modelo calcula el
escenario a 24 horas. Los campos vacíos conservan el valor original.

Se muestran la simulación, la base recalculada y su diferencia, con origen y
objetivo explícitos en hora de Madrid. Si la referencia es antigua, el resultado
sigue correspondiendo a esas fechas: no se presenta como pronóstico de hoy.
Al modificar el NO₂ se escalan sus estadísticas de esa hora para mantenerlas
coherentes; el resto del historial y la cobertura no se alteran. No demuestra
causalidad y no guarda un nuevo forecast en el ledger ni cambia la predicción
principal. Gemini sigue explicando la predicción archivada del panel.

API: `GET /simulation/context` carga valores y huellas de referencia;
`POST /simulation/predict` recibe esas huellas y un objeto `values` con los
campos que se quieran modificar. Si la referencia cambia mientras se edita,
devuelve 409 para que se vuelva a cargar el formulario. Los rangos se validan y
se conservan los controles de calidad de inferencia. No descarga fuentes ni
reentrena el modelo al simular.

La [validación local del simulador](docs/evidence/simulation_validation.json)
registra 160 tests correctos, una petición con el modelo real y el envío del
formulario en Chrome en escritorio/móvil. En el ejemplo de referencia, cambiar
NO₂ a 50 µg/m³, temperatura a 10 °C y viento a 3 m/s produjo 43,9 µg/m³ frente
a una base de 29,3 µg/m³, conservando el pronóstico archivado y sus fechas.

Proveedor: **Google Gemini API**. Modelo de referencia: **`gemini-3.1-flash-lite`**,
configurable mediante `GOOGLE_MODEL`. Tarea: generar explicaciones en español
sobre la predicción de NO₂, sus contribuciones SHAP y los horarios históricos.
La implementación utiliza peticiones REST desde el backend.

La interfaz visual está en `http://127.0.0.1:8000/dashboard`; la raíz `/`
redirige a ella y la información técnica de la API queda en `/api`. Utiliza el
mismo proceso de Uvicorn y no necesita Node ni un servidor frontend adicional.
Muestra el pronóstico a 24 horas, la última observación, cobertura de estaciones,
serie observada de 48 horas, contribuciones locales y contexto horario histórico.
El diseño se adapta a escritorio y móvil. Actualizar datos consulta la pipeline;
no dispara descargas ni genera un pronóstico nuevo desde el navegador.

El servidor lee las variables ya utilizadas en `.env`:

```dotenv
AI_PROVIDER=google
GOOGLE_MODEL=gemini-3.1-flash-lite
GOOGLE_API_KEY=tu_clave_privada
```

`GOOGLE_API_KEY` nunca se incluye en HTML, JavaScript o respuestas del panel.
El navegador usa `POST /assistant/analyze` y el servidor llama a Gemini con
un resumen del pronóstico, observación, contribuciones verificadas y perfil
histórico. Se envían esos datos agregados a Google cuando se solicita un análisis;
no se envían credenciales ni archivos completos. Se admite también `GEMINI_API_KEY`.
No se pide una clave al visitante del panel. `GOOGLE_API_KEY` permanece en el
servidor. Compose pasa las variables del proveedor al contenedor.

El asistente se ejecuta al pulsar **Analizar con Gemini** o una pregunta sugerida.
Devuelve explicación, contexto de horarios y limitaciones en JSON validado.
El contexto temporal se expresa en hora de Madrid. Usa caché en memoria de
15 minutos por proveedor/modelo/evidencia/pregunta y admite un análisis simultáneo
por proceso. El cliente implementa `AssistantClient`, inyectable en FastAPI.
Para HTTP 429/500/502/503/504 realiza hasta dos reintentos con espera exponencial;
`NO2_API_GEMINI_MAX_RETRIES=0` los desactiva. Respeta `Retry-After` numérico hasta
10 segundos; esperas mayores producen indisponibilidad. No repite timeouts ni
respuestas inválidas. Los reintentos pueden generar consumo adicional.
Si falta la clave, se agotan los intentos o falla Google, devuelve 503 y el resto
del panel continúa disponible. `AI_PROVIDER=mock` permite probar el mismo contrato
sin claves ni red: devuelve una respuesta fija marcada como simulación y el panel
la identifica como mock. No hay un cambio automático a mock ante fallos reales.
La caché y el bloqueo son locales a cada worker; no constituyen una cuota global.

### Explicación fiel de cada pronóstico

En cada emisión XGBoost se calculan contribuciones locales TreeSHAP a partir del
mismo vector de entrada, después de la imputación entrenada. Se comprueba que
el valor base más las contribuciones reconstruye la salida del modelo. El resultado
se conserva en `data/processed/predictions/explanations/{forecast_id}.json`,
vinculado al SHA256 de entrada y versión del modelo. No se modifica el modelo.
Está disponible en `GET /forecast/{forecast_id}/explanation` y en el panel.
Las contribuciones describen esa predicción, no importancia global ni causalidad.

Una revisión posterior no sustituye la explicación de una primera predicción
inmutable. Un pronóstico antiguo sin explicación verificable muestra ese estado;
Gemini recibe expresamente que no puede atribuir factores. La explicación es
auxiliar: si falla su cálculo, el pronóstico ya emitido sigue registrado.

### Alcance de las sugerencias horarias

El modelo predice **un único instante a 24 horas**. No ofrece una curva de las
24 horas siguientes y el asistente no puede identificar la mejor hora futura.
El panel separa ese pronóstico del perfil histórico: compara medianas por hora
de Madrid durante los últimos 28 días locales, con al menos tres días válidos
por hora y cobertura de estaciones de al menos el 80%. Muestra hasta tres horas
entre las 08:00 y las 22:00 con menor mediana e indica los días disponibles.
Es una orientación descriptiva histórica, sin ajuste por meteorología futura,
no una garantía de calidad del aire ni una recomendación sanitaria personalizada.

Las pruebas específicas están en `tests/test_dashboard.py`: verifican contratos,
protección de claves, zonas horarias, caché y fallos de Gemini con llamadas
simuladas, horarios con datos suficientes y coherencia de las contribuciones.

## Fuentes, motivación y atribución

Las observaciones utilizadas proceden del **Ayuntamiento de Madrid, Portal de
Datos Abiertos**. El NO₂ aporta la variable objetivo; meteorología, tráfico y
calendario aportan variables candidatas cuya utilidad se evalúa temporalmente,
sin suponer relaciones causales. La selección final utiliza aire, meteorología
y calendario; el tráfico sigue disponible en el dataset integrado.

| Fuente | Conjunto municipal y uso actual |
|---|---|
| Calidad del aire | [Histórico horario](https://datos.madrid.es/api/3/action/package_show?id=201200-0-calidad-aire-horario), magnitud NO₂ y medias entre estaciones |
| Aire en tiempo real | [Mediciones acumuladas](https://datos.madrid.es/api/3/action/package_show?id=300755-0-calidad-aire-tiempo-real-acumula) para el ciclo incremental |
| Meteorología | [Datos horarios](https://datos.madrid.es/api/3/action/package_show?id=300352-0-meteorologicos-horarios), incluidas las componentes de dirección del viento |
| Tráfico | [Histórico de puntos de medida](https://datos.madrid.es/api/3/action/package_show?id=208627-0-transporte-ptomedida-historico), agregación por sensor y posteriormente para Madrid |
| Calendario | [Calendario laboral de Madrid](https://datos.madrid.es/api/3/action/package_show?id=300082-0-calendario_laboral), unido mediante la fecha local |

Las fichas oficiales de las fuentes utilizadas declaran **CC BY 4.0**, comprobado
el 9-12-2026. Atribución: Ayuntamiento de Madrid. En este proyecto se limpian,
validan, transforman y agregan los datos; no implica respaldo del Ayuntamiento.
Las [licencias de las fuentes y condiciones de atribución](docs/LICENCIAS_DATOS.md)
incluyen los enlaces oficiales, las modificaciones y un texto de atribución.
Estas condiciones no establecen la licencia del código del repositorio.

Los sensores disponibles pueden cambiar: su recuento no equivale a una red
constante ni a la cantidad total de circulación. Las intensidades conservan su
unidad de vehículos/hora; no se convierten en totales de vehículos y el número
de muestras no se interpreta como una duración. El XML usado no proporciona
la velocidad media, por lo que queda fuera del esquema operativo.

La cobertura de NO₂, los huecos y las mediciones invalidadas se conservan para
controles de calidad. La imputación de entradas corresponde al pipeline del
modelo, ajustado con entrenamiento; la etiqueta ausente no se imputa. La
latencia de una hora utilizada es una hipótesis operativa de entrenamiento,
no una garantía de publicación del Ayuntamiento.

## Mejoras futuras: horizontes diarios y mensuales

Las siguientes ampliaciones están planteadas como trabajo futuro:

- Una curva con predicciones para cada una de las próximas 24 horas.
- Pronósticos diarios para los próximos 7 o 30 días.
- Predicción de una media mensual de NO₂.
- Intervalos de predicción con cobertura comprobada sobre datos reservados.

Estos objetivos requieren redefinir etiquetas y entradas, entrenar para cada
horizonte y resolver la disponibilidad futura de meteorología o tráfico. Su
evaluación debe respetar el orden temporal, comparar con referencias sencillas
y reportar errores por horizonte. Una nueva selección necesita una evaluación
independiente; no debe reutilizarse el test de 2026 ya consultado para elegir
otra configuración.

El modelo operativo actual mantiene un único objetivo horario a 24 horas.
Gemini no genera esa curva futura ni convierte este modelo en un predictor
diario o mensual.
