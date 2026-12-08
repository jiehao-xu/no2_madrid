# Declaración de uso de inteligencia artificial

Proyecto III · NO₂ Madrid · 6 de diciembre de 2026.

## Alcance de la asistencia durante el desarrollo

Se ha utilizado **Codex de OpenAI** como asistente para revisar y generar código,
proponer pruebas, detectar errores, preparar documentación y contrastar el flujo
de ingesta, procesamiento incremental, entrenamiento, API, interfaz y despliegue.
También se ha utilizado para redactar una propuesta de guion de exposición.
Por tanto, el código y los textos no deben presentarse como trabajo realizado
íntegramente sin asistencia de IA.

Las peticiones tratadas incluyen, en forma resumida y no como transcripción:

- Revisar transformaciones, integración y prevención de fugas temporales.
- Preparar variables para la predicción de NO₂ a 24 horas.
- Implementar procesamiento incremental conservando archivos y watermarks.
- Construir una API modular con pruebas y configuración de seguridad.
- Crear un dashboard conectado a resultados reales e integrar Gemini.
- Completar CI, empaquetado reproducible y documentación de entrega.

Las respuestas de IA se han contrastado mediante pruebas automatizadas,
comprobaciones de los datos, reconstrucción de predicciones con SHAP y pruebas
HTTP/de navegador. Eso acredita controles automáticos; **no sustituye la revisión
final, comprensión del código y responsabilidad académica de quien entrega**.
No se declara aquí una revisión humana que no esté documentada.

## IA integrada en el producto

El asistente de la aplicación utiliza **Gemini de Google**, configurado mediante
`GOOGLE_MODEL`. La configuración utilizada en la validación real fue
`gemini-3.1-flash-lite`. Su función es explicar evidencias del backend:
pronóstico archivado, observación reciente, contribuciones locales verificadas y
medianas horarias históricas.

Gemini no calcula la predicción numérica de NO₂, no entrena XGBoost y no tiene
herramientas para modificar el dataset o el modelo. Las pruebas sustituyen sus
llamadas por respuestas simuladas identificadas como fixtures. No se requiere
una clave de Google para ejecutar la CI.

Desde la revisión del 8 de diciembre, `AssistantClient` define el contrato de
respuesta tipada, con implementaciones `GeminiClient` y `MockClient` e inyección
en FastAPI. `AI_PROVIDER=mock` identifica explícitamente la simulación. El cliente
real realiza hasta dos reintentos limitados para HTTP transitorios, con espera
exponencial; no repite timeouts ni sustituye un fallo real por texto mock.
Las pruebas verifican los reintentos y errores sin consumir la API de Google.

Cuando el usuario solicita un análisis, esos datos agregados y su pregunta se
envían al proveedor. Las claves permanecen en el servidor y no se incluyen en el
repositorio, paquetes de demo, registros de evidencia ni frontend. Se recomienda
no introducir datos personales en la pregunta.

## Límites que deben explicarse en la defensa

- El modelo produce un punto para `origen + 24 h`; no una curva de 24 puntos.
- Los horarios con menor NO₂ son una comparación histórica, no una predicción
  de la mejor hora de mañana ni una recomendación sanitaria individual.
- SHAP describe contribuciones internas respecto al valor base del modelo;
  no establece causalidad física entre una variable y la contaminación.
- La generación puede equivocarse. El panel conserva los valores numéricos y
  estados del backend para poder contrastar el texto del asistente.
- Si Google falla o no hay una explicación vinculada a la entrada original,
  se comunica la limitación en lugar de fabricar factores o resultados.

## Referencias

Documentación consultada para la implementación, consultada el 6-12-2026:

1. OpenAI. [Codex](https://openai.com/codex/). Herramienta de asistencia al desarrollo.
2. Google. [Gemini API: generación de contenido](https://ai.google.dev/api/generate-content)
   y [salidas estructuradas](https://ai.google.dev/gemini-api/docs/structured-output).
3. XGBoost. [API Python: `pred_contribs`](https://xgboost.readthedocs.io/en/stable/python/python_api.html).
4. FastAPI. [Configuración](https://fastapi.tiangolo.com/advanced/settings/)
   y [pruebas con dependencias sustituidas](https://fastapi.tiangolo.com/advanced/testing-dependencies/).
5. Astral. [uv en GitHub Actions](https://docs.astral.sh/uv/guides/integration/github/).

Fuentes de los datos: Ayuntamiento de Madrid, Portal de Datos Abiertos. Los
identificadores y URLs de metadatos están en [REPRODUCIBILIDAD.md](REPRODUCIBILIDAD.md).

## Adecuación a la política de la asignatura

El enunciado facilitado exige citas, pero no contiene el texto completo de la
política de uso de IA. Esta declaración documenta el uso efectivo conocido;
antes de entregar debe contrastarse con el formato y restricciones que haya
indicado el profesorado. No se afirma que un documento de política no aportado
haya sido revisado o aprobado.
