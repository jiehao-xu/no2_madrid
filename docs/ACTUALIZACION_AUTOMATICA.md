# Actualizacion automatica: implementacion preparada y desactivada

Validación local del 8-12-2026: **140 tests correctos**, un ciclo con fuentes reales
que emitió una predicción y recuperación del checkpoint en otra ruta con **0 horas
reprocesadas** al repetir las mismas entradas. La evidencia está en
[cloud_local_validation.json](evidence/cloud_local_validation.json).

Por decision del autor, esta entrega conserva la implementacion local y **no
activa la publicacion continua** de paquetes en el repositorio publico.
No se ha creado una rama operational-data ni publicado una release operativa.

## Estado efectivo

- Render restaura la instantanea fija de `deployment/artifact.json`.
- `NO2_API_UPDATE_CHANNEL` no esta configurada por defecto y el arranque no la activa.
- El workflow `update-data.yml` solo tiene `workflow_dispatch`: no tiene horario ni
  evento push, usa `contents: read` y ejecuta el ciclo **sin --publish**.
- Subir estos cambios no inicia una publicacion horaria ni crea ramas.
- La pipeline local se puede automatizar con el APScheduler existente:

```bash
uv run --no-sync python -m no2_madrid.orchestration.scheduler
```

Ese proceso requiere que el ordenador este encendido. Actualiza la API local que
lee su mismo directorio; no envia sus resultados al servicio de Render.

## Flujo implementado

```text
Recuperar paquete y checkpoint
  -> descargar datos municipales disponibles
  -> comparar huellas y procesar las horas nuevas/corregidas
  -> construir features causales y emitir NO2 a 24 h
  -> conservar predicciones inmutables y conciliar observaciones
  -> generar ZIP verificado, sin publicar por defecto
```

`scripts/update_cloud.py` requiere un checkout sin `data/processed` y rechaza
modificar la pipeline local existente. En un checkout aislado, el modo por
omision descarga/procesa y escribe resultados en `reports/cloud/`.
El calendario se revalida y se descarga aire, meteorologia y trafico.
Una caida exclusiva de trafico no bloquea el modelo congelado, que no lo utiliza.

El checkpoint transporta 28 dias de agregaciones, registros desagregados
disponibles, versiones por hora, watermarks JSON e indices de los snapshots.
Los nombres de snapshots son estables y las rutas se adaptan al runner nuevo,
conservando las huellas SHA256 para comparar incluso horas retiradas.
El ledger completo mantiene el primer pronostico de cada modelo/origen/horizonte.
Las explicaciones detalladas se limitan a la ventana del paquete.
No se reentrena ni se vuelve a procesar todo el historico.
La revalidacion amplia de historicos sigue siendo una tarea de mantenimiento;
el ciclo preparado recupera datos en tiempo real y conserva prioridades validadas.

## Canal remoto opcional

El codigo incluye un publicador **explicito** (`--publish`) que puede crear una
release fija y avanzar una rama con un unico `artifact.json`. Esa opcion **no se
utiliza** en el workflow entregado y no debe activarse sin decidir antes donde
se quieren publicar los datos/modelo y con que permisos.

El lector de Render tambien esta implementado, pero permanece desactivado:
`deployment/channel.json` describe la futura referencia publica y la huella del
modelo autorizado. Si en el futuro se configura `NO2_API_UPDATE_CHANNEL`, consultara
esa referencia cada cinco minutos mientras el servicio este activo.
No utiliza la API REST para leer el canal ni descargar paquetes publicos.

Descarga cada paquete a otro directorio, verifica SHA256 externo e interno y la
huella real del modelo congelado. Cada peticion captura una generacion completa,
evitando mezclar predicciones, observaciones y explicaciones entre versiones.
Si la descarga falla, el paquete esta corrupto, cambia el modelo o retrocede la
fecha, conserva la generacion anterior y mantiene los avisos de antiguedad.
Las generaciones retiradas conservan una hora de margen antes de su limpieza.

La pesta?a visible reconsulta el backend cada cinco minutos, sin llamar a Gemini
automaticamente. Reconsultar el backend no genera datos nuevos por si mismo.

## Si se decide activar en el futuro

Habra que autorizar el destino de publicacion, dar `contents: write` al job,
utilizar `--publish`, configurar un horario (por ejemplo minuto 23 de cada hora
UTC) y activar el canal en Render. No basta con subir estos archivos.

GitHub puede retrasar o descartar ejecuciones programadas bajo carga; la latencia
tambien incluye la publicacion, caches HTTP, consulta del canal y consulta del
navegador. Render Free puede dormir y reactivarse al abrir la URL. Un monitor
que mantenga despierta la API no sustituye al proceso que genera los datos.

Referencias: [horarios de Actions](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule),
[GITHUB_TOKEN](https://docs.github.com/en/actions/tutorials/authenticate-with-github_token),
[Render Free](https://render.com/docs/free).
