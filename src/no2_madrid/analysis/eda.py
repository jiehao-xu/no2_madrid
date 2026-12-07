"""EDA reproducible y generación de un informe HTML autónomo para NO2 a 24h.

Calidad: todo el histórico. Distribuciones, relaciones y decisiones: solo train.
Referencias predictivas: solo validación. Test queda reservado.
"""

import argparse
import base64
import html
import hashlib
import json
import re
from pathlib import Path
from zipfile import ZipFile

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from statsmodels.tsa.seasonal import STL
from statsmodels.tsa.stattools import acf, pacf

from no2_madrid.features.engineering import (
    VALIDATION_START, TEST_START, hourly_frame, prepare_features, traffic_reliability,
)
from no2_madrid.modeling.baselines import validation_baselines
from no2_madrid.processing.schemas import INTEGRATED_COLUMNS, WEATHER_COLUMNS
from no2_madrid.processing.utils import PROJECT_ROOT, PROCESSED_DIR, RAW_DIR


plt.rcParams.update({"figure.dpi": 130, "axes.spines.top": False,
                     "axes.spines.right": False, "axes.grid": True,
                     "grid.alpha": .2, "font.size": 10})


def missing_run(series):
    missing = series.isna()
    return int(missing.groupby((~missing).cumsum()).sum().max())


def audit_traffic_archives(analysis):
    """Comprobar el mes declarado en el CSV contra las horas de sus salidas."""
    from no2_madrid.processing.traffic import PROCESSING_VERSION
    rows = []
    for archive_path in sorted((RAW_DIR / "historical/traffic").rglob("*.zip")):
        path = (PROCESSED_DIR / "traffic/historical" / archive_path.parent.name
                / f"{archive_path.stem}.parquet")
        marker = path.with_suffix(".version")
        if not marker.exists() or marker.read_text(encoding="utf-8") != PROCESSING_VERSION:
            raise ValueError(f"Histórico de tráfico pendiente de regenerar: {archive_path}")
        with ZipFile(archive_path) as archive:
            expected = set()
            for name in archive.namelist():
                match = re.search(r"(\d{2})-(20\d{2})\.csv$", name, flags=re.IGNORECASE)
                if match:
                    expected.add((int(match[2]), int(match[1])))
        frame = pd.read_parquet(path)
        source_times = (frame.timestamp - pd.Timedelta(hours=1)).dt.tz_convert("Europe/Madrid")
        actual = set(zip(source_times.dt.year, source_times.dt.month))
        if expected and actual - expected:
            raise ValueError(f"Fechas fuera del mes declarado en {archive_path}: {actual - expected}")
        rows.append({"archive": str(archive_path), "hours": len(frame),
                     "start_utc": str(frame.timestamp.min()), "end_utc": str(frame.timestamp.max()),
                     "month_verified": bool(expected), "version": PROCESSING_VERSION})
    return analysis.table("traffic_archive_audit", pd.DataFrame(rows))


class Analysis:
    def __init__(self, output):
        self.output = Path(output)
        self.output.mkdir(parents=True, exist_ok=True)
        (self.output / "figures").mkdir(exist_ok=True)
        (self.output / "tables").mkdir(exist_ok=True)
        self.images = []

    def table(self, name, frame):
        frame.to_csv(self.output / "tables" / f"{name}.csv", index=True)
        return frame

    def figure(self, name, title, caption=""):
        path = self.output / "figures" / f"{name}.png"
        plt.gcf().suptitle(title, fontsize=14)
        plt.tight_layout()
        plt.savefig(path, bbox_inches="tight")
        plt.close()
        self.images.append((name, title, caption))

    def image_html(self, name):
        _, title, caption = next(row for row in self.images if row[0] == name)
        encoded = base64.b64encode((self.output / "figures" / f"{name}.png").read_bytes()).decode()
        return (f'<figure><img alt="{html.escape(title)}" src="data:image/png;base64,{encoded}">'
                f'<figcaption>{html.escape(caption)}</figcaption></figure>')


