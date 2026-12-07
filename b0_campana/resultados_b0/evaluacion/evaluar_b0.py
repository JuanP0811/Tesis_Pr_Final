"""Scorer de B0 (core / k8s / dtf) contra la verdad de campana. Reglas: b0_campana/REGLAS_EVALUACION_B0.md (anexo 2026-11-16).

Uso: python -B evaluar_b0.py --run-dir RUN --diag-dir DIAG --dtf-dir DTF --truth-dir INYECCIONES --out-dir OUT   (OUT no debe existir)
Solo lee: predicciones y diagnosticos del run y los dos .jsonl de verdad. Solo escribe en OUT. No modifica ningun paquete de b0_campana.
"""
import argparse, json, random, sys
from collections import Counter
from pathlib import Path

B0 = Path(__file__).resolve().parents[2] / "b0_campana"
for sub in ("combine", "diagnose"):
    sys.path.insert(0, str(B0 / sub))
from b0_combine.scoring import score_variant          # noqa: E402
from b0_diagnose.scoring import score_diagnosis, TRUTH_TO_AGENT_TYPE  # noqa: E402

SEED, RESAMPLES = 17, 10000


def load(p):
    return json.load(open(p, encoding="utf-8"))


def load_truth(d):
    rows = {}
    for name in ("verdad_campana.jsonl", "verdad_delay_loss.jsonl"):
        for line in open(Path(d) / name, encoding="utf-8"):
            if line.strip():
                r = json.loads(line)
                assert r["case_id"] not in rows, "caso duplicado en la verdad"
                rows[r["case_id"]] = {"service": r["service"], "type": r["type"], "contaminado": r["contaminado"], "source": name}
    return rows


def variant_from_diagnosis(d):
    """Reconstruye {bands, unranked, n_ranked, n_services, selected_service} desde un diagnostico (top_band_services + alternatives)."""
    top = list(d["top_band_services"])
    bands = []
    if top:
        bands.append({"rank_min": 1, "rank_max": len(top), "services": sorted(top)})
    groups = {}
    for a in d["alternatives"]:
        groups.setdefault((a["rank_min"], a["rank_max"]), []).append(a["service"])
    bands += [{"rank_min": lo, "rank_max": hi, "services": sorted(s)} for (lo, hi), s in sorted(groups.items())]
    n_ranked = sum(len(b["services"]) for b in bands)
    return {"bands": bands, "unranked": sorted(d["unranked_services"]), "n_ranked": n_ranked,
            "n_services": n_ranked + len(d["unranked_services"]), "selected_service": top[0] if len(top) == 1 else None}


def norm_bands(v):
    return [(b["rank_min"], b["rank_max"], tuple(sorted(b["services"]))) for b in v["bands"]], tuple(sorted(v["unranked"]))


def diag_score(d, svc, ttype):
    """score_diagnosis congelado; tipo fuera de vocabulario => campos de tipo falsos por construccion."""
    in_vocab = ttype in TRUTH_TO_AGENT_TYPE
    s = score_diagnosis(d, svc, ttype if in_vocab else "cpu")
    if not in_vocab:
        s.update(type_hit=False, strict_hit=False, candidate_type_hit=False)
    s["in_vocab"] = in_vocab
    return s


def percentile(vals, q):
    v = sorted(vals)
    pos = (len(v) - 1) * q
    lo = int(pos)
    hi = min(lo + 1, len(v) - 1)
    return v[lo] + (v[hi] - v[lo]) * (pos - lo)


def boot_ci(values):
    n = len(values)
    if n == 0:
        return None
    rng = random.Random(SEED)
    means = [sum(values[rng.randrange(n)] for _ in range(n)) / n for _ in range(RESAMPLES)]
    return [round(percentile(means, 0.025), 4), round(percentile(means, 0.975), 4)]


def rate(rows, key):
    vals = [float(r[key]) for r in rows]
    k = int(sum(1 for r in rows if r[key] is True or (not isinstance(r[key], bool) and False)))
    return {"k": k, "n": len(vals), "rate": round(sum(vals) / len(vals), 4) if vals else None, "ci95": boot_ci(vals)}


def mean(rows, key):
    vals = [r[key] for r in rows]
    return {"n": len(vals), "mean": round(sum(vals) / len(vals), 4) if vals else None, "ci95": boot_ci(vals)}


