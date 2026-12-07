# Artefactos de despliegue

Estos archivos se incluyen deliberadamente en Git para que Render no dependa de
`data/processed/` ni de archivos de un ordenador concreto:

- `models/final_24h.joblib`: pipeline final congelado de XGBoost, 61 predictores,
  horizonte 24 h; se acompaña de metadatos y SHA256.
- `render/demo_bundle.zip`: instantánea **real** de 28 días, calendario, el mismo
  modelo, pronósticos archivados, explicaciones disponibles y estado incremental.
- `render/demo_bundle.zip.sha256`: integridad del paquete que se verifica al arrancar.
- `render/manifest.json`: fechas, esquema y checksums de los archivos empaquetados.

Los datos originales proceden del Ayuntamiento de Madrid, Portal de Datos
Abiertos; ver [fuentes y reproducibilidad](../docs/REPRODUCIBILIDAD.md).
Las fechas originales se conservan: no es una simulación ni una ingesta continua.
No se incluyen `.env`, claves de Google ni los ZIP brutos del histórico.

El modelo directo y el modelo dentro del paquete son idénticos. Los tests
comprueban esa igualdad; la copia directa facilita identificar y versionar el
artefacto, mientras que el ZIP permite restaurar el entorno de demo completo.

Actualizar desde la pipeline local preparada:

```bash
./.venv/Scripts/python.exe -m no2_madrid.orchestration.realtime
./.venv/Scripts/python.exe scripts/prepare_render.py
```

Revisar el diff del manifiesto y metadatos antes de subir. Este comando **no
reentrena el modelo** ni usa el test real de 2026 para seleccionarlo. Para actualizar
la demo de Render, publicar los artefactos nuevos y volver a desplegar. En un
destino con datos persistentes ya existentes no se sobrescribe su contenido.