def quality_analysis(df, analysis):
    quality = pd.DataFrame({"dtype": df.dtypes.astype(str), "missing": df.isna().sum(),
                            "missing_pct": df.isna().mean() * 100,
                            "longest_missing_hours": [missing_run(df[c]) for c in df]})
    analysis.table("data_quality", quality)
    numeric = df.select_dtypes("number")
    checks = {
        "rows": len(df), "columns": len(df.columns),
        "start_utc": str(df.timestamp.min()), "end_utc": str(df.timestamp.max()),
        "duplicate_timestamps": int(df.timestamp.duplicated().sum()),
        "expected_hours": len(pd.date_range(df.timestamp.min(), df.timestamp.max(), freq="h")),
        "nonfinite_numeric_values": int(np.isinf(numeric.to_numpy(dtype=float)).sum()),
        "negative_no2": int((df.no2_mean < 0).sum()),
        "coverage_outside_0_1": int(((df.no2_coverage < 0) | (df.no2_coverage > 1)).sum()),
        "hours_valid_no2": int(df.no2_mean.notna().sum()),
        "hours_valid_traffic": int(df.traffic_intensity_mean.notna().sum()),
        "hours_with_calendar": int(df.is_working_day.notna().sum()),
        "humidity_outside_0_100": int(((df.humidity_mean < 0) | (df.humidity_mean > 100)).sum()),
        "negative_wind_speed": int((df.wind_speed_mean < 0).sum()),
        "negative_precipitation": int((df.precipitation_mean < 0).sum()),
        "traffic_occupancy_outside_0_100": int(((df.traffic_occupancy_mean < 0) | (df.traffic_occupancy_mean > 100)).sum()),
        "traffic_load_outside_0_100": int(((df.traffic_load_mean < 0) | (df.traffic_load_mean > 100)).sum()),
        "no2_mean_outside_station_range": int(((df.no2_mean < df.no2_min) | (df.no2_mean > df.no2_max)).sum()),
        "traffic_hours_below_half_past_week_count": int(traffic_reliability(df.traffic_valid_sensors)[1].sum()),
    }
    hourly_frame(df)
    if list(df) != INTEGRATED_COLUMNS:
        raise ValueError("El integrado no cumple el esquema de 30 columnas")
    if checks["expected_hours"] != len(df):
        raise ValueError("Existen huecos en la rejilla horaria")

    monthly = df.set_index("timestamp").resample("MS").agg(
        hours=("no2_mean", "size"), no2_valid_hours=("no2_mean", "count"),
        traffic_valid_hours=("traffic_intensity_mean", "count"),
        no2_coverage_mean=("no2_coverage", "mean"),
        sensors_median=("traffic_valid_sensors", "median"),
        sensors_min=("traffic_valid_sensors", "min"),
        sensors_max=("traffic_valid_sensors", "max"))
    analysis.table("monthly_quality", monthly)
    plt.figure(figsize=(11, 4))
    monthly[["no2_valid_hours", "traffic_valid_hours"]].div(monthly.hours, axis=0).mul(100).plot(ax=plt.gca())
    plt.ylabel("Horas con valor (%)"); plt.ylim(0, 105)
    analysis.figure("availability", "Disponibilidad mensual — auditoría de todo el histórico",
                    "Son recuentos de disponibilidad, no evaluación predictiva del periodo de test.")
    plt.figure(figsize=(11, 4))
    plt.plot(monthly.index, monthly.sensors_median, marker=".")
    plt.fill_between(monthly.index, monthly.sensors_min, monthly.sensors_max, alpha=.2)
    plt.ylabel("Sensores con intensidad válida")
    analysis.figure("sensor_counts", "Estabilidad del número de sensores",
                    "Mediana y rango mensual. El recuento no equivale a cobertura sobre una red fija.")
    missing_monthly = df.set_index("timestamp").isna().resample("MS").mean() * 100
    columns = ["no2_mean", *WEATHER_COLUMNS[1:], "traffic_intensity_mean",
               "traffic_occupancy_mean", "traffic_load_mean"]
    plt.figure(figsize=(13, 5))
    plt.imshow(missing_monthly[columns].T, aspect="auto", vmin=0, vmax=100, cmap="magma")
    plt.yticks(range(len(columns)), columns)
    ticks = np.arange(0, len(missing_monthly), 3)
    plt.xticks(ticks, missing_monthly.index[ticks].strftime("%Y-%m"), rotation=45)
    plt.colorbar(label="Nulos (%)")
    analysis.figure("missing_heatmap", "Distribución temporal de valores ausentes")
    return checks, quality, monthly


