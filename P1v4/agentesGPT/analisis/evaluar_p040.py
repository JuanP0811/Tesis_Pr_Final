"""Evaluación F8 de la campaña p1-0.4.0 en el holdout RCAEval (docs/PREREGISTRO_P040.md).

El usuario autorizó abrir la verdad del holdout el 2026-12-05, con las dos repeticiones terminadas.

Lee directamente las carpetas campaign_p040_holdout_r{1,2}:
- estado del trabajo: último evento `finished` de state.jsonl;
- corridas: runs/<método>-<caso>-a<k>;
- condición de control: control/<corrida>/control.json.

Métricas de P-1 (Top-1, Top-3, MRR, calidad de la evidencia) iguales a las de evaluar_p032.py. Añade P-2
(protocolo de consultas), P-3 (costo por ronda) y la comparación exploratoria con p1-0.3.2. Escribe todo en
resultados_p040/evaluacion/.
"""
import json
import re
import sys
from collections import Counter
from pathlib import Path

import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

ROOT = Path(__file__).resolve().parents[1]
TESIS = ROOT.parents[1]
sys.path.insert(0, str(ROOT / "analisis"))
from egt_matching import service  # noqa: E402

OUT = ROOT / "resultados_p040" / "evaluacion"
GT_HOLDOUT = TESIS / "reps_egt_rcaeval" / "_privado" / "case_registry_24_holdout.json"
P032 = ROOT / "analisis" / "datos" / "por_corrida_holdout_p032.csv"
CAMPAIGNS = {1: ROOT / "campaign_p040_holdout_r1", 2: ROOT / "campaign_p040_holdout_r2"}
METHODS = ("b1", "p1")
REPS = (1, 2)
COLORS = {"b1": "#257de0", "p1": "#f47230"}
FAULT_MAP = {"cpu": "cpu", "mem": "memory", "delay": "network_delay", "loss": "network_loss"}
SEED, BOOT = 20261205, 10000
SERVICES = ("adservice", "cartservice", "checkoutservice", "currencyservice", "emailservice", "frontend",
            "paymentservice", "productcatalogservice", "recommendationservice", "shippingservice", "redis-cart",
            "redis", "frontendservice")


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def holdout_truth():
    cases = load(GT_HOLDOUT)["cases"]
    return pd.DataFrame([{"case": c["case_id"], "gt_service": service(c["service"]), "gt_fault": c["fault"],
                          "gt_rep": c["rep"]} for c in cases]).set_index("case")


# ------------------------------------------------------------------------------------------- corridas
def job_states(campaign):
    """Último evento `finished` y lista de carpetas por trabajo."""
    state, folders = {}, {}
    for line in (campaign / "state.jsonl").read_text(encoding="utf-8").splitlines():
        ev = json.loads(line)
        if ev.get("event") == "started":
            folders.setdefault(ev["job"], []).append(ROOT / ev["folder"].replace("\\", "/"))
        elif ev.get("event") == "finished":
            state[ev["job"]] = ev["category"]
    return state, folders


def omitted_tokens(run):
    total, sessions, cut = 0, 0, 0
    for m in run.glob("private/**/codex-session-metrics.json"):
        d = load(m)
        sessions += 1
        total += d.get("tokens_omitted") or 0
        cut += 1 if d.get("exec_outputs_truncated") else 0
    return total, sessions, cut


def rounds_of(run):
    """Rondas de consulta de P1: del artefacto si la corrida se aceptó, si no del registro privado."""
    for p in (run / "artifacts" / "consultas.json", run / "private" / "p1" / "consultas" / "rondas.json"):
        if p.exists():
            return load(p)
    return None


def phases_of(run):
    ex = run / "artifacts" / "execution.json"
    if ex.exists():
        return load(ex).get("phases", {})
    ph = run / "private" / "p1" / "phases.json"
    if ph.exists():
        return {p.get("role") or p.get("slot") or str(i): p for i, p in enumerate(load(ph).get("phases", []))}
    return {}


