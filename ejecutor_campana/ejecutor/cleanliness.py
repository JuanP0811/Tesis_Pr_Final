"""Evidencia privada; los campos ausentes nunca implican limpieza."""
from __future__ import annotations

import datetime
import json
from pathlib import Path

from ejecutor.tinject import parse_rfc3339


def temporal_check(t_inject, intervals, pre, tail, reference=None):
    injection = parse_rfc3339(t_inject)
    start = injection - datetime.timedelta(seconds=pre)
    others, ok = [], True
    for other_inject, other_restore in intervals:
        end = parse_rfc3339(other_restore) + datetime.timedelta(seconds=tail) if other_restore else None
        # Igualdad al limite se admite: solo una interseccion de duracion positiva solapa.
        overlap = max(0, (min(injection, end) - max(start, parse_rfc3339(other_inject))).total_seconds()) if end else None
        clean = overlap == 0 if end else False
        ok = ok and clean
        others.append({"t_inject": other_inject, "t_restaurado": other_restore, "solape_s": overlap})
    separation = (injection - reference).total_seconds() if reference else None
    if separation is not None:
        ok = ok and separation >= pre + tail
    return {"ok": ok, "t_inject": t_inject,
            "t_ref": reference.isoformat().replace("+00:00", "Z") if reference else None,
            "separacion_s": separation, "minimo_s": pre + tail, "otros": others}


def private_case_dir(campaign, case_id):
    return Path(campaign.truth_log.path).parent / "casos" / case_id


def write_cleanliness(campaign, entry, outcome, signal, export_code, logs=None):
    params = campaign.params
    temporal = temporal_check(outcome.t_inject, campaign._other_intervals(outcome.t_inject),
                              params["pre_seconds"], params.get("separation_margin_seconds", 120),
                              campaign._separation_ref) if outcome.t_inject else {"ok": False}
    cluster_known = (campaign.networkchaos_list_provider is not None and campaign.deployments_provider is not None
                     and campaign.other_chaos_list_provider is not None)
    cluster_ok = not outcome.contamination_reasons and outcome.restore_result == "ok"
    state = "no_comprobado"
    if cluster_known and outcome.t_inject and signal.get("ok"):
        state = "limpio" if temporal["ok"] and cluster_ok and export_code == 0 else "sucio"
    if logs is not None and not logs["ok"]:
        state = "sucio"
    doc = {
        "estado": state, "criterio_version": "v2-intervalos",
        "parametros": {"pre_s": params["pre_seconds"], "post_s": params["post_seconds"],
                       "margen_s": params.get("separation_margin_seconds", 120),
                       "cola_s": params.get("separation_margin_seconds", 120)},
        "a_temporal": temporal,
        "b_cluster": {"ok": cluster_ok if cluster_known else None, "motivos": outcome.contamination_reasons,
                      "chaos_residual": [], "anotaciones_ajenas": []},
        "c_senal": {"ok": signal.get("ok", False), "metricas_fuera_de_banda": signal.get("fuera_de_banda", []),
                    "valores": signal.get("valores", {})},
        "verificado_utc": campaign.clock.now().isoformat().replace("+00:00", "Z"), "verificador": "runner"}
    if logs is not None:
        doc["c_logs_export"] = logs
    directory = private_case_dir(campaign, entry.case_id)
    public = Path(campaign.output_dir_cases).resolve()
    if directory.resolve() == public or public in directory.resolve().parents:
        raise ValueError("limpieza.json debe quedar fuera de los casos publicos")
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "limpieza.json").write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