def target_analysis(train, analysis):
    local = train.timestamp.dt.tz_convert("Europe/Madrid")
    frame = train.assign(local_hour=local.dt.hour, local_weekday=local.dt.day_of_week,
                         local_month=local.dt.month)
    description = train.select_dtypes("number").describe(percentiles=[.01, .05, .5, .95, .99]).T
    analysis.table("train_descriptive", description)
    profiles = {}
    for key in ["local_hour", "local_weekday", "local_month", "is_working_day", "is_holiday"]:
        profiles[key] = analysis.table(f"profile_{key}", frame.groupby(key).no2_mean.agg(["mean", "median", "std", "count"]))
    daily = train.set_index("timestamp").no2_mean.resample("D").mean()
    plt.figure(figsize=(12, 4)); plt.plot(daily.index, daily, alpha=.6, label="Media diaria")
    plt.plot(daily.index, daily.rolling(30, min_periods=15).mean(), label="Media móvil 30 días")
    plt.ylabel("NO₂ (µg/m³)"); plt.legend()
    analysis.figure("target_history", "Evolución del NO₂ — entrenamiento 2023–2024",
                    "La media de ciudad no representa un máximo local ni permite atribuir causas a una tendencia.")
    fig, axes = plt.subplots(1, 2, figsize=(11, 4))
    axes[0].hist(train.no2_mean.dropna(), bins=60, color="#126782")
    axes[0].set_xlabel("NO₂ (µg/m³)"); axes[0].set_ylabel("Horas")
    axes[1].boxplot([frame.loc[frame.is_working_day == v, "no2_mean"].dropna() for v in [0, 1]],
                    tick_labels=["No laborable", "Laborable"])
    axes[1].set_ylabel("NO₂ (µg/m³)")
    analysis.figure("target_distribution", "Distribución y calendario — entrenamiento",
                    "Las diferencias entre grupos son descriptivas; pueden estar confundidas por estación y meteorología.")
    fig, axes = plt.subplots(1, 3, figsize=(13, 4))
    for ax, key, label in zip(axes, ["local_hour", "local_weekday", "local_month"],
                              ["Hora local de Madrid", "Día: lunes=0", "Mes"]):
        ax.plot(profiles[key].index, profiles[key]["mean"], marker=".")
        ax.set_xlabel(label); ax.set_ylabel("NO₂ medio (µg/m³)")
    analysis.figure("target_profiles", "Patrones temporales — entrenamiento")
    heatmap = frame.pivot_table(index="local_weekday", columns="local_hour", values="no2_mean", aggfunc="mean")
    analysis.table("hour_weekday", heatmap)
    plt.figure(figsize=(11, 4)); plt.imshow(heatmap, aspect="auto", cmap="YlOrRd")
    plt.xticks(range(24)); plt.yticks(range(7), ["Lun", "Mar", "Mié", "Jue", "Vie", "Sáb", "Dom"])
    plt.xlabel("Hora local de Madrid"); plt.colorbar(label="NO₂ (µg/m³)")
    analysis.figure("hour_weekday", "NO₂ por hora y día de la semana — entrenamiento")
    annual = analysis.table("train_annual_target", train.groupby(train.timestamp.dt.year).no2_mean.agg(["mean", "median", "count"]))
    return description, profiles, annual