def run_rows(rep, gt):
    campaign = CAMPAIGNS[rep]
    state, folders = job_states(campaign)
    rows = []
    for method in METHODS:
        for case in gt.index:
            job = f"{method}/{case}"
            cat = state[job]
            run = folders[job][-1]
            accepted = cat in ("accepted", "accepted_degraded")
            art = run / "artifacts"
            if accepted:
                diag = load(art / "diagnosis.json")
                package = {e["evidence_id"]: e for e in load(art / "evidence-package.json")["evidences"]}
                ex = load(art / "execution.json")
            else:
                raw = run / ("private/launcher/diagnosis.raw.json" if method == "b1" else "")
                diag = load(raw) if method == "b1" and raw.exists() else {"ranking": [], "status": "rejected"}
                package, ex = {}, {}
            rounds = rounds_of(run) if method == "p1" else None
            if method == "p1" and not accepted and rounds and rounds["rondas"][-1].get("ranking"):
                diag = {"ranking": rounds["rondas"][-1]["ranking"], "status": "rejected"}
            ranking = [service(r["service"]) for r in diag.get("ranking", [])]
            top = diag["ranking"][0] if diag.get("ranking") else None
            truth = gt.loc[case, "gt_service"]
            rank = ranking.index(truth) + 1 if truth in ranking else None
            interp = {i["evidence_id"]: i for i in diag.get("evidence_interpretations", [])}
            cites = top["evidence_ids"] if (top and accepted) else []
            ents = [service(package[e]["entity"]["name"]) for e in cites if e in package]
            omitted, sessions, cut = omitted_tokens(run)
            usage = ex.get("usage") or {}
            r0 = [service(x["service"]) for x in rounds["rondas"][0].get("ranking", [])] if rounds else []
            n_cons = sum(len(r.get("aceptadas", [])) for r in rounds["rondas"]) if rounds else None
            ctrl_file = campaign / "control" / run.name / "control.json"
            ctrl = load(ctrl_file) if ctrl_file.exists() else None
            ctrl_rank = [service(x["service"]) for x in ctrl.get("ranking", [])] if ctrl else []
            rows.append({
                "rep": rep, "method": method, "case": case, "state": cat, "attempts": len(folders[job]),
                "run": run.name, "accepted": accepted, "status": diag.get("status"),
                "ranking": ranking, "pred_top1": ranking[0] if ranking else None,
                "pred_fault": (top or {}).get("failure_type"),
                "raw_rank": rank, "rank": rank if accepted else None,
                "n_cites": len(cites) if accepted else None,
                "cites_truth": (truth in ents) if accepted else None,
                "pertinence": (sum(e == ranking[0] for e in ents) / len(ents)) if accepted and ents else None,
                "evidence_precision": (sum(e == truth for e in ents) / len(ents)) if accepted and ents else None,
                "direct_share": (sum(interp.get(e, {}).get("inference_level") == "direct" for e in cites) / len(cites))
                if accepted and cites else None,
                "input_tokens": usage.get("input_tokens"), "cached_input_tokens": usage.get("cached_input_tokens"),
                "output_tokens": usage.get("output_tokens"), "tool_calls": ex.get("tool_calls"),
                "seconds": ex.get("wall_clock_seconds") or ex.get("elapsed_seconds"),
                "tokens_omitted": omitted, "sessions": sessions, "sessions_cut": cut,
                "forced_roles": ",".join(ex.get("forced_roles", []) or []),
                "rca_fallback": (rounds or {}).get("rca_fallback"),
                "n_rondas": len(rounds["rondas"]) if rounds else None,
                "rondas_con_consultas": sum(bool(r.get("aceptadas")) for r in rounds["rondas"]) if rounds else None,
                "consultas_aceptadas": n_cons,
                "consultas_rechazadas": sum(len(r.get("rechazadas", [])) for r in rounds["rondas"]) if rounds else None,
                "top1_r0": r0[0] if r0 else None, "r0_ranking": r0,
                "top1_por_ronda": [service(r["ranking"][0]["service"]) if r.get("ranking") else None
                                   for r in rounds["rondas"]] if rounds else None,
                "control_top1": ctrl_rank[0] if ctrl_rank else None, "control_ranking": ctrl_rank,
                "control_status": ctrl.get("status") if ctrl else None,
                "control_input_tokens": (ctrl.get("usage") or {}).get("input_tokens") if ctrl else None,
                "control_seconds": ctrl.get("elapsed_seconds") if ctrl else None,
            })
    df = pd.DataFrame(rows).join(gt, on="case")
    df["fault_true"] = df["gt_fault"].map(FAULT_MAP)
    for k in (1, 3):
        df[f"top{k}"] = df["rank"].apply(lambda r: r is not None and not pd.isna(r) and r <= k)
        df[f"raw_top{k}"] = df["raw_rank"].apply(lambda r: r is not None and not pd.isna(r) and r <= k)
    df["rr"] = df["rank"].apply(lambda r: 0.0 if r is None or pd.isna(r) else 1 / r)
    df["r0_top1"] = df["top1_r0"].notna() & (df["top1_r0"] == df["gt_service"])
    df["r0_top3"] = df.apply(lambda r: r["gt_service"] in (r["r0_ranking"] or [])[:3], axis=1)
    df["control_ok"] = df.apply(lambda r: None if r["control_top1"] is None else r["control_top1"] == r["gt_service"],
                                axis=1)
    return df


