# Despliegue de API y dashboard en Render

El servicio incluye API, dashboard y Gemini con una instantánea fija. El código
de actualización incremental y consulta de un canal remoto está preparado, pero
**no está activado**: no hay publicación horaria ni creación automática de ramas.
Ver [implementación y estado](ACTUALIZACION_AUTOMATICA.md).

## Archivos que deben estar en GitHub

- `render.yaml`, `Dockerfile` y código actualizado.
- `deployment/artifact.json`: versión fija, ID del asset, tamaño y SHA256.
- `deployment/channel.json`: canal público de actualizaciones y modelo autorizado.
- `artifacts/`: metadatos y checksums, sin binarios.

No subir `data/processed/`, `data/raw/`, `.env`, `.joblib` ni el ZIP. El modelo y
los datos están en [la release demo-v1.0.0](https://github.com/jiehao-xu/no2_madrid/releases/tag/demo-v1.0.0).
La imagen sólo lleva el manifiesto; descarga el paquete al arrancar y comprueba
su integridad antes de extraerlo. No utiliza una referencia variable como `latest`.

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
| `NO2_API_ARTIFACT_MANIFEST` | `/app/deployment/artifact.json` |
| `NO2_API_UPDATE_CHANNEL` | No configurar: canal remoto desactivado por decisión del autor |
| `NO2_API_DEPLOYMENT_MODE` | `snapshot` |
| `AI_PROVIDER` | `google` |
| `GOOGLE_MODEL` | `gemini-3.1-flash-lite`, o el modelo configurado por el autor |
| `GOOGLE_API_KEY` | Clave privada de Google |
| `OMP_NUM_THREADS` | `1` |
| `OPENBLAS_NUM_THREADS` | `1` |

No añadir un `PORT` fijo: el arranque utiliza el que suministra Render. El dominio
de Render se acepta automáticamente sin incluir un hostname ficticio en el JSON.
Las claves de acceso a la API y de Google son distintas.

**Migrar un servicio existente:** eliminar `NO2_API_BOOTSTRAP_BUNDLE` de
Environment y añadir `NO2_API_ARTIFACT_MANIFEST` con el valor anterior antes
del siguiente despliegue. Ambas variables a la vez producen un error explícito.
El repositorio es público: no hace falta `GITHUB_ARTIFACT_TOKEN`.
Sin token, la descarga utiliza directamente la URL pública de la release, sin
consumir la cuota REST de GitHub por IP. Si existe un token antiguo en Render,
eliminarlo para usar esta ruta pública. Con token se utiliza la API de assets
para mantener soporte de repositorios privados.
Si vuelve a ser privado, añadir ese secreto con un token limitado a este
repositorio y permiso **Contents: read**. La autorización del clon de Render
no sirve automáticamente para descargar assets en tiempo de ejecución.

## Datos y reinicios

Al arrancar con el directorio de datos vacío:

1. Se descarga el asset fijado y se comprueba su tamaño, SHA256 y manifiesto interno.
2. Se importa a `/app/data/processed` si el directorio está vacío.
3. Si ya hay datos, se omite la descarga y se conservan; no se sobrescribe una pipeline existente.
4. La API lee los pronósticos y Parquet restaurados.

En un servicio con almacenamiento efímero, la instantánea se restaura otra vez
tras perderse los archivos. No se conserva el historial creado después del arranque.
Actualizar el panel vuelve a consultar el backend; no inicia ingesta. El workflow
preparado sólo admite ejecución manual y no publica. Render conserva la semilla fija.
Para renovar manualmente la instantánea fija de respaldo
hay que preparar y publicar una versión nueva, subir su manifiesto y volver a desplegar:

```bash
uv run --no-sync python scripts/prepare_render.py
uv run --no-sync python scripts/publish_artifacts.py --tag demo-v1.0.1
```

El comando publica usando la sesión de Git o `GH_TOKEN` con Contents:write.
No reutilizar un tag ya publicado para contenido diferente. El manifiesto sólo
cambia tras verificar la descarga. Para volver a una versión anterior, restaurar
su `deployment/artifact.json` y desplegar en un directorio vacío.
No se ejecuta entrenamiento en el arranque. Un error de descarga/checksum
detiene el arranque; no se inventan predicciones ni se ignora la integridad.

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

La migración a Releases se validó el 8-12-2026 en
[evidence/releases_validation.json](evidence/releases_validation.json): 127 tests
correctos, descarga pública sin token y arranque real con autenticación y smoke
HTTP de API/dashboard. No se repitió la construcción Docker porque el daemon
no estaba disponible; el workflow actualizado la comprueba al subir los cambios.
Esta evidencia no acredita un despliegue remoto en Render.

La validación local del 7-12-2026 se conserva en
[evidence/render_validation.json](evidence/render_validation.json): 118 pruebas
automatizadas y arranque real en Docker con puerto 10000, límite de 512 MB y
0,1 CPU, sin montar datos del host. Se comprobó restauración, autenticación,
hostname y coincidencia de resultados del dashboard y backend. El consumo
observado tras las consultas fue aproximadamente 111 MiB; no es una garantía
del máximo de memoria bajo cualquier carga. Esta prueba no se presenta como
un despliegue ya realizado en la cuenta de Render. Corresponde a la versión
anterior, que copiaba el paquete dentro de la imagen.

- Render: [puerto del servicio web](https://render.com/docs/web-services#port-binding).
- Render: [referencia de Blueprint](https://render.com/docs/blueprint-spec).
- Render: [variables automáticas](https://render.com/docs/environment-variables).
- Render: [limitaciones del plan gratuito](https://render.com/docs/free).
- GitHub: [descarga de assets y permiso Contents:read](https://docs.github.com/en/rest/releases/assets).