def feature_analysis(train, analysis):
    cols = ["no2_mean", "no2_max", "no2_min", "no2_std", "no2_median", *WEATHER_COLUMNS[1:],
            "traffic_intensity_mean", "traffic_occupancy_mean", "traffic_load_mean",
            "traffic_valid_sensors", "no2_coverage"]
    correlations = {}
    for method in ["pearson", "spearman"]:
        correlations[method] = analysis.table(f"correlation_{method}", train[cols].corr(method=method))
    corr = correlations["spearman"]
    plt.figure(figsize=(12, 10)); plt.imshow(corr, vmin=-1, vmax=1, cmap="RdBu_r")
    plt.xticks(range(len(cols)), cols, rotation=90); plt.yticks(range(len(cols)), cols)
    plt.colorbar(label="Correlación de Spearman")
    analysis.figure("correlations", "Relaciones y redundancia — entrenamiento",
                    "Correlación contemporánea descriptiva; no demuestra causalidad ni valor predictivo a 24 horas.")
    scatter = ["wind_speed_mean", "temperature_mean", "traffic_intensity_mean", "humidity_mean"]
    fig, axes = plt.subplots(2, 2, figsize=(12, 8))
    for ax, name in zip(axes.flat, scatter):
        valid = train[[name, "no2_mean"]].dropna()
        ax.hexbin(valid[name], valid.no2_mean, gridsize=40, mincnt=1, bins="log", cmap="viridis")
        ax.set_xlabel(name); ax.set_ylabel("NO₂ (µg/m³)")
    analysis.figure("scatter", "Relaciones no lineales — entrenamiento",
                    "La densidad se representa en escala logarítmica; no se eliminan variables por baja correlación lineal.")
    q1 = train[cols].quantile(.25); q3 = train[cols].quantile(.75)
    outliers = ((train[cols] < q1 - 1.5 * (q3 - q1)) | (train[cols] > q3 + 1.5 * (q3 - q1))).sum()
    analysis.table("iqr_flags_train", outliers.to_frame("iqr_flagged_hours"))
    # Diagnóstico de presión por estación: no mezclar referencia local y nivel del mar sin comprobar.
    path = PROCESSED_DIR / "weather/historical_stations.parquet"
    if path.exists():
        stations = pd.read_parquet(path)
        stations = stations[(stations.timestamp < VALIDATION_START) & (stations.variable == "pressure")]
        pressure = stations.groupby("station_id").value.agg(["min", "median", "max", "count"])
        pressure["hours_above_990"] = stations.assign(above=stations.value > 990).groupby("station_id").above.sum()
        analysis.table("pressure_by_station_train", pressure)
        pressure_monthly = stations.assign(month=stations.timestamp.dt.strftime("%Y-%m")).pivot_table(
            index="month", columns="station_id", values="value", aggfunc="median")
        analysis.table("pressure_monthly_by_station_train", pressure_monthly)
        plt.figure(figsize=(12, 4))
        for station in pressure_monthly:
            plt.plot(pressure_monthly.index, pressure_monthly[station], label=str(station), alpha=.8)
        plt.xticks(rotation=90); plt.ylabel("Presión mediana (hPa)"); plt.legend(ncol=4, title="Estación")
        analysis.figure("pressure_diagnostic", "Presión por estación y mes — entrenamiento",
                        "Un cambio persistente en una estación requiere comprobar calibración o referencia de origen. No se corrige automáticamente.")
    return correlations