# ------------------------------------------------------------------------------------------- consultas
SERVICE_RE = re.compile(r"\b(" + "|".join(sorted(SERVICES, key=len, reverse=True)) + r")\b", re.IGNORECASE)


def origin(text, candidates):
    """Servicio de origen nombrado por una hipótesis: el primero tras «origen», si no el primero mencionado."""
    text = text or ""
    low = text.lower()
    pos = low.find("origen")
    hits = [(m.start(), service(m.group(1).lower())) for m in SERVICE_RE.finditer(text)]
    after = [s for p, s in hits if pos >= 0 and p > pos]
    if after:
        return after[0]
    if hits:
        return hits[0][1]
    return None


def question_rows(runs):
    rows = []
    for _, r in runs[runs.method == "p1"].iterrows():
        campaign = CAMPAIGNS[r.rep]
        run = campaign / "runs" / r.run
        rounds = rounds_of(run)
        if not rounds:
            continue
        rr = rounds["rondas"]
        for i, rnd in enumerate(rr):
            verdicts = {}
            for info in (rnd.get("respuestas") or {}).values():
                verdicts.update(info.get("veredictos", {}))
            nxt = rr[i + 1] if i + 1 < len(rr) else None
            next_top = service(nxt["ranking"][0]["service"]) if nxt and nxt.get("ranking") else None
            if nxt is None and r.accepted and r.pred_top1:
                next_top = r.pred_top1
            for q in rnd.get("aceptadas", []):
                o = q["original"]
                a = origin(o.get("hipotesis_a"), o.get("servicios"))
                b = origin(o.get("hipotesis_b"), o.get("servicios"))
                v = verdicts.get(q["pregunta_id"], "sin_respuesta")
                truth = r.gt_service
                if a == truth and b != truth:
                    truth_side = "a"
                elif b == truth and a != truth:
                    truth_side = "b"
                elif a == b:
                    truth_side = "mismo_origen"
                else:
                    truth_side = "ninguna"
                supported = {"apoya_a": a, "apoya_b": b}.get(v)
                rows.append({"rep": r.rep, "case": r.case, "run": r.run, "accepted": r.accepted, "ronda": rnd["ronda"],
                             "pregunta_id": q["pregunta_id"], "para": q["para"], "invertida": q.get("invertida"),
                             "origen_a": a, "origen_b": b, "gt_service": truth, "verdad_en": truth_side,
                             "veredicto": v, "apoya": supported,
                             "top1_antes": service(rnd["ranking"][0]["service"]) if rnd.get("ranking") else None,
                             "top1_despues": next_top,
                             "hipotesis_a": o.get("hipotesis_a"), "hipotesis_b": o.get("hipotesis_b")})
    return pd.DataFrame(rows)


# ------------------------------------------------------------------------------------------- agregación
def bootstrap_diff(df, col, rng):
    """Diferencia B1 - P1 de la media de `col`; remuestrea casos con sus repeticiones."""
    piv = df.pivot_table(index="case", columns="method", values=col, aggfunc="mean").astype(float)
    obs = piv["b1"].mean() - piv["p1"].mean()
    idx = rng.integers(0, len(piv), size=(BOOT, len(piv)))
    diffs = piv["b1"].values[idx].mean(axis=1) - piv["p1"].values[idx].mean(axis=1)
    lo, hi = np.percentile(diffs, [2.5, 97.5])
    return obs, lo, hi


