# Evidencias de la entrega

La evidencia resumida y sin secretos que puede subirse a Git se conserva en
[evidence/local_validation.json](evidence/local_validation.json). Los logs
completos, paquetes y capturas siguen en `reports/`, excluidos de Git.

## Comprobaciones realizadas el 6 de diciembre de 2026

| Comprobación | Resultado observado |
|---|---|
| Suite Windows, Python 3.13.15 | 109 tests, 0 fallos, 0 errores, 0 omitidos |
| Suite Linux en Docker, Python 3.13.18 | 109 tests, 0 fallos, 0 errores, 0 omitidos |
| Construcción de imagen Linux de API y dashboard | Correcta; incluye dependencia OpenMP de XGBoost |
| Contenedor sin datos privados | `/health` 200; `/health/ready` y `/forecast` 503; dashboard disponible |
| Contenedor con instantánea real importada | Consultas correctas; `/dashboard/data` y `/forecast` coinciden |
| Inferencia del modelo real en Linux | Mismo hash de entrada y misma predicción archivada: 40.528350830078125 µg/m³, 61 predictores |
| Exportación e importación en directorio limpio | 672 horas, 30 columnas; modelo congelado intacto |
| Wheel | Incluye HTML, CSS, JS y herramienta de empaquetado |

El número de tests corresponde a esta validación, no es un resultado fijo que
deba copiarse a futuras entregas. Reejecutar los comandos y conservar la evidencia
del código que finalmente se entregue.

## Qué demuestra la integración del dashboard

`scripts/smoke_api.py --expect-data` realiza peticiones HTTP al servicio arrancado:

1. Obtiene el HTML y JavaScript servido por la aplicación.
2. Verifica que el frontend consulta `/dashboard/data`.
3. Consulta ese endpoint y `/forecast` por separado.
4. Compara el identificador de pronóstico y su valor numérico.
5. Comprueba que existen observaciones reales para la gráfica.

No se basa sólo en una captura estática. Además, durante el desarrollo se probó
el dashboard en Chrome de escritorio y móvil, incluida una llamada real de Gemini.
La evidencia de tests/contendores de esta entrega no hace llamadas de pago a Google.

## CI remota frente a validación local

El workflow de GitHub Actions está preparado en `.github/workflows/ci.yml`.
Las comprobaciones de esta página se ejecutaron **localmente en Windows y Docker**.
El historial local ya contiene commits posteriores a esa validación. La ejecución
remota del commit de entrega debe verificarse en
[GitHub Actions](https://github.com/jiehao-xu/no2_madrid/actions/workflows/ci.yml);
esta página no acredita un check remoto verde. Los recuentos anteriores describen
la validación del 6 de diciembre, no el estado de cada revisión posterior.

Para cerrar ese punto de la rúbrica:

1. Revisar y subir al mismo repositorio el código, tests, workflow y documentación.
2. Esperar los jobs Linux/Windows y contenedor del commit entregado.
3. Guardar la URL real de la ejecución y sus artefactos.
4. Adjuntar el paquete real de demo y su SHA256 al canal de entrega o release.

Las revisiones locales aún no publicadas se identifican con un hash del contenido
del código en el JSON de evidencia. El commit base no se presenta como si ya
contuviera esas modificaciones.

## Métricas que acompañan al modelo

[../artifacts/models/metrics.json](../artifacts/models/metrics.json) publica la
evaluación guardada del modelo de despliegue, identificado por SHA256. Incluye
las comparaciones globales y de episodios altos: el MAE global es 7,95 frente
a 9,66 de persistencia, pero en episodios altos es 30,64 frente a 25,11 µg/m³.
La publicación del resumen no ejecuta inferencia ni vuelve a evaluar el test.

La llamada real de Gemini está descrita en `docs/USO_IA.md`; los archivos locales
`reports/gemini_validation.json` y `reports/gemini_dashboard_answer.txt` son
evidencia de desarrollo excluida de Git. Las pruebas nuevas de contrato, mock y
reintentos no se presentan como llamadas reales al proveedor.

El historial local comienza el 3 de diciembre de 2026. No acredita trabajo previo
ni continuidad con entregas anteriores. Las correcciones actuales se entregan
con mensajes fieles y fechas reales, sin reconstruir un historial retrospectivo.

## Revisión del 8 de diciembre de 2026

La suite Windows con Python 3.13.15 pasó **149 pruebas, sin fallos, errores ni
omisiones**, mediante `python -W error scripts/run_checks.py`. Incluye contrato
del cliente de IA, mock explícito, errores permanentes, reintentos transitorios,
límites de espera y correspondencia entre métricas y modelo distribuido.
Resumen portable: [evidence/review_validation.json](evidence/review_validation.json).

No se ha vuelto a evaluar el test histórico ni llamado a Gemini en esta revisión.
Docker no pudo comprobarse porque su motor no estaba arrancado; los resultados
Linux del 6 de diciembre no se atribuyen a estos cambios.

## Repetir las comprobaciones

```powershell
uv run --no-sync python -W error scripts/run_checks.py
docker build --target validation -t no2-madrid:validation .
docker run --rm no2-madrid:validation
docker build -t no2-madrid:project-iii .
# Con la API y datos reales ya disponibles:
uv run --no-sync python scripts/smoke_api.py --expect-data
```

La CI conserva sus propios resultados con `actions/upload-artifact` durante
30 días. No subir `.env`, perfiles del navegador ni todo `reports/` para obtener
evidencia; usar únicamente documentos y resúmenes revisados.