def temporal_analysis(train, analysis):
    y = train.set_index("timestamp").no2_mean
    values = acf(y.to_numpy(), nlags=336, fft=True, missing="conservative")
    autocorrelation = pd.DataFrame({"lag_hours": np.arange(len(values)), "acf": values})
    analysis.table("acf_train", autocorrelation)
    selected = []
    for lag in [1, 2, 3, 6, 12, 24, 48, 72, 168, 336]:
        valid = y.notna() & y.shift(lag).notna()
        selected.append({"lag_hours": lag, "pearson_pairwise": y.corr(y.shift(lag)),
                         "pairs": int(valid.sum()), "acf_conservative": values[lag]})
    lag_table = analysis.table("selected_lags_train", pd.DataFrame(selected).set_index("lag_hours"))
    # PACF y STL requieren una serie sin huecos: elegir el tramo válido más largo,
    # manteniendo la separación horaria en vez de eliminar filas de la serie.
    groups = y.isna().cumsum()
    lengths = y.notna().groupby(groups).sum()
    group = lengths.idxmax()
    segment = y[(groups == group) & y.notna()]
    if len(segment) < 400:
        raise ValueError("No hay un tramo continuo suficiente para PACF y STL")
    partial = pacf(segment.to_numpy(), nlags=168, method="ywm")
    analysis.table("pacf_train_segment", pd.DataFrame({"lag_hours": np.arange(len(partial)), "pacf": partial}))
    fig, axes = plt.subplots(2, 1, figsize=(12, 7))
    axes[0].plot(np.arange(len(values)), values); axes[0].set_ylabel("ACF conservadora")
    axes[1].plot(np.arange(len(partial)), partial); axes[1].set_ylabel("PACF (tramo continuo)")
    for ax in axes:
        for lag in [24, 48, 168]:
            ax.axvline(lag, alpha=.3, color="red")
        ax.set_xlabel("Retardo (horas)")
    analysis.figure("acf_pacf", "Dependencias temporales — entrenamiento",
                    "ACF conserva la rejilla y admite nulos; PACF utiliza el tramo sin nulos más largo. Sin inferencia de independencia.")
    decomposition = STL(segment, period=24, robust=True).fit()
    components = pd.DataFrame({"observed": segment, "trend": decomposition.trend,
                               "daily_seasonal": decomposition.seasonal, "residual": decomposition.resid})
    analysis.table("stl_daily_train_segment", components)
    fig, axes = plt.subplots(4, 1, figsize=(12, 9), sharex=True)
    for ax, column in zip(axes, components):
        ax.plot(components.index, components[column]); ax.set_ylabel(column)
    analysis.figure("decomposition", "Descomposición STL diaria — tramo continuo de entrenamiento",
                    f"Periodo 24 horas; tramo {segment.index.min()} a {segment.index.max()} ({len(segment)} horas). No se interpolan huecos.")
    variables = [*WEATHER_COLUMNS[1:], "traffic_intensity_mean", "traffic_occupancy_mean", "traffic_load_mean"]
    delayed = []
    indexed = train.set_index("timestamp")
    for name in variables:
        for lag in [1, 3, 6, 12, 24, 25, 27, 30, 48, 168]:
            past = indexed[name].shift(lag)
            valid = past.notna() & y.notna()
            delayed.append({"variable": name, "hours_before_target": lag,
                            "spearman": past.corr(y, method="spearman"), "pairs": int(valid.sum())})
    delayed = analysis.table("lagged_correlations_train", pd.DataFrame(delayed))
    delayed_heatmap = delayed.pivot(index="variable", columns="hours_before_target", values="spearman")
    plt.figure(figsize=(11, 6)); plt.imshow(delayed_heatmap, aspect="auto", vmin=-1, vmax=1, cmap="RdBu_r")
    plt.xticks(range(len(delayed_heatmap.columns)), delayed_heatmap.columns)
    plt.yticks(range(len(delayed_heatmap)), delayed_heatmap.index)
    plt.xlabel("Horas entre observación explicativa y NO₂ objetivo"); plt.colorbar(label="Spearman")
    analysis.figure("lagged_correlations", "Relaciones con observaciones pasadas — entrenamiento",
                    "Para horizonte 24h y retraso de publicación supuesto de 1h, el dato más reciente está 25h antes del objetivo.")
    return lag_table, {"start": str(segment.index.min()), "end": str(segment.index.max()), "hours": len(segment)}