def metric_table(df, cols, rng):
    rows = []
    for col in cols:
        d = df.copy()
        d[col] = d[col].astype(float)
        pooled = d.groupby("method")[col].mean()
        reps = d.pivot_table(index="rep", columns="method", values=col, aggfunc="mean")
        obs, lo, hi = bootstrap_diff(d, col, rng)
        rows.append({"métrica": col, "B1": pooled["b1"], "P1 v4": pooled["p1"],
                     "B1 por rep": " / ".join(f"{v:.3f}" for v in reps["b1"]),
                     "P1 por rep": " / ".join(f"{v:.3f}" for v in reps["p1"]),
                     "dif B1-P1": obs, "IC95 bajo": lo, "IC95 alto": hi})
    return pd.DataFrame(rows).set_index("métrica")


def transitions(before, after):
    t = Counter()
    for b, a in zip(before, after):
        t[("acierto" if b else "error") + "→" + ("acierto" if a else "error")] += 1
    keys = ["acierto→acierto", "acierto→error", "error→acierto", "error→error"]
    s = pd.Series({k: t.get(k, 0) for k in keys})
    s["efecto neto"] = s["error→acierto"] - s["acierto→error"]
    s["n"] = int(sum(t.values()))
    return s


def fault_summary(d):
    emitted = d[d["accepted"] & d["pred_fault"].notna() & (d["pred_fault"] != "unknown")]
    hit = d[d["top1"]]
    return pd.Series({"corridas": len(d), "tipo emitido (≠unknown)": len(emitted),
                      "tipo correcto": int((emitted["pred_fault"] == emitted["fault_true"]).sum()),
                      "aciertos de servicio": len(hit),
                      "tipo correcto | servicio correcto": int((hit["pred_fault"] == hit["fault_true"]).sum())})


def round_cost(runs):
    rows = []
    for _, r in runs[runs.method == "p1"].iterrows():
        run = CAMPAIGNS[r.rep] / "runs" / r.run
        for name, ph in phases_of(run).items():
            m = re.search(r"\.r(\d+)$", name)
            u = ph.get("usage") or {}
            rows.append({"rep": r.rep, "case": r.case, "accepted": r.accepted, "fase": name,
                         "ronda": int(m.group(1)) if m else 0, "rol": name.split(".")[0],
                         "input_tokens": u.get("input_tokens", 0), "output_tokens": u.get("output_tokens", 0),
                         "tool_calls": ph.get("tool_calls", 0), "seconds": ph.get("elapsed_seconds") or 0})
    return pd.DataFrame(rows)


# ------------------------------------------------------------------------------------------------ gráficas
def style(ax):
    ax.spines[["top", "right"]].set_visible(False)
    ax.grid(axis="y", color="#e6e6e6", linewidth=0.8)
    ax.set_axisbelow(True)


def plot_topk(H, p032, path):
    fig, ax = plt.subplots(figsize=(7.5, 3.8))
    groups = [("Top-1", "top1"), ("Top-3", "top3")]
    series = [("B1 (0.4.0)", H[H.method == "b1"], COLORS["b1"]), ("P1 v4", H[H.method == "p1"], COLORS["p1"]),
              ("P1 0.3.2", p032[p032.method == "p1"], "#bdbdbd")]
    w = 0.26
    for i, (label, d, c) in enumerate(series):
        xs = [j + (i - 1) * (w + 0.02) for j in range(len(groups))]
        vals = [d[k].astype(float).mean() for _, k in groups]
        ax.bar(xs, vals, w, color=c, label=label)
        for x, (_, k), v in zip(xs, groups, vals):
            rv = d.groupby("rep")[k].mean()
            ax.plot([x, x], [rv.min(), rv.max()], color="#191919", linewidth=1)
            ax.text(x, rv.max() + 0.02, f"{v:.2f}", ha="center", va="bottom", fontsize=8)
    ax.set_xticks(range(len(groups)), [g for g, _ in groups])
    ax.set_ylim(0, 1.12)
    ax.set_ylabel("Proporción de corridas (rechazo = fallo)")
    ax.set_title("Holdout RCAEval (24 casos); la línea marca el rango entre repeticiones", loc="left", fontsize=10)
    style(ax)
    ax.legend(frameon=False, loc="lower left", fontsize=8)
    plt.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)


