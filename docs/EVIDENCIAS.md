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
No se ha hecho commit/push de los cambios ni se ha creado una ejecución remota
de ese workflow desde esta sesión. El resultado local no se presenta como un
check verde de GitHub.

Para cerrar ese punto de la rúbrica:

1. Revisar y subir al mismo repositorio el código, tests, workflow y documentación.
2. Esperar los jobs Linux/Windows y contenedor del commit entregado.
3. Guardar la URL real de la ejecución y sus artefactos.
4. Adjuntar el paquete real de demo y su SHA256 al canal de entrega o release.

Las revisiones locales aún no publicadas se identifican con un hash del contenido
del código en el JSON de evidencia. El commit base no se presenta como si ya
contuviera esas modificaciones.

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
