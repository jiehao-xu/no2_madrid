# Artefactos de despliegue

Git conserva metadatos y checksums. Los binarios `.joblib` y `.zip` se generan
localmente y se publican en **GitHub Releases**; se excluyen por `.gitignore`.
El cambio no elimina las copias presentes en commits antiguos.

- `models/metadata.json`: modelo XGBoost congelado, 61 predictores, horizonte 24 h.
- `render/manifest.json`: contenido, fechas y firmas de la instantánea de 28 días.
- `render/demo_bundle.zip.sha256`: firma del paquete local.
- [`deployment/artifact.json`](../deployment/artifact.json): versión fija, asset,
  tamaño y SHA256 del paquete que descarga el servicio.

El ZIP contiene modelo, calendario, observaciones, predicciones archivadas,
explicaciones y estado incremental. Conserva las fechas originales y no contiene
`.env`, claves ni archivos brutos del histórico. No se reentrena al desplegar.

Preparar una actualización desde la pipeline local y publicar **un tag nuevo**:

```bash
uv run --no-sync python -m no2_madrid.orchestration.realtime
uv run --no-sync python scripts/prepare_render.py
uv run --no-sync python scripts/publish_artifacts.py --tag demo-v1.0.1
```

El publicador usa `GH_TOKEN`/`GITHUB_TOKEN` con Contents:write o la sesión de Git.
Publica como borrador, verifica una descarga completa y después publica la release
y actualiza `deployment/artifact.json`. No reemplaza assets de una release
publicada. Revisar y subir el diff de metadatos/manifiesto, nunca los binarios.
Si la publicación falla no cambia la referencia de despliegue.

Descargar/restaurar en otro equipo:

```bash
uv run --no-sync python -m no2_madrid.delivery.releases
```

Sólo restaura un destino vacío. Ver [Render](../docs/RENDER.md) y
[reproducibilidad](../docs/REPRODUCIBILIDAD.md).
