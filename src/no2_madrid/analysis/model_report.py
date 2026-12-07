"""Informe exportable de selección temporal y evaluación final congelada."""

import base64
import html
from pathlib import Path

import pandas as pd


def write_model_report(search, selection, evaluation, output):
    output = Path(output)
    figures = output / "figures"
    figures.mkdir(exist_ok=True)
    cv = pd.read_csv(output / "cv_results.csv")
    groups = pd.read_csv(output / "feature_groups.csv")
    monthly = pd.read_csv(output / "test_monthly_metrics.csv")
    test = pd.read_parquet(output / "test_predictions.parquet")
    selected = search["selected"]
    fold_table = pd.DataFrame([{key: row[key] for key in ["fold", "train_samples", "samples", "mae", "rmse", "baseline_mae", "high_mae", "high_samples"]}
                               for row in selected["folds"]])
    images = []
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        plt = None
    if plt is not None:
        plt.rcParams.update({"figure.dpi": 130, "axes.spines.top": False, "axes.spines.right": False,
                             "axes.grid": True, "grid.alpha": .2})
        def finish(name, title, caption):
            plt.gcf().suptitle(title)
            plt.tight_layout()
            path = figures / f"{name}.png"
            plt.savefig(path, bbox_inches="tight")
            plt.close()
            encoded = base64.b64encode(path.read_bytes()).decode()
            images.append(f'<figure><img alt="{html.escape(title)}" src="data:image/png;base64,{encoded}">'
                          f'<figcaption>{html.escape(caption)}</figcaption></figure>')
        order = ["air_calendar", "air_calendar_weather", "air_calendar_traffic", "all"]
        plt.figure(figsize=(11, 5))
        for name, rows in groups.groupby("model"):
            values = rows.set_index("feature_group").reindex(order)
            plt.plot(range(4), values.mae, marker="o", label=name)
        plt.xticks(range(4), ["NO₂ + calendario\n44 variables", "+ meteorología\n61 variables",
                              "+ tráfico\n63 variables", "+ ambos\n80 variables"])
        plt.ylabel("MAE fuera de muestra (µg/m³)"); plt.legend()
        finish("cv_feature_groups", "Aportación de fuentes en validación temporal 2024–2025",
               "Mejor configuración buscada para cada familia y grupo. La selección utiliza exclusivamente periodos anteriores a 2026.")
        plt.figure(figsize=(10, 4))
        plt.plot(fold_table.fold, fold_table.mae, marker="o", label="Modelo seleccionado")
        plt.plot(fold_table.fold, fold_table.baseline_mae, marker="o", label="Persistencia")
        plt.ylabel("MAE (µg/m³)"); plt.legend()
        finish("selected_cv_folds", "Estabilidad del candidato seleccionado",
               "Entrenamiento expansivo, purga por horizonte y latencia e imputación ajustada en cada entrenamiento. La parada se hace dentro de train.")
        weekly = test.set_index("target_timestamp")[["y_true", "y_pred"]].resample("7D").mean()
        plt.figure(figsize=(12, 4))
        plt.plot(weekly.index, weekly.y_true, label="Observado")
        plt.plot(weekly.index, weekly.y_pred, label="Predicción a 24h")
        plt.ylabel("NO₂ medio semanal (µg/m³)"); plt.legend()
        finish("test_weekly", "Evaluación final 2026 · evolución semanal",
               "Promedios semanales solo para visualizar. Los errores se calculan sobre las observaciones horarias individuales.")
        pivot = monthly.pivot(index="month_utc", columns="model", values="mae")
        plt.figure(figsize=(12, 4)); pivot.plot.bar(ax=plt.gca(), rot=45)
        plt.ylabel("MAE (µg/m³)")
        finish("test_monthly", "Evaluación final · error por mes UTC",
               "Comparación del único modelo congelado con persistencia; estas métricas no se utilizan para reajustar ni seleccionar.")
        plt.figure(figsize=(6, 6))
        plt.hexbin(test.y_true, test.y_pred, gridsize=40, mincnt=1, bins="log", cmap="viridis")
        maximum = float(max(test.y_true.max(), test.y_pred.max()))
        plt.plot([0, maximum], [0, maximum], color="red", linestyle="--")
        plt.xlabel("NO₂ observado (µg/m³)"); plt.ylabel("NO₂ predicho (µg/m³)")
        plt.colorbar(label="Densidad (escala log)")
        finish("test_scatter", "Predicción frente a observación · test 2026",
               "Los episodios altos se describen por separado con un umbral fijado en el desarrollo, no elegido sobre test.")

    def table(frame):
        return frame.to_html(index=False, border=0, float_format=lambda x: f"{x:.3f}")
    primary = pd.DataFrame(evaluation["comparison"])
    model_metrics = primary.set_index("model").loc["selected_model"]
    persistence = primary.set_index("model").loc["persistence"]
    improvement = 100 * (1 - model_metrics.mae / persistence.mae)
    high_table = pd.DataFrame(evaluation["high_no2_metrics"])
    high_conclusion = "No hay observaciones por encima del umbral alto fijado en desarrollo."
    if not high_table.empty:
        high_model = high_table.set_index("model").loc["selected_model"]
        high_baseline = high_table.set_index("model").loc["persistence"]
        direction = "mayor" if high_model.mae > high_baseline.mae else "menor"
        high_conclusion = (
            f"En las {int(high_model.samples)} horas con NO₂ alto, el MAE del modelo es {high_model.mae:.3f} µg/m³, "
            f"{direction} que el de persistencia ({high_baseline.mae:.3f}). "
            f"El sesgo en ese subconjunto es {high_model.bias:.3f} µg/m³. "
            "La mejora del error global no implica buen comportamiento en los picos. "
            "Este resultado se documenta como limitación del modelo congelado; no se utiliza para reajustarlo.")
    ci = evaluation["weekly_block_bootstrap"]
    sections = [
        "<h1>NO₂ Madrid · selección temporal y evaluación final a 24 horas</h1>",
        f"<p>Modelo congelado: <strong>{html.escape(selection['model'])}</strong>; "
        f"grupo <strong>{html.escape(selection['feature_group'])}</strong>, "
        f"<strong>{len(selection['predictors'])} predictores</strong>. "
        "Horizonte de 24 horas UTC y latencia supuesta de una hora. El modelo no utiliza "
        "meteorología ni tráfico reales del instante futuro.</p>",
        "<h2>Resultados principales</h2>",
        f"<p>Se compararon {search['candidate_count']} candidatos en cuatro ventanas semestrales "
        f"de 2024–2025 ({selected['samples']:,} predicciones fuera de muestra por candidato). "
        f"El elegido tiene MAE de CV {selected['mae']:.3f} µg/m³. "
        f"Después se reajustó con {selection['development_samples']:,} ejemplos de 2023–2025, "
        f"con {selection['selected_iterations']} iteraciones.</p>",
        f"<p>En el test final, MAE <strong>{model_metrics.mae:.3f} µg/m³</strong>, "
        f"RMSE <strong>{model_metrics.rmse:.3f} µg/m³</strong> y "
        f"R² <strong>{model_metrics.r2:.3f}</strong>. "
        f"La variación relativa del MAE frente a persistencia es una mejora de {improvement:.2f}%. "
        "Las métricas de CV se usaron para elegir y no son una estimación independiente de la selección; "
        "el test se abrió tras guardar la selección y el artefacto.</p>",
        table(primary),
        f"<p><strong>Limitación en episodios altos:</strong> {html.escape(high_conclusion)}</p>",
        "<h2>1. Protocolo fijado antes del test</h2>",
        "<p>Se probaron seis configuraciones de XGBoost y tres de HistGradientBoosting, "
        "cada una con cuatro grupos de variables. Es una búsqueda acotada, no exhaustiva. "
        "Se minimizó MAE agregado por observación. Entre candidatos a menos del 1% del mejor "
        "se prefirió menor número de variables, seguido de MAE y RMSE. "
        "Las ventanas se definen por fechas, no por número de filas, porque hay horas no elegibles. "
        "Para cada origen de validación solo se entrenó con etiquetas publicables antes de su comienzo.</p>",
        "<p>La parada temprana reserva un tramo interno de hasta 90 días del entrenamiento, "
        "también purgado. Cada etapa ajusta su imputador en su propio entrenamiento. "
        "Tras fijar hiperparámetros y fuentes se eligieron las iteraciones con el tramo final de desarrollo "
        "y se reajustó todo el pipeline con 2023–2025. Se recuperó la antigua purga de diciembre de 2024, "
        "que ya no separa dos bloques al reunir desarrollo; se mantiene la frontera con 2026.</p>",
        table(fold_table),
        "<h2>2. Comparación de fuentes y familias</h2>", table(groups),
        "<p>El grupo base incluye NO₂ pasado, dispersión, calidad de aire y calendario conocido. "
        "Meteorología añade 17 variables; tráfico añade 19. La comparación describe la utilidad "
        "de estas representaciones y esta búsqueda; no demuestra causalidad ni que una fuente "
        "no pueda aportar con otra representación.</p>",
        "<h2>3. Evaluación del modelo congelado</h2>",
        f"<p>Orígenes desde {html.escape(evaluation['start_origin_utc'])}; "
        f"último objetivo {html.escape(evaluation['end_target_utc'])}. "
        "Se comparan el modelo y persistencia sobre las mismas filas. Las referencias estacionales "
        "se comparan además sobre el subconjunto común donde existen sus observaciones pasadas.</p>",
        table(pd.DataFrame(evaluation["common_baselines"])),
        "<h2>4. Episodios altos y estabilidad del error</h2>",
        f"<p>Se definió concentración alta como NO₂ ≥ {selection['high_no2_threshold']:.3f} µg/m³, "
        "percentil 95 de los objetivos de desarrollo. Es un umbral analítico del proyecto, "
        "no un umbral normativo. No se modificó al ver test.</p>",
        table(high_table),
        f"<p>{html.escape(high_conclusion)}</p>",
    ]
    if ci:
        sections.append(
            f"<p>Diferencia MAE(modelo) − MAE(persistencia): {ci['delta_mae_model_minus_persistence']:.3f} µg/m³. "
            f"Intervalo bootstrap aproximado del 95%: [{ci['ci95_lower']:.3f}, {ci['ci95_upper']:.3f}], "
            "remuestreando bloques de 7 días, 2.000 veces y semilla 42. "
            "Los bloques mantienen dependencia temporal dentro de cada semana; el intervalo "
            "no garantiza estabilidad ante futuros cambios de distribución.</p>")
    sections.extend(images)
    sections.extend([
        "<h2>5. Configuración final y trazabilidad</h2>",
        f"<pre>{html.escape(str(selection['parameters']))}</pre>",
        f"<p>Selección guardada antes de test: {html.escape(selection['frozen_at_madrid'])}. "
        f"SHA256 del modelo: <code>{selection['artifact_sha256']}</code>.</p>",
        "<p>frozen_selection.json conserva predictores, parámetros, iteraciones y hashes. "
        "test_evaluation.json conserva la identidad del test y sus resultados. "
        "Al repetir el comando con la misma identidad se reutiliza el resultado. "
        "El pipeline rechaza evaluar otra selección sobre esa evaluación ya registrada.</p>",
        "<h2>6. Límites y uso posterior</h2>",
        "<p>2026 ya se ha utilizado como test final: no debe convertirse en validación para volver "
        "a elegir variables o hiperparámetros. Una nueva ronda de desarrollo requerirá otra "
        "evaluación independiente. Antes de operar, medir latencias reales, observar errores "
        "en episodios altos y monitorizar cambios de red y distribución. "
        "La predicción sigue siendo la media de ciudad a 24 horas, no una concentración por estación.</p>",
    ])
    style = """body{font-family:system-ui,sans-serif;max-width:1180px;margin:40px auto;padding:0 24px;line-height:1.6;color:#18323f}
    h1,h2{color:#0a5062}h2{margin-top:36px;border-bottom:1px solid #d5e4e9}img{max-width:100%}figure{margin:28px 0}
    figcaption{font-size:.92em;color:#526771}table{border-collapse:collapse;display:block;overflow:auto;font-size:.84em}
    td,th{padding:7px 10px;border-bottom:1px solid #ddd;text-align:right}th{background:#edf5f7}code,pre{overflow-wrap:anywhere;white-space:pre-wrap}"""
    path = output / "final_model_report.html"
    path.write_text('<!doctype html><html lang="es"><meta charset="utf-8"><title>NO₂ · Modelo final a 24h</title>'
                    f"<style>{style}</style><body>" + "".join(sections) + "</body></html>", encoding="utf-8")
    return path
