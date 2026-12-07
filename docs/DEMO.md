# Guion de exposición y demo · 6 minutos y 30 segundos

## Preparación

1. Seguir [REPRODUCIBILIDAD.md](REPRODUCIBILIDAD.md) y comprobar `/health`.
2. Abrir el dashboard en `http://127.0.0.1:8000/dashboard` o, para el contenedor
   de verificación, en el puerto indicado por el smoke test.
3. Confirmar hora objetivo, estado de actualización y disponibilidad de datos.
4. Ejecutar `scripts/smoke_api.py --expect-data` antes de la sesión.
5. Tener abiertas las evidencias de tests y el workflow de CI del commit entregado.
   No presentar una validación local como ejecución de GitHub Actions.
6. Si se va a mostrar Gemini en directo, comprobar previamente cuota y acceso.
   No abrir `.env`, `docker inspect` ni una configuración que muestre claves.

## Recorrido

| Tiempo | Contenido | Qué mostrar |
|---|---|---|
| 0:00–0:35 | Problema y alcance: anticipar NO₂ medio de Madrid a 24 h | Predicción y fecha objetivo del dashboard |
| 0:35–1:20 | Cuatro fuentes reales, UTC y calendario local; continuidad del Proyecto II | Diagrama E2E y estructura del mismo repo |
| 1:20–2:10 | Validación temporal, persistencia, XGBoost y 61 variables seleccionadas | Protocolo del README y métricas del informe congelado |
| 2:10–3:10 | Demo de producto: observación, cobertura y punto a 24 h | Actualizar datos, gráfica y horarios históricos |
| 3:10–3:55 | Explicación: contribuciones positivas/negativas al modelo | Barras SHAP, unidad y valor base |
| 3:55–4:40 | IA generativa basada en evidencias | Preguntar a Gemini qué factores explican el resultado |
| 4:40–5:25 | Operación: incremental, ausencia de datos y recuperación | `/pipeline/status`, `/health/ready` y repetición sin duplicados |
| 5:25–6:00 | Calidad y entrega reproducible | Tests, CI del commit y contenedor/paquete de demo |
| 6:00–6:30 | Límites y evolución | Un punto futuro, limitación en episodios altos y declaración de uso de IA |

La duración es un objetivo de ensayo, no una exposición ya realizada.

## Mensajes que conviene decir explícitamente

- «El valor corresponde a esta fecha y hora de Madrid; no es una medición actual».
- «Actualizar el panel consulta el backend. APScheduler mantiene la pipeline».
- «No reprocesamos el histórico completo cuando cambia una hora».
- «El modelo final utiliza aire, calendario y meteorología; tráfico se integra,
  pero no forma parte de estos 61 predictores seleccionados».
- «Una contribución de presión al modelo no demuestra que esa presión cause
  físicamente esa cantidad de NO₂».
- «Estos horarios comparan el pasado. No tenemos un pronóstico para cada hora
  de mañana y no ofrecemos una recomendación sanitaria individual».
- «Gemini redacta la explicación; la predicción numérica la produce XGBoost».

## Plan de contingencia honesto

| Problema | Respuesta durante la demo |
|---|---|
| No hay Internet o falla una descarga | Usar la instantánea real empaquetada y mostrar su fecha; no llamarla tiempo real |
| Gemini devuelve 503 | Mostrar que los datos siguen disponibles y explicar la prueba con proveedor simulado; no atribuirle una respuesta real que no dio |
| La instantánea está desactualizada | Enseñar `is_stale` y la hora objetivo como parte de la monitorización |
| Docker no arranca | Usar Uvicorn local con el mismo backend y documentar el fallo |
| Una explicación antigua no existe | Mostrar ese estado y explicar que se vincula a la entrada original, sin recalcularla sobre datos corregidos |

## Preguntas probables

**¿Por qué 24 horas?** Horizonte operativo del trabajo; se evalúa con cortes
temporales y se compara con persistencia. No se elige según el resultado del test.

**¿Cómo evitáis fuga de información?** Sólo se usan observaciones hasta
`origen − 1 h`, ventanas causales, imputación ajustada en entrenamiento y
particiones temporales con purga de objetivos que cruzan el límite.

**¿XGBoost siempre mejora la referencia?** No. Deben enseñarse tanto el resultado
global congelado como la debilidad observada en episodios altos.

**¿Qué pasa con datos corregidos?** Se actualiza la hora afectada y su integración;
el histórico validado tiene prioridad. Los pronósticos ya emitidos son inmutables.

**¿Cómo se reproduce desde otro ordenador?** Dependencias bloqueadas, instrucciones
de reconstrucción, paquete con datos/modelo reales y checksums, tests sin secretos
y contenedor comprobable.

**¿Dónde se utilizó IA?** Explicar [USO_IA.md](USO_IA.md): asistencia durante el
desarrollo y Gemini como componente del producto, con límites y validaciones.