def main(argv=None):
    ap = argparse.ArgumentParser()
    for a in ("run-dir", "diag-dir", "dtf-dir", "truth-dir", "out-dir"):
        ap.add_argument("--" + a, required=True)
    args = ap.parse_args(argv)
    out = Path(args.out_dir)
    if out.exists() or not out.parent.is_dir():
        print("OUT existe o su padre no existe", file=sys.stderr)
        return 2
    run, truth = Path(args.run_dir), load_truth(args.truth_dir)
    ids = sorted(truth)
    assert ids == [f"case-{i}" for i in range(2001, 2030)], "la verdad no cubre exactamente 2001..2029"
    diag = {c: load(Path(args.diag_dir) / "diagnoses" / f"{c}.diagnosis.json") for c in ids}
    dtf = {c: load(Path(args.dtf_dir) / "diagnoses" / f"{c}.diagnosis.json") for c in ids}
    pred = {c: load(run / "predictions" / f"{c}.prediction.json") for c in ids}

    # autoverificacion: bandas reconstruidas == bandas de la prediccion b0_k8s
    for c in ids:
        assert norm_bands(variant_from_diagnosis(diag[c])) == norm_bands(pred[c]["variants"]["b0_k8s"]), f"bandas no coinciden {c}"

    rows = []
    for c in ids:
        t = truth[c]
        r = {"case_id": c, "true_service": t["service"], "true_type": t["type"], "in_vocab": t["type"] in TRUTH_TO_AGENT_TYPE, "source": t["source"]}
        variants = {"b0_core": pred[c]["variants"]["b0_core"], "b0_k8s": pred[c]["variants"]["b0_k8s"], "b0_dtf": variant_from_diagnosis(dtf[c])}
        for name, v in variants.items():
            for k, val in score_variant(v, t["service"]).items():
                r[f"{name}.{k}"] = val
        for name, d in (("diag", diag[c]), ("dtf", dtf[c])):
            for k, val in diag_score(d, t["service"], t["type"]).items():
                r[f"{name}.{k}"] = val
            r[f"{name}.reason"] = d.get("abstention_reason")
            r[f"{name}.pred_service"] = (d.get("root_cause") or {}).get("service")
            r[f"{name}.pred_type"] = (d.get("root_cause") or {}).get("type")
        rows.append(r)

    subsets = {"todos_29": rows, "tipo_en_vocabulario_17": [r for r in rows if r["in_vocab"]], "red_delay_loss_12": [r for r in rows if not r["in_vocab"]]}
    data = {"reglas": "b0_campana/REGLAS_EVALUACION_B0.md (anexo 2026-11-16)", "bootstrap": {"resamples": RESAMPLES, "seed": SEED, "unit": "caso", "ci": "percentil 95%"},
            "localizacion": {}, "diagnostico": {}, "pareado_k8s_vs_dtf": {}, "abstencion": {}}
    for sname, sub in subsets.items():
        data["localizacion"][sname] = {}
        for v in ("b0_core", "b0_k8s", "b0_dtf"):
            data["localizacion"][sname][v] = {
                "top_band_hit": rate(sub, f"{v}.top_band_hit"), "top1_strict": rate(sub, f"{v}.top1_strict"),
                "top3_optimistic": rate(sub, f"{v}.top3_optimistic"), "top3_pessimistic": rate(sub, f"{v}.top3_pessimistic"),
                "abstained": rate(sub, f"{v}.abstained"), "mrr_expected": mean(sub, f"{v}.mrr_expected"), "expected_rank": mean(sub, f"{v}.expected_rank"),
                "top_band_size_dist": dict(sorted(Counter(r[f"{v}.top_band_size"] for r in sub).items()))}
        data["diagnostico"][sname] = {}
        for layer in ("diag", "dtf"):
            data["diagnostico"][sname][layer] = {k: rate(sub, f"{layer}.{k}") for k in ("service_hit", "type_hit", "strict_hit", "abstained", "candidate_hit", "candidate_type_hit")}
        a, b = ("b0_k8s.top1_strict", "b0_dtf.top1_strict")
        data["pareado_k8s_vs_dtf"][sname] = {"solo_dtf_acierta_top1_strict": sum(1 for r in sub if r[b] and not r[a]), "solo_k8s_acierta_top1_strict": sum(1 for r in sub if r[a] and not r[b]),
                                            "ambos": sum(1 for r in sub if r[a] and r[b]), "ninguno": sum(1 for r in sub if not r[a] and not r[b]), "n": len(sub)}
    for layer in ("diag", "dtf"):
        sub = rows
        data["abstencion"][layer] = {
            "por_motivo": dict(Counter(r[f"{layer}.reason"] for r in sub if r[f"{layer}.abstained"])),
            "NO_ELIGIBLE_por_tipo_verdadero": dict(Counter(r["true_type"] for r in sub if r[f"{layer}.reason"] == "NO_ELIGIBLE_CANDIDATE")),
            "empate_servicio_verdadero_en_banda": {"k": sum(1 for r in sub if r[f"{layer}.reason"] == "TOP_BAND_TIE" and r[f"{layer}.candidate_hit"]),
                                                   "n": sum(1 for r in sub if r[f"{layer}.reason"] == "TOP_BAND_TIE")}}
        # servicios diagnosticados y errores de servicio (agregado)
        dg = [r for r in sub if r[f"{layer}.status"] == "diagnosed"]
        data["abstencion"][layer]["diagnosticados"] = {"n": len(dg), "servicio_correcto": sum(1 for r in dg if r[f"{layer}.service_hit"]),
                                                       "tipo_correcto_en_vocabulario": sum(1 for r in dg if r["in_vocab"] and r[f"{layer}.type_hit"]),
                                                       "diagnosticados_en_vocabulario": sum(1 for r in dg if r["in_vocab"])}
    out.mkdir()
    (out / "metrics.json").write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8")
    (out / "casos.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8")
    print(json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