def write_report(analysis, checks, quality, profiles, annual, correlations, lags,
                 baseline, manifest, segment):
    def table(frame):
        return frame.to_html(float_format=lambda value: f"{value:.3f}", border=0, classes="data")
    hourly = profiles["local_hour"]["mean"]
    monthly = profiles["local_month"]["mean"]
    wind = correlations["spearman"].loc["no2_mean", "wind_speed_mean"]
    traffic = correlations["spearman"].loc["no2_mean", "traffic_intensity_mean"]
    best = baseline.iloc[0]
    findings = [
        f"El histórico integrado contiene {checks['rows']:,} horas y 30 columnas, "
        f"entre {checks['start_utc']} y {checks['end_utc']}; no hay timestamps duplicados ni huecos en la rejilla.",
        f"Disponibilidad de NO₂: {checks['hours_valid_no2']/checks['rows']:.2%}; "
        f"tráfico: {checks['hours_valid_traffic']/checks['rows']:.2%}; "
        f"calendario: {checks['hours_with_calendar']/checks['rows']:.2%}. La disponibilidad no garantiza representatividad espacial.",
        f"Hay {checks['traffic_hours_below_half_past_week_count']} horas con menos del 50% del recuento "
        "mediano de sensores de las 168 horas anteriores. En las variables del modelo se enmascaran sus "
        "estadísticas de tráfico y se conservan indicadores y recuentos; el integrado original no se modifica.",
        f"En entrenamiento, el perfil medio de NO₂ alcanza su máximo a las {int(hourly.idxmax()):02d}:00 "
        f"({hourly.max():.2f} µg/m³) y su mínimo a las {int(hourly.idxmin()):02d}:00 "
        f"({hourly.min():.2f} µg/m³), en hora local de Madrid.",
        f"El mes con mayor media en entrenamiento es {int(monthly.idxmax())} ({monthly.max():.2f} µg/m³) "
        f"y el menor es {int(monthly.idxmin())} ({monthly.min():.2f} µg/m³). Los perfiles justifican representar ciclos diarios y anuales.",
        f"Las correlaciones de Spearman contemporáneas con NO₂ son {wind:.3f} para viento y {traffic:.3f} "
        "para intensidad de tráfico. Son asociaciones descriptivas, no efectos causales ni medidas de mejora predictiva.",
        f"La correlación temporal por pares de NO₂ es {lags.loc[1, 'pearson_pairwise']:.3f} a 1h, "
        f"{lags.loc[24, 'pearson_pairwise']:.3f} a 24h y {lags.loc[168, 'pearson_pairwise']:.3f} a 168h. "
        "Se conservan retardos y ventanas como candidatos; su utilidad incremental deberá comprobarse con modelos.",
        f"La mejor referencia de las comparadas en validación 2025 es {best['baseline']}: "
        f"MAE {best.mae:.2f} µg/m³ y RMSE {best.rmse:.2f} µg/m³, con {int(best.n):,} casos comunes. "
        "Un modelo futuro debería superar estas referencias sin tocar el test para seleccionar variables.",
    ]
    pressure_path = analysis.output / "tables/pressure_by_station_train.csv"
    if pressure_path.exists():
        pressure = pd.read_csv(pressure_path, index_col=0)
        station = pressure["max"].idxmax()
        row = pressure.loc[station]
        findings.append(
            f"En presión, la estación {station} tiene {int(row.hours_above_990)} registros de entrenamiento "
            f"por encima de 990 hPa, con máximo {row['max']:.1f} y mediana {row['median']:.1f}. "
            "La discrepancia se documenta por estación y mes; no se elimina ni se atribuye a un error sin verificar la fuente.")
    sections = []
    sections.append("<h1>NO₂ Madrid · EDA y variables para predicción a 24 horas</h1>"
                    "<p>Informe calculado con archivos locales. Horizonte principal: 24 horas transcurridas en UTC. "
                    "Calidad sobre todo el histórico; EDA sobre 2023–2024; referencias sobre 2025; test 2026 reservado.</p>")
    sections.append("<h2>Conclusiones respaldadas por los datos</h2><ol>" + "".join(
        f"<li>{html.escape(finding)}</li>" for finding in findings) + "</ol>")
    sections.append("<h2>1. Calidad y disponibilidad</h2>" + table(quality))
    sections.append("<p>La auditoría detectó y corrigió una inversión de día y mes al interpretar fechas ISO "
                    "en tráfico. Todos los ZIP se reprocesaron con un formato ISO explícito, separado del "
                    "formato español del XML; las salidas incluyen una versión de transformación para "
                    "evitar reutilizar las anteriores.</p>")
    sections.extend(analysis.image_html(name) for name in ["availability", "missing_heatmap", "sensor_counts"])
    sections.append("<p>Los metadatos de festivo son nulos en días no festivos por diseño. "
                    "Las horas locales ambiguas o inexistentes se descartaron al preprocesar; sus huecos quedan visibles. "
                    "El número de sensores válidos no es una tasa sobre un inventario fijo. "
                    "Los extremos por IQR se señalan en tablas, pero no se borran automáticamente.</p>")
    sections.append("<h2>2. Variable objetivo — solo entrenamiento</h2>" + table(annual))
    sections.extend(analysis.image_html(name) for name in ["target_history", "target_distribution", "target_profiles", "hour_weekday"])
    sections.append("<h2>3. Fuentes explicativas — solo entrenamiento</h2>")
    sections.extend(analysis.image_html(name) for name in ["correlations", "scatter"])
    if any(row[0] == "pressure_diagnostic" for row in analysis.images):
        sections.append(analysis.image_html("pressure_diagnostic"))
    sections.append("<p>No se descartan variables por una correlación baja. La presión conserva sus unidades de origen; "
                    "la tabla por estación permite revisar diferencias de referencia o calibración. "
                    "Las relaciones de calendario están condicionadas por la meteorología y la época del año.</p>")
    sections.append("<h2>4. Dependencia temporal — solo entrenamiento</h2>" + table(lags))
    sections.extend(analysis.image_html(name) for name in ["acf_pacf", "decomposition", "lagged_correlations"])
    sections.append("<h2>5. Feature engineering y prevención de fugas</h2>"
                    f"<p>Se han preparado <strong>{manifest['predictor_count']} predictores</strong>, "
                    "además de timestamp, target_timestamp, split, eligible y target_no2. "
                    "El dataset integrado original mantiene sus 30 columnas.</p>"
                    "<ul><li>Retardos de NO₂: 1, 2, 3, 6, 12, 24, 48 y 168 horas.</li>"
                    "<li>Medias, desviaciones, mínimos, máximos y disponibilidad en ventanas de 3, 6, 24 y 168 horas.</li>"
                    "<li>Meteorología y tráfico pasados, dispersión espacial, cambios y calidad de las fuentes.</li>"
                    "<li>Ciclos de hora, día semanal y año del instante objetivo, y calendario conocido de ese día.</li></ul>"
                    "<p>Se supone un retraso de publicación de una hora: al origen t se observan datos hasta t−1, "
                    "y se predice NO₂(t+24). Esta latencia es configurable y debe medirse antes de desplegar. "
                    "No se usan observaciones reales de meteorología ni tráfico del día futuro. "
                    "Al cruzar el cambio de horario, 24 horas UTC pueden cambiar la hora local.</p>"
                    "<p>La separación temporal utiliza límites UTC: entrenamiento antes de 2025, validación durante 2025 "
                    "y test desde 2026. Se purgan los orígenes cuyo objetivo cae en el siguiente bloque. "
                    "El calentamiento inicial es de 169 horas; para ser elegible se exige objetivo y último NO₂ disponible. "
                    "Se conservan los nulos en features_24h.parquet y se generan particiones imputadas "
                    "con medianas aprendidas exclusivamente en train. El objetivo nunca se imputa. "
                    "No se normalizan variables: se deja ese ajuste al futuro pipeline del modelo.</p>"
                    "<p>Para tráfico se usa un control causal de estabilidad: si el recuento cae por debajo del 50% "
                    "de la mediana de las 168 horas previas (mínimo 24 observaciones), las estadísticas de esa hora "
                    "se enmascaran antes de construir retardos y ventanas. Se conserva el recuento y se añaden "
                    "la razón relativa y un indicador. El 50% es una regla inicial explícita, no una tasa de cobertura "
                    "medida sobre un inventario de sensores.</p>"
                    "<p>NO₂ máximo, mínimo y mediana no se incluyen como predictores individuales: se representa "
                    "nivel, desviación y rango para reducir redundancia. Los textos de festivo se sustituyen por "
                    "indicadores conocidos. Son decisiones iniciales documentadas, pendientes de una comparación de modelos.</p>")
    rows = pd.DataFrame.from_dict(manifest["rows"], orient="index", columns=["filas_elegibles"])
    sections.append(table(rows))
    sections.append("<h2>6. Referencias predictivas — validación 2025</h2>" + table(baseline))
    sections.append("<p>Todos los métodos se comparan sobre los mismos casos. Con horizonte 24h y latencia supuesta "
                    "de 1h, el dato exactamente 24h anterior al objetivo aún no está disponible en el origen: "
                    "por eso se comparan persistencia, estacionalidad de 48h y semanal. "
                    "Son referencias sin entrenamiento, no resultados de un modelo final. "
                    "No se han evaluado predicciones en test.</p>"
                    "<h2>7. Qué falta para concluir sobre predicción</h2>"
                    "<p>Entrenar modelos con validación temporal progresiva, comparar grupos de variables en 2025 "
                    "y evaluar una sola vez en 2026 tras fijar el pipeline. Comprobar estabilidad de la red, "
                    "referencias de presión y latencias reales. Las correlaciones y las autocorrelaciones "
                    "no demuestran por sí solas que un predictor vaya a mejorar un modelo a 24 horas.</p>"
                    "<p>Reproducción: python -m no2_madrid.analysis.eda. Tablas CSV y figuras PNG acompañan al informe; "
                    "manifest_24h.json contiene todos los predictores, las medianas y las reglas de partición.</p>")
    style = """body{font-family:system-ui,sans-serif;max-width:1180px;margin:40px auto;padding:0 24px;color:#18323f;line-height:1.6}
    h1,h2{color:#0a5062}h2{margin-top:42px;border-bottom:1px solid #d5e4e9}li{margin:12px 0}
    img{max-width:100%;height:auto}figure{margin:30px 0}figcaption{color:#526771;font-size:.92em}
    table{border-collapse:collapse;display:block;overflow:auto;font-size:.84em}td,th{padding:7px 10px;border-bottom:1px solid #ddd;text-align:right}
    th{background:#edf5f7}code{background:#edf5f7;padding:2px 5px}"""
    (analysis.output / "eda_report.html").write_text(
        '<!doctype html><html lang="es"><meta charset="utf-8"><title>NO₂ Madrid · Análisis a 24h</title>'
        f"<style>{style}</style><body>" + "".join(sections) + "</body></html>", encoding="utf-8")
    summary = {"quality": checks, "findings": findings, "feature_count": manifest["predictor_count"],
               "feature_rows": manifest["rows"], "pacf_stl_segment": segment,
               "baselines_validation": baseline.to_dict(orient="records"),
               "test_policy": "Solo auditoría de disponibilidad; sin EDA de relaciones ni evaluación predictiva"}
    (analysis.output / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    return summary


def run_analysis(input_path=PROCESSED_DIR / "integrated/historical.parquet",
                 output=PROJECT_ROOT / "reports", feature_output=PROCESSED_DIR / "features"):
    df = pd.read_parquet(input_path)
    df = df.sort_values("timestamp").reset_index(drop=True)
    analysis = Analysis(output)
    archive_audit = audit_traffic_archives(analysis)
    checks, quality, monthly = quality_analysis(df, analysis)
    checks["traffic_archives_verified"] = len(archive_audit)
    checks["input_file"] = str(Path(input_path))
    checks["input_sha256"] = hashlib.sha256(Path(input_path).read_bytes()).hexdigest()
    train = df[df.timestamp < VALIDATION_START].copy()
    description, profiles, annual = target_analysis(train, analysis)
    correlations = feature_analysis(train, analysis)
    lags, segment = temporal_analysis(train, analysis)
    calendar = pd.read_parquet(PROCESSED_DIR / "calendar/calendar.parquet")
    engineered, manifest = prepare_features(df, feature_output, horizon=24, calendar=calendar)
    baselines = validation_baselines(df, engineered)
    analysis.table("validation_baselines_24h", baselines)
    summary = write_report(analysis, checks, quality, profiles, annual, correlations,
                           lags, baselines, manifest, segment)
    # La consola de Windows puede usar cp1252; los archivos siguen siendo UTF-8.
    print(json.dumps(summary, indent=2, ensure_ascii=True), flush=True)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=PROCESSED_DIR / "integrated/historical.parquet")
    parser.add_argument("--output", type=Path, default=PROJECT_ROOT / "reports")
    parser.add_argument("--features-output", type=Path, default=PROCESSED_DIR / "features")
    args = parser.parse_args()
    run_analysis(args.input, args.output, args.features_output)


if __name__ == "__main__":
    main()
