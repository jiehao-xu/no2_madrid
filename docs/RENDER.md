# Despliegue de API y dashboard en Render

El servicio preparado es una **demo con instantánea real**, no una pipeline de
ingesta continua. Incluye la API, dashboard, modelo y resultados archivados.
El panel lo indica y conserva los controles de antigüedad de las observaciones
y predicciones. La persistencia y el proceso de APScheduler requieren una
arquitectura adicional si se quieren actualizaciones automáticas en la nube.

## Archivos que deben estar en GitHub

- `render.yaml`, `Dockerfile` y código actualizado.
- `artifacts/models/`: modelo congelado, metadatos y checksum.
- `artifacts/render/`: paquete de datos/modelo, checksum y manifiesto.

No hace falta subir `data/processed/`, `data/raw/` ni `.env`. El modelo es pequeño
y se versiona en Git sin requerir Git LFS. Los artefactos se regeneran con
`python scripts/prepare_render.py` tras actualizar la pipeline local.

## Opción 1: Blueprint

1. Subir los cambios a la rama de entrega de GitHub.
2. En Render: **New → Blueprint**, conectar el mismo repositorio y seleccionar
   la rama con `render.yaml`.
3. Revisar el servicio `no2-madrid` y su plan antes de confirmar.
4. Introducir `GOOGLE_API_KEY` cuando Render lo solicite; no guardarla en Git.
5. Render genera `NO2_API_API_KEY`. Guardarla desde **Environment** para acceder
   a los datos del dashboard mediante el botón **Acceso**.
6. Abrir la URL real asignada por Render una vez finalice el despliegue.

El nombre declarado es una propuesta: la URL definitiva la asigna Render.
El código añade el hostname de `RENDER_EXTERNAL_HOSTNAME` a los hosts permitidos;
no hace falta abrir el acceso a todos los dominios. Un dominio personalizado debe
añadirse explícitamente a `NO2_API_ALLOWED_HOSTS`.

## Opción 2: formulario Web Service ya abierto

Si ya estás creando el servicio manualmente, `render.yaml` no rellena ese
formulario de manera retroactiva. Configurar:

| Campo | Valor |
|---|---|
| Runtime / Language | Docker |
| Branch | Rama donde se han subido estos cambios |
| Root Directory | Vacío |
| Dockerfile Path | `./Dockerfile` |
| Docker Command | Vacío, utilizar el CMD de la imagen |
| Health Check Path | `/health` |
| Compute | Free para esta demo, con sus limitaciones |

El contenedor ejecuta `python -m no2_madrid.delivery.serve`: valida configuración,
restaura la instantánea si el directorio está vacío y arranca Uvicorn en
`0.0.0.0:$PORT`. Usa un solo worker. No sustituir el comando por un Uvicorn directo,
porque se omitiría la restauración de los datos.

Variables del formulario:

| Variable | Valor |
|---|---|
| `NO2_API_ENVIRONMENT` | `production` |
| `NO2_API_API_KEY` | Generar una clave de al menos 32 caracteres |
| `NO2_API_DOCS_ENABLED` | `false` |
| `NO2_API_ALLOWED_HOSTS` | `["localhost","127.0.0.1"]` |
| `NO2_API_PROCESSED_DIR` | `/app/data/processed` |
| `NO2_API_BOOTSTRAP_BUNDLE` | `/app/artifacts/render/demo_bundle.zip` |
| `NO2_API_DEPLOYMENT_MODE` | `snapshot` |
| `AI_PROVIDER` | `google` |
| `GOOGLE_MODEL` | `gemini-3.1-flash-lite`, o el modelo configurado por el autor |
| `GOOGLE_API_KEY` | Clave privada de Google |
| `OMP_NUM_THREADS` | `1` |
| `OPENBLAS_NUM_THREADS` | `1` |

No añadir un `PORT` fijo: el arranque utiliza el que suministra Render. El dominio
de Render se acepta automáticamente sin incluir un hostname ficticio en el JSON.
Las claves de acceso a la API y de Google son distintas.

## Datos y reinicios

Render recibe el paquete porque está en Git y se copia a la imagen. Al arrancar:

1. Se comprueba el SHA256 del ZIP y el manifiesto de sus archivos.
2. Se importa a `/app/data/processed` si el directorio está vacío.
3. Si ya hay datos, se conservan; no se sobrescribe una pipeline existente.
4. La API lee los pronósticos y Parquet restaurados.

En un servicio con almacenamiento efímero, la instantánea se restaura otra vez
tras perderse los archivos. No se conserva el historial creado después del arranque.
Actualizar el panel sólo vuelve a consultar el backend. Para renovar la instantánea
hay que regenerar los artefactos, subirlos y volver a desplegar.

`/health` devuelve 200 cuando la API está viva; `/health/ready` puede devolver
503 si las fechas de la instantánea son antiguas. No se alteran las fechas ni
se relajan artificialmente los controles para aparentar datos actuales.

## Verificación

```bash
# Primero arrancar la API/imagen o usar la URL real que indique Render.
read -rs -p 'Clave de acceso a la API: ' NO2_API_API_KEY
export NO2_API_API_KEY
printf '\n'
./.venv/Scripts/python.exe scripts/smoke_api.py \
  --base-url https://TU-SERVICIO.onrender.com --expect-data
```

La prueba verifica HTML/JS y acuerdo entre `/dashboard/data` y `/forecast`.
No hace llamadas de pago a Gemini. La clave no se pasa como argumento ni se imprime.
Si ya han pasado más de 48 horas desde las últimas observaciones, actualizar la
instantánea antes de una demo: el smoke exige observaciones recientes para la gráfica.
Para verificar deliberadamente un archivo antiguo en CI, añadir
`--allow-archived-snapshot`: se consultan sus fechas archivadas sin hacer pasar
la instantánea por una fuente actualizada.

En la interfaz, introducir la clave con **Acceso** y pulsar **Analizar con Gemini**
para comprobar el proveedor real. `/docs` está desactivado en la configuración
de producción suministrada; el dashboard sigue disponible en `/`.

## Referencias de configuración

La validación local del 7-12-2026 se conserva en
[evidence/render_validation.json](evidence/render_validation.json): 118 pruebas
automatizadas y arranque real en Docker con puerto 10000, límite de 512 MB y
0,1 CPU, sin montar datos del host. Se comprobó restauración, autenticación,
hostname y coincidencia de resultados del dashboard y backend. El consumo
observado tras las consultas fue aproximadamente 111 MiB; no es una garantía
del máximo de memoria bajo cualquier carga. Esta prueba no se presenta como
un despliegue ya realizado en la cuenta de Render.

- Render: [puerto del servicio web](https://render.com/docs/web-services#port-binding).
- Render: [referencia de Blueprint](https://render.com/docs/blueprint-spec).
- Render: [variables automáticas](https://render.com/docs/environment-variables).
- Render: [limitaciones del plan gratuito](https://render.com/docs/free).