def plot_stability(H, p032, path):
    t = H.pivot_table(index="case", columns="method", values="top1", aggfunc="sum").astype(int)
    t["p032"] = p032[p032.method == "p1"].groupby("case")["top1"].sum().astype(int)
    t = t.join(H.groupby("case")[["gt_service", "gt_fault"]].first()).sort_values(["gt_service", "gt_fault"])
    fig, ax = plt.subplots(figsize=(6.6, 0.28 * len(t) + 1.2))
    data = np.column_stack([t["b1"] / 2, t["p1"] / 2, t["p032"] / 3])
    ax.imshow(data, cmap="Blues", vmin=0, vmax=1, aspect="auto")
    for i in range(len(t)):
        for j, (col, n) in enumerate((("b1", 2), ("p1", 2), ("p032", 3))):
            v = int(t[col].iloc[i])
            ax.text(j, i, f"{v}/{n}", ha="center", va="center", fontsize=8, color="#ffffff" if v == n else "#191919")
    ax.set_xticks([0, 1, 2], ["B1", "P1 v4", "P1 0.3.2"])
    ax.set_yticks(range(len(t)), [f"{c} {s} {f}" for c, s, f in zip(t.index, t.gt_service, t.gt_fault)], fontsize=7)
    ax.set_title("Aciertos Top-1 por caso", loc="left", fontsize=10)
    ax.tick_params(length=0)
    for s in ax.spines.values():
        s.set_visible(False)
    plt.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)


