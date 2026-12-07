"""Scorer del B0 unico (diagnoses_mm) contra la verdad de campana. Reglas: b0_campana/ANEXO_2_EVALUACION_B0.md (+ ANEXO_EVALUACION_B0.md).

Uso: python -B evaluar_b0_oficial.py --run-dir RUN --truth-dir INYECCIONES --out-dir OUT   (OUT no debe existir)
Lee: RUN/diagnoses_mm/diagnoses/*.diagnosis.json, RUN/predictions/*.prediction.json y los dos .jsonl de verdad. Solo escribe en OUT.
"""
import argparse, json, sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from evaluar_b0 import (load, load_truth, variant_from_diagnosis, norm_bands, rate, mean, score_variant)  # noqa: E402

TRUTH_TO_AGENT = {"oom": "oom_killed", "crashloop": "crash_loop", "cpu": "cpu", "memory": "memory",
                  "delay": "network_delay", "loss": "network_loss"}


def diag_score(d, svc, ttype):
    expected = TRUTH_TO_AGENT[ttype]
    status, root = d["status"], d.get("root_cause") or {}
    service_hit = status in ("diagnosed", "localized_only") and root.get("service") == svc
    type_hit = service_hit and root.get("type") == expected
    tied = status == "abstained" and d.get("abstention_reason") == "TOP_BAND_TIE"
    cands = d.get("candidates", []) if tied else []
    return {"status": status, "service_hit": service_hit, "type_hit": type_hit,
            "strict_hit": service_hit and type_hit and status == "diagnosed", "abstained": status == "abstained",
            "candidate_hit": any(c["service"] == svc for c in cands),
            "candidate_type_hit": any(c["service"] == svc and c.get("type") == expected for c in cands)}


