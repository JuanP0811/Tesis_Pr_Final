"""Guarda independiente de volumen de logs sobre el export ya escrito."""
import json
from pathlib import Path


def logs_check_from_export(metrics_json_path):
    totals = {"PRE": 0, "POST": 0}
    try:
        path = Path(metrics_json_path)
        metrics = json.loads(path.read_text(encoding="utf-8"))
        manifest = json.loads(path.with_name("manifest.json").read_text(encoding="utf-8"))
        volume = metrics["log_volume"]
        candidates = manifest.get("parameters", {}).get("candidates_effective")
        if candidates is None:
            candidates = list(volume)
        if not candidates or not isinstance(volume, dict):
            raise ValueError("sin candidatos/volumen")
        for service in candidates:
            for phase in totals:
                lines = volume[service][phase]["lines"]
                if type(lines) is not int or lines < 0:
                    raise ValueError("conteo invalido")
                totals[phase] += lines
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {"ok": False, "motivos": ["logs_sin_datos"], "totales": totals}
    reasons = ["logs_vacios_" + phase.lower() for phase, count in totals.items() if count == 0]
    return {"ok": not reasons, "motivos": reasons, "totales": totals}