# ----------------------------------------------------------------------------------------------------- main
def main():
    OUT.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(SEED)
    gt = holdout_truth()
    assert len(gt) == 24
    H = pd.concat([run_rows(r, gt) for r in REPS], ignore_index=True)
    assert len(H) == 96
    Q = question_rows(H)
    C = round_cost(H)
    H.to_csv(OUT / "por_corrida.csv", index=False)
    Q.to_csv(OUT / "consultas.csv", index=False)
    C.to_csv(OUT / "costo_por_fase.csv", index=False)

    p032 = pd.read_csv(P032)
    for col in ("top1", "top3"):
        p032[col] = p032[col].astype(str).eq("True")

    rep = {}
    # P-1.
    rep["P1_rank"] = metric_table(H, ["top1", "top3", "rr", "raw_top1", "accepted"], rng)
    acc = H[H.accepted]
    hit = acc[acc.top1]
    ev = []
    for m in METHODS:
        a, h = acc[acc.method == m], hit[hit.method == m]
        ev.append(pd.Series({"aceptadas": len(a), "cita la verdad (todas)": a.cites_truth.mean(),
                             "cita la verdad (aciertos)": h.cites_truth.mean(),
                             "pertinencia en aciertos": h.pertinence.mean(),
                             "precisión de evidencia": a.evidence_precision.mean(),
                             "interpretación directa": a.direct_share.mean(), "citas promedio": a.n_cites.mean()},
                            name=m.upper()))
    rep["P1_evidencia"] = pd.concat(ev, axis=1)
    est = H.pivot_table(index="case", columns="method", values="top1", aggfunc="sum").astype(int)
    est = est.join(gt[["gt_service", "gt_fault"]])
    est["p032_P1_de3"] = p032[p032.method == "p1"].groupby("case")["top1"].sum().astype(int)
    est["p032_B1_de3"] = p032[p032.method == "b1"].groupby("case")["top1"].sum().astype(int)
    rep["P1_estabilidad_por_caso"] = est
    rep["P1_estabilidad_resumen"] = pd.DataFrame({m: est[m].value_counts().reindex([0, 1, 2], fill_value=0)
                                                  for m in METHODS}).rename(index=lambda k: f"{k}/2")
    rep["P1_estados"] = pd.crosstab([H.method, H.rep], H.state)

    # Secundarias.
    rep["sec_tipo_falla"] = H.groupby("method").apply(fault_summary, include_groups=False).T
    rep["sec_por_servicio"] = H.pivot_table(index="gt_service", columns="method", values=["top1", "top3"], aggfunc="mean")
    rep["sec_por_falla"] = H.pivot_table(index="gt_fault", columns="method", values=["top1", "top3"], aggfunc="mean")
    rep["sec_abstenciones"] = H[H.status == "abstained"].groupby("method").size().to_frame("abstenciones")
    pred = H.copy()
    pred["pred"] = pred.apply(lambda r: r["pred_top1"] if r["accepted"] else "(rechazado)", axis=1)
    for m in METHODS:
        rep[f"sec_confusion_{m}"] = pd.crosstab(pred[pred.method == m]["gt_service"], pred[pred.method == m]["pred"])

    # P-2.
    P = H[H.method == "p1"].copy()
    PA = P[P.accepted]
    rep["P2_uso"] = pd.Series({
        "corridas P1": len(P), "aceptadas": len(PA),
        "aceptadas con consultas": int((PA.consultas_aceptadas > 0).sum()),
        "consultas aceptadas por corrida aceptada (media)": PA.consultas_aceptadas.mean(),
        "rondas con consultas (media)": PA.rondas_con_consultas.mean(),
        "consultas rechazadas (total)": int(P.consultas_rechazadas.fillna(0).sum()),
        "rca_fallback": int(P.rca_fallback.notna().sum()),
        "especialistas forzados": int((P.forced_roles != "").sum()),
        "controles ejecutados": int(P.control_top1.notna().sum()),
    }).to_frame("valor")
    if len(Q):
        rep["P2_destinos_veredictos"] = pd.crosstab(Q.para, Q.veredicto, margins=True)
        rep["P2_verdad_en_hipotesis"] = pd.crosstab(Q.para, Q.verdad_en, margins=True)
    # Transiciones: corridas aceptadas con consultas (las que tienen control).
    W = PA[PA.consultas_aceptadas > 0]
    rep["P2_transicion_final"] = transitions(W.r0_top1, W.top1).to_frame("r0 → final")
    Wc = W[W.control_ok.notna()]
    rep["P2_transicion_vs_control"] = pd.concat([transitions(Wc.r0_top1, Wc.top1).rename("r0 → final (P1 v4)"),
                                                 transitions(Wc.r0_top1, Wc.control_ok.astype(bool)).rename(
                                                     "r0 → control (sin respuestas)")], axis=1)
    rep["P2_transicion_todas_aceptadas"] = transitions(PA.r0_top1, PA.top1).to_frame("r0 → final, todas las aceptadas")
    rep["P2_top1_global"] = pd.Series({
        "Top-1 ronda 0, las 48 corridas P1": P.r0_top1.mean(),
        "Top-1 final P1 v4 (rechazo = fallo)": P.top1.mean(),
        "Top-1 ronda 0, solo aceptadas": PA.r0_top1.mean(),
        "Top-1 final, solo aceptadas": PA.top1.mean(),
        "Top-1 control, corridas con control": Wc.control_ok.astype(float).mean(),
        "Top-1 ronda 0, corridas con control": Wc.r0_top1.mean(),
        "Top-1 final, corridas con control": Wc.top1.mean(),
    }).to_frame("valor")
    rej = P[~P.accepted]
    rep["P2_rechazadas"] = rej[["rep", "case", "gt_service", "top1_por_ronda", "n_rondas"]].assign(
        r0_acierta=rej.r0_top1, raw_final_acierta=rej.raw_top1)
    if len(Q):
        disc = Q[Q.verdad_en.isin(["a", "b"])]
        rel = []
        for para, d in list(disc.groupby("para")) + [("todos", disc)]:
            ans = d[d.veredicto.isin(["apoya_a", "apoya_b", "ambas", "ninguna", "no_observable"])]
            ab = d[d.veredicto.isin(["apoya_a", "apoya_b"])]
            correct = (ab.veredicto.str[-1] == ab.verdad_en).sum()
            rel.append(pd.Series({"preguntas con la verdad en una hipótesis": len(d), "respondidas": len(ans),
                                  "apoya la verdad": int(correct), "apoya la falsa": int(len(ab) - correct),
                                  "ambas/ninguna/no_observable": int(len(ans) - len(ab)),
                                  "fiabilidad (sobre respondidas)": correct / len(ans) if len(ans) else float("nan"),
                                  "fiabilidad (sobre veredictos A/B)": correct / len(ab) if len(ab) else float("nan")},
                                 name=para))
        rep["P2_fiabilidad"] = pd.concat(rel, axis=1)
        sup = Q[Q.apoya.notna() & Q.top1_despues.notna()]
        fol = []
        for para, d in list(sup.groupby("para")) + [("todos", sup)]:
            fol.append(pd.Series({"veredictos A/B con ronda siguiente": len(d),
                                  "Top-1 siguiente = apoyado": int((d.apoya == d.top1_despues).sum()),
                                  "seguimiento": (d.apoya == d.top1_despues).mean(),
                                  "apoyado ≠ Top-1 previo": int((d.apoya != d.top1_antes).sum()),
                                  "de esos, el rca cambia al apoyado": int(((d.apoya != d.top1_antes)
                                                                            & (d.apoya == d.top1_despues)).sum())},
                                 name=para))
        rep["P2_seguimiento"] = pd.concat(fol, axis=1)
        rep["P2_origen_no_extraido"] = pd.Series({"hipótesis sin origen reconocido":
                                                  int(Q.origen_a.isna().sum() + Q.origen_b.isna().sum()),
                                                  "preguntas con mismo origen en A y B": int((Q.verdad_en == "mismo_origen").sum())}
                                                 ).to_frame("n")

    # P-3.
    rep["P3_costo_mediana"] = acc.groupby("method")[["input_tokens", "cached_input_tokens", "output_tokens",
                                                       "tool_calls", "seconds"]].median().T
    rep["P3_costo_total"] = H.groupby("method")[["input_tokens", "output_tokens", "seconds"]].sum().T
    if len(C):
        CA = C[C.accepted]
        per_run = CA.groupby(["rep", "case", "ronda"])[["input_tokens", "output_tokens", "tool_calls", "seconds"]].sum()
        rep["P3_por_ronda_media"] = per_run.groupby("ronda").agg(["mean", "count"])
        rep["P3_por_rol_y_ronda"] = CA.groupby(["ronda", "rol"])[["input_tokens", "seconds"]].sum()
    rep["P3_control"] = P[["control_input_tokens", "control_seconds"]].describe()

    # Exploratorio vs p1-0.3.2.
    comp = pd.DataFrame({
        "p1-0.3.2 (3 rep)": [p032[p032.method == "b1"].top1.mean(), p032[p032.method == "p1"].top1.mean(),
                             p032[p032.method == "b1"].top3.mean(), p032[p032.method == "p1"].top3.mean()],
        "p1-0.4.0 (2 rep)": [H[H.method == "b1"].top1.mean(), H[H.method == "p1"].top1.mean(),
                             H[H.method == "b1"].top3.mean(), H[H.method == "p1"].top3.mean()]},
        index=["B1 Top-1", "P1 Top-1", "B1 Top-3", "P1 Top-3"])
    rep["exploratorio_vs_p032"] = comp
    p032_p1 = p032[p032.method == "p1"].groupby("case").top1.mean()
    v4 = H[H.method == "p1"].groupby("case").top1.mean()
    r0 = H[H.method == "p1"].groupby("case").r0_top1.mean()
    rep["exploratorio_por_caso_p1"] = pd.DataFrame({"P1 0.3.2": p032_p1, "P1 v4 ronda 0": r0, "P1 v4 final": v4}).join(
        gt[["gt_service", "gt_fault"]])

    plot_topk(H, p032, OUT / "topk.png")
    plot_stability(H, p032, OUT / "estabilidad.png")

    pd.set_option("display.width", 250, "display.max_columns", 30, "display.max_rows", 300, "display.max_colwidth", 60)
    with open(OUT / "tablas.txt", "w", encoding="utf-8") as stream:
        for name, table in rep.items():
            stream.write(f"## {name}\n\n{table.to_string(float_format=lambda v: f'{v:.3f}')}\n\n")
    print((OUT / "tablas.txt").read_text(encoding="utf-8"))


if __name__ == "__main__":
    main()