def main(argv=None):
    ap = argparse.ArgumentParser()
    for a in ("run-dir", "truth-dir", "out-dir"):
        ap.add_argument("--" + a, required=True)
    args = ap.parse_args(argv)
    out, run = Path(args.out_dir), Path(args.run_dir)
    if out.exists() or not out.parent.is_dir():
        print("OUT existe o su padre no existe", file=sys.stderr)
        return 2
    truth = load_truth(args.truth_dir)
    ids = sorted(truth)
    assert ids == [f"case-{i}" for i in range(2001, 2030)], "la verdad no cubre exactamente 2001..2029"
    assert all(t["type"] in TRUTH_TO_AGENT for t in truth.values()), "tipo de verdad sin correspondencia"
    diag = {c: load(run / "diagnoses_mm" / "diagnoses" / f"{c}.diagnosis.json") for c in ids}
    pred = {c: load(run / "predictions" / f"{c}.prediction.json") for c in ids}
    rows = []
    for c in ids:
        t = truth[c]
        r = {"case_id": c, "true_service": t["service"], "true_type": t["type"], "group": "red" if t["type"] in ("delay", "loss") else "recursos_contenedor"}
        variants = {"b0": variant_from_diagnosis(diag[c]), "ablacion_metricas": pred[c]["variants"]["b0_core"],
                    "ablacion_metricas_k8s": pred[c]["variants"]["b0_k8s"]}
        for name, v in variants.items():
            for k, val in score_variant(v, t["service"]).items():
                r[f"{name}.{k}"] = val
        for k, val in diag_score(diag[c], t["service"], t["type"]).items():
            r[f"b0.diag.{k}"] = val
        rc = diag[c].get("root_cause") or {}
        r["b0.diag.reason"] = diag[c].get("abstention_reason")
        r["b0.diag.pred_service"], r["b0.diag.pred_type"] = rc.get("service"), rc.get("type")
        r["b0.diag.top_band_size"] = len(diag[c]["top_band_services"])
        rows.append(r)
    subsets = {"todos_29": rows, "recursos_contenedor_17": [r for r in rows if r["group"] == "recursos_contenedor"],
               "red_12": [r for r in rows if r["group"] == "red"]}
    data = {"reglas": "b0_campana/ANEXO_2_EVALUACION_B0.md", "bootstrap": {"resamples": 10000, "seed": 17, "unit": "caso", "ci": "percentil 95%"},
            "localizacion": {}, "diagnostico_b0": {}, "pareado_b0_vs_ablacion_metricas_k8s": {}, "abstencion_b0": {}, "por_tipo_verdadero": {}}
    for sname, sub in subsets.items():
        data["localizacion"][sname] = {}
        for v in ("b0", "ablacion_metricas", "ablacion_metricas_k8s"):
            data["localizacion"][sname][v] = {
                "top_band_hit": rate(sub, f"{v}.top_band_hit"), "top1_strict": rate(sub, f"{v}.top1_strict"),
                "top3_optimistic": rate(sub, f"{v}.top3_optimistic"), "top3_pessimistic": rate(sub, f"{v}.top3_pessimistic"),
                "abstained": rate(sub, f"{v}.abstained"), "mrr_expected": mean(sub, f"{v}.mrr_expected"), "expected_rank": mean(sub, f"{v}.expected_rank"),
                "top_band_size_dist": dict(sorted(Counter(r[f"{v}.top_band_size"] for r in sub).items()))}
        data["diagnostico_b0"][sname] = {k: rate(sub, f"b0.diag.{k}") for k in ("service_hit", "type_hit", "strict_hit", "abstained", "candidate_hit", "candidate_type_hit")}
        a, b = "ablacion_metricas_k8s.top1_strict", "b0.top1_strict"
        data["pareado_b0_vs_ablacion_metricas_k8s"][sname] = {"solo_b0_acierta_top1_strict": sum(1 for r in sub if r[b] and not r[a]),
            "solo_ablacion_acierta_top1_strict": sum(1 for r in sub if r[a] and not r[b]), "ambos": sum(1 for r in sub if r[a] and r[b]),
            "ninguno": sum(1 for r in sub if not r[a] and not r[b]), "n": len(sub)}
    dg = [r for r in rows if r["b0.diag.status"] == "diagnosed"]
    data["abstencion_b0"] = {
        "por_motivo": dict(Counter(r["b0.diag.reason"] for r in rows if r["b0.diag.abstained"])),
        "NO_ELIGIBLE_por_tipo_verdadero": dict(Counter(r["true_type"] for r in rows if r["b0.diag.reason"] == "NO_ELIGIBLE_CANDIDATE")),
        "empate": {"n": sum(1 for r in rows if r["b0.diag.reason"] == "TOP_BAND_TIE"),
                   "servicio_verdadero_en_banda": sum(1 for r in rows if r["b0.diag.reason"] == "TOP_BAND_TIE" and r["b0.diag.candidate_hit"]),
                   "tamanos_banda": dict(sorted(Counter(r["b0.diag.top_band_size"] for r in rows if r["b0.diag.reason"] == "TOP_BAND_TIE").items()))},
        "diagnosticados": {"n": len(dg), "servicio_correcto": sum(1 for r in dg if r["b0.diag.service_hit"]), "servicio_y_tipo_correctos": sum(1 for r in dg if r["b0.diag.strict_hit"]),
                           "servicio_correcto_tipo_distinto": sum(1 for r in dg if r["b0.diag.service_hit"] and not r["b0.diag.type_hit"]),
                           "servicio_incorrecto": sum(1 for r in dg if not r["b0.diag.service_hit"])}}
    for ttype in sorted({r["true_type"] for r in rows}):
        sub = [r for r in rows if r["true_type"] == ttype]
        data["por_tipo_verdadero"][ttype] = {"n": len(sub), "diagnosticados": sum(1 for r in sub if r["b0.diag.status"] == "diagnosed"),
            "servicio_y_tipo_correctos": sum(1 for r in sub if r["b0.diag.strict_hit"]), "servicio_correcto": sum(1 for r in sub if r["b0.diag.service_hit"]),
            "abstenciones": sum(1 for r in sub if r["b0.diag.abstained"]), "servicio_verdadero_en_banda_superior": sum(1 for r in sub if r["b0.top_band_hit"])}
    out.mkdir()
    (out / "metrics.json").write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8")
    (out / "casos.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
