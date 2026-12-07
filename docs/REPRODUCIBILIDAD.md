# Reproducción desde un clon limpio

## 1. Código y dependencias

Usar la misma revisión de este repositorio que figure en la entrega. Los cambios
locales sin commit/push no estarán presentes en un clon del remoto.

```powershell
git clone https://github.com/jiehao-xu/no2_madrid.git
cd no2_madrid
uv sync --frozen --group analysis --group dev
uv run --no-sync python -W error scripts/run_checks.py
```

Python 3.13 y uv 0.12.9 son las versiones usadas por la CI. Los tests no necesitan
los datos completos, claves de Google ni acceso al test real de 2026.

## 2. Datos y modelo para la demo real

`data/raw/`, `data/processed/` y `.env` se excluyen deliberadamente de Git.
El modelo final y una instantánea de demo sí están disponibles en `artifacts/`.
Para usarlos localmente hay que importar el paquete a un directorio procesado
vacío; Render puede hacerlo automáticamente. Hay dos caminos explícitos.

### A. Instantánea operativa para la demo

En el equipo con la pipeline real preparada:

```powershell
uv run --no-sync python -m no2_madrid.delivery.bundle export --output reports/delivery/demo_bundle.zip
```

Se generan el ZIP y `demo_bundle.zip.sha256`. El ZIP contiene un subconjunto
reciente de 28 días, calendario, modelo congelado, pronósticos archivados,
explicaciones disponibles y estado incremental portable. Se conservan las fechas
originales. No incluye `.env`, claves, informes de navegador ni archivos brutos.

El paquete generado en `reports/` puede adjuntarse, con su checksum, a una release
o al canal de entrega del curso. Para Render se incluye una copia versionable en
`artifacts/render/`; se actualiza con `python scripts/prepare_render.py`.

En un clon con `data/processed` vacío:

```powershell
# Comparar con el SHA256 recibido por un canal de confianza.
Get-FileHash artifacts/render/demo_bundle.zip -Algorithm SHA256
uv run --no-sync python -m no2_madrid.delivery.bundle import --input artifacts/render/demo_bundle.zip
```

El importador rechaza rutas fuera del destino, miembros duplicados, exceso de
tamaño, checksums incorrectos y un destino no vacío. No sobrescribe la pipeline
existente. El manifiesto declara el modelo, periodo y procedencia de la instantánea.
Usar sólo paquetes de confianza: `joblib` puede ejecutar código al cargar un
modelo; un checksum verifica integridad, no demuestra por sí solo quién lo creó.

Esta instantánea sirve para consultar y reproducir inferencia, **no para entrenar**,
repetir la evaluación de 2026 o simular que los datos históricos son actuales.
Al pasar el tiempo, `is_stale` o `/health/ready` deben reflejar su antigüedad.

### B. Reconstrucción del histórico completo

Seguir los comandos de ingesta, procesamiento, integración, features y entrenamiento
del [README](../README.md). Este camino requiere acceso a Internet, espacio para
los ZIP de tráfico y tiempo de procesamiento. No se descarga automáticamente todo
el histórico al arrancar la API.

Fuentes originales del Ayuntamiento de Madrid, identificadas por el mismo
metadato que utilizan los módulos de ingesta:

- [Calidad del aire histórica](https://datos.madrid.es/api/3/action/package_show?id=201200-0-calidad-aire-horario).
- [Meteorología histórica](https://datos.madrid.es/api/3/action/package_show?id=300352-0-meteorologicos-horarios).
- [Tráfico histórico](https://datos.madrid.es/api/3/action/package_show?id=208627-0-transporte-ptomedida-historico).
- [Calendario laboral](https://datos.madrid.es/api/3/action/package_show?id=300082-0-calendario_laboral).

Los datos se atribuyen al Ayuntamiento de Madrid. Consultar las condiciones de
reutilización del portal antes de redistribuir un paquete fuera de la entrega.

El entrenamiento inicial se ejecuta con `no2_madrid.modeling.train`. El proceso
de selección final y evaluación protegida se documenta por separado en el README:
no se debe borrar su registro para repetir el test ni reajustar el modelo final
para una demo. El artefacto operativo se llama `models/final_24h.joblib`.

## 3. API y dashboard local

```powershell
uv run --no-sync python -m uvicorn no2_madrid.api.main:app --host 127.0.0.1 --port 8000 --no-access-log --no-proxy-headers
```

Abrir `http://127.0.0.1:8000/`. El frontend y el backend se sirven desde el mismo
proceso. En otra terminal:

```powershell
uv run --no-sync python scripts/smoke_api.py --expect-data
```

La prueba compara `forecast_id` y valor de `/forecast` con `/dashboard/data`,
comprueba observaciones reales y verifica que el JavaScript consulta ese endpoint.
Es una prueba HTTP reproducible, además de las capturas visuales.

Para actualizar desde las fuentes actuales con el modelo ya instalado:

```powershell
uv run --no-sync python -m no2_madrid.orchestration.realtime
```

Para mantener la actualización automática hay que ejecutar APScheduler como
proceso independiente. Arrancar la API no inicia el planificador.

## 4. Contenedor

Crear `.env` desde `.env.example` si no existe; configurar una clave de acceso
`NO2_API_API_KEY` aleatoria de al menos 32 caracteres. Para Gemini, configurar
también `GOOGLE_API_KEY` y `GOOGLE_MODEL`. Las dos claves son distintas.

```powershell
docker compose up --build -d
docker compose ps
```

`/health` debe devolver 200 incluso sin datos. Con un volumen vacío, `/forecast`
devuelve 503 y el panel indica que faltan datos: eso no equivale a una demo con
modelo real. Importar primero el paquete o reconstruir los datos.

El smoke autenticado lee la clave desde el entorno, no desde argumentos:

```powershell
# Introducir la clave sin incluirla en comandos que se guarden en el historial.
$secret = Read-Host 'Clave de acceso de la API' -AsSecureString
$env:NO2_API_API_KEY = [System.Net.NetworkCredential]::new('', $secret).Password
uv run --no-sync python scripts/smoke_api.py --expect-data
```

La API abre el registro en lectura; el volumen permite los archivos auxiliares
WAL/SHM de SQLite. En Linux, UID/GID del contenedor deben tener permisos sobre
el directorio compartido. La imagen incluye la instantánea de demo, pero nunca
las claves ni el histórico completo. Ver [Render](RENDER.md) para restaurarla al
arrancar mediante `NO2_API_BOOTSTRAP_BUNDLE`.

## 5. CI y evidencias

El workflow [ci.yml](../.github/workflows/ci.yml) ejecuta tests en Linux y Windows,
construye el wheel y la imagen, y comprueba por HTTP el contenedor tanto vacío
como con la instantánea real incluida para Render, sin claves de Google.
Guarda artefactos de resultados durante 30 días.
Se activa con push, pull request o `workflow_dispatch` una vez publicado.

La prueba de contenedor sin datos comprueba arranque y estados de ausencia;
la demo con datos reales se acredita con el smoke `--expect-data` y el paquete.
No deben confundirse ambas evidencias.

Antes de entregar, abrir la ejecución correspondiente al commit entregado en
[GitHub Actions](https://github.com/jiehao-xu/no2_madrid/actions/workflows/ci.yml)
y conservar su URL o descargar sus artefactos. Un workflow preparado localmente
no demuestra por sí solo una ejecución remota verde.
