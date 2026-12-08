# Uso de inteligencia artificial durante el desarrollo

## Asistencia durante el desarrollo

He usado Codex de OpenAI durante el desarrollo para resolver dudas, revisar
errores y ayudarme a escribir y corregir código, pruebas y documentación.
También le he pedido revisar el enunciado conmigo para comprobar qué faltaba
y hacer que el proyecto fuera más fácil de entender.

En concreto, he pedido ayuda para:

- Ordenar los módulos y explicar mejor qué parte descarga los datos, cuál los
  limpia y cuál entrena el modelo.
- Entender los errores que me han aparecido al ejecutar el programa: el modelo
  que todavía no estaba entrenado, el aviso del entorno virtual y el problema
  con el certificado del servidor de datos. También pedí mensajes más claros
  para saber qué hacer en cada caso.
- Revisar las fechas, los datos que faltan y la actualización de los CSV, para
  evitar duplicados y no perder el archivo anterior si falla la escritura.
- Mejorar las explicaciones de los resultados. Al principio eran demasiado
  simples, así que pedí usar Gemini de verdad, explicar todas las filas y añadir
  datos de contexto para que el texto no se limitara a repetir la predicción.
- Añadir pruebas del funcionamiento y de los posibles errores, simulando las
  respuestas de los servicios para no necesitar conexión ni claves en los tests.
- Simplificar los archivos y corregir la documentación para reflejar el flujo
  actual y sus limitaciones.

He incorporado estas mejoras y he ido revisando los resultados al ejecutar el
programa.

## Gemini integrado en la aplicación

| Campo | Descripción |
|---|---|
| Proveedor | Google, mediante la API de Gemini (`AI_PROVIDER=google`). |
| Modelo | `gemini-3.1-flash-lite`, configurable con la variable `GOOGLE_MODEL`. |
| Tarea | Generar explicaciones en español sobre el pronóstico de NO₂, interpretar las contribuciones SHAP de sus variables y contextualizar los horarios con menor NO₂ histórico. |

El usuario solicita el análisis desde el dashboard. El backend envía a Gemini
la pregunta y un resumen de las evidencias disponibles: predicción archivada,
última observación, cobertura, principales contribuciones locales verificadas,
medianas horarias históricas y avisos de datos ausentes o desactualizados.
La respuesta se valida con un esquema JSON antes de mostrarla.

La predicción numérica a 24 horas la calcula el pipeline de XGBoost. Gemini
redacta e interpreta el contexto; no entrena el modelo ni modifica los datos.
Las contribuciones SHAP describen el cálculo de una predicción y no demuestran
causalidad. Los horarios sugeridos se basan en datos históricos: no constituyen
una previsión horaria para mañana ni una recomendación sanitaria personalizada.

La clave `GOOGLE_API_KEY` se configura en el servidor mediante `.env` o las
variables de entorno de Render. No se envía al navegador ni se incluye en Git.
Al solicitar un análisis se comparten con Google la pregunta y los datos
agregados indicados; no se envían los archivos completos ni las credenciales.
Las pruebas automatizadas simulan las respuestas del proveedor para verificar
el funcionamiento sin consumir la API ni necesitar claves reales.

El proveedor está detrás de un contrato `AssistantClient`, con `GeminiClient` y
`MockClient`. `AI_PROVIDER=mock` activa una respuesta fija identificada como
simulación, sin llamadas externas; no se utiliza como respaldo oculto ante fallos.
Gemini tiene hasta dos reintentos con espera exponencial para HTTP
429/500/502/503/504, configurables con `NO2_API_GEMINI_MAX_RETRIES=0..2`.
Se respeta `Retry-After` numérico hasta 10 segundos; esperas mayores se comunican
como indisponibilidad. No se repiten timeouts, errores permanentes ni respuestas
inválidas. Los reintentos HTTP pueden generar consumo adicional del proveedor.

La revisión del 8 de diciembre incorpora este contrato, pruebas de fallos y
reintentos, logging de ingesta y publicación de métricas por hash con asistencia
de Codex. Se conserva la debilidad observada en episodios altos; esta revisión
no cambia el modelo ni vuelve a evaluar el test histórico.

Implementación: [`assistant_service.py`](src/no2_madrid/api/services/assistant_service.py).
La declaración ampliada, los límites y las referencias están en
[`docs/USO_IA.md`](docs/USO_IA.md).

Referencia: Google, [Gemini API: generación de contenido](https://ai.google.dev/api/generate-content).
