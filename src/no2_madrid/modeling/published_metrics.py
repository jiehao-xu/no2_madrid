"""Publicar una evaluación guardada vinculada al hash del modelo, sin inferir."""

import json
from pathlib import Path


def export_metrics(evaluation_path, model_sha256, destination):
    evaluation = json.loads(Path(evaluation_path).read_text(encoding="utf-8"))
    if evaluation["identity"]["model_sha256"] != model_sha256:
        raise ValueError("La evaluación no corresponde al modelo que se publica")
    keys = ["identity", "model", "feature_group", "feature_count", "metrics", "comparison",
            "common_baselines", "high_no2_threshold_development_p95", "high_no2_metrics",
            "weekly_block_bootstrap", "start_origin_utc", "end_target_utc", "policy"]
    summary = {key: evaluation[key] for key in keys}
    summary["unit"] = "ug/m3"
    summary["limitations"] = [
        "En episodios altos el modelo pierde contra persistencia y subestima el NO2.",
        "La mejora global no acredita precisión por barrio ni exposición personal.",
        "Evaluación histórica guardada; no mide el rendimiento posterior al despliegue."]
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(destination.suffix + ".part")
    temporary.write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    temporary.replace(destination)
    return summary
