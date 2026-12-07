"""Evaluación de la campaña p1-0.3.2 (docs/PREREGISTRO_P032_RCAEVAL.md), autorizada por el usuario el 2026-12-03.

Reutiliza sin cambios las métricas de los cuadernos anteriores:
- holdout: analisis/evaluacion_holdout_rcaeval.ipynb;
- EGT12: analisis/evaluacion_egt12.ipynb y analisis/egt_matching.py.

Añade lo que fija el preregistro para 3 repeticiones:
- proporción sobre todas las corridas;
- valor por repetición y su rango;
- aciertos por caso sobre 3;
- intervalo bootstrap de la diferencia, que remuestrea casos con sus repeticiones juntas.

Además, como análisis exploratorios:
- la relación entre el recorte de Codex y el acierto;
- la comparación con p1-0.3.1.

Escribe todo en resultados_p032/evaluacion/.
"""
import hashlib
import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

ROOT = Path(__file__).resolve().parents[1]
TESIS = ROOT.parents[1]
sys.path.insert(0, str(ROOT / "analisis"))
from egt_matching import FAULT_SIGNALS, annotation_matches, best_label, service  # noqa: E402

RES = ROOT / "resultados_p032"
OUT = RES / "evaluacion"
GT_HOLDOUT = TESIS / "reps_egt_rcaeval" / "_privado" / "case_registry_24_holdout.json"
EGT_DIR = TESIS / "resultados_egt_12_casos" / "evaluator_private"
METHODS = ("b1", "p1")
REPS = (1, 2, 3)
COLORS = {"b1": "#257de0", "p1": "#f47230"}
FAULT_MAP = {"cpu": "cpu", "mem": "memory", "delay": "network_delay", "loss": "network_loss"}
SEED, BOOT = 20261203, 10000


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


# ------------------------------------------------------------------------------------------------ verdad
def holdout_truth():
    cases = load(GT_HOLDOUT)["cases"]
    return pd.DataFrame([{"case": c["case_id"], "gt_service": service(c["service"]), "gt_fault": c["fault"],
                          "gt_rep": c["rep"]} for c in cases]).set_index("case")


def egt_truth():
    registry = {c["case_id"]: c for c in load(EGT_DIR / "case_registry_12_casos.json")["cases"]}
    manifest = load(EGT_DIR / "MANIFEST_EGT_FINAL_v1.0.json")["cases"]
    egt = {}
    for case in registry:
        raw = (EGT_DIR / manifest[case]["file"]).read_bytes()
        assert hashlib.sha256(raw.replace(b"\r\n", b"\n")).hexdigest() == manifest[case]["sha256"], case
        egt[case] = json.loads(raw.decode("utf-8"))
    gt = pd.DataFrame([{"case": c, "gt_service": service(r["root_cause_service"]), "gt_fault": r["fault"]}
                       for c, r in registry.items()]).set_index("case")
    gt["base_rate"] = [sum(a["egt_label"] in ("Required", "Supporting") for a in egt[c]["annotations"])
                       / len(egt[c]["annotations"]) for c in gt.index]
    return gt, egt


# ------------------------------------------------------------------------------------------- corridas
def run_files(results, method, case):
    """Estado, diagnóstico, paquete, ejecución y carpeta del último intento de un trabajo."""
    base = results / method / "casos" / case
    reg = load(base / "registro.json")
    run = ROOT / reg["attempts"][-1]["folder"]
    accepted = reg["state"] == "accepted"
    if accepted:
        diag = load(base / "diagnosis.json")
        package = {e["evidence_id"]: e for e in load(base / "evidence-package.json")["evidences"]}
        execution = load(base / "execution.json")
    else:
        raw = run / ("private/launcher/diagnosis.raw.json" if method == "b1" else "private/p1/rca/launcher/output.raw.json")
        diag = load(raw) if raw.exists() else {"ranking": [], "status": "rejected"}
        package, execution = {}, {}
    return reg, run, accepted, diag, package, execution


def omitted_tokens(run):
    total, sessions, cut = 0, 0, 0
    for m in run.glob("private/**/codex-session-metrics.json"):
        d = load(m)
        sessions += 1
        total += d.get("tokens_omitted") or 0
        cut += 1 if d.get("exec_outputs_truncated") else 0
    return total, sessions, cut


def holdout_rows(results, gt, rep):
    rows = []
    for method in METHODS:
        for case in gt.index:
            reg, run, accepted, diag, package, ex = run_files(results, method, case)
            ranking = [service(r["service"]) for r in diag.get("ranking", [])]
            top = diag["ranking"][0] if diag.get("ranking") else None
            truth = gt.loc[case, "gt_service"]
            rank = ranking.index(truth) + 1 if truth in ranking else None
            interp = {i["evidence_id"]: i for i in diag.get("evidence_interpretations", [])}
            cites = top["evidence_ids"] if (top and accepted) else []
            ents = [service(package[e]["entity"]["name"]) for e in cites if e in package]
            omitted, sessions, cut = omitted_tokens(run)
            usage = ex.get("usage") or {}
            rows.append({
                "conjunto": "holdout", "rep": rep, "method": method, "case": case, "state": reg["state"],
                "attempts": len(reg["attempts"]), "accepted": accepted, "status": diag.get("status"),
                "ranking": ranking, "pred_top1": ranking[0] if ranking else None,
                "pred_fault": top["failure_type"] if top else None,
                "raw_rank": rank, "rank": rank if accepted else None,
                "n_cites": len(cites) if accepted else None,
                "cites_truth": (truth in ents) if accepted else None,
                "pertinence": (sum(e == ranking[0] for e in ents) / len(ents)) if accepted and ents else None,
                "evidence_precision": (sum(e == truth for e in ents) / len(ents)) if accepted and ents else None,
                "direct_share": (sum(interp.get(e, {}).get("inference_level") == "direct" for e in cites) / len(cites))
                if accepted and cites else None,
                "input_tokens": usage.get("input_tokens"), "output_tokens": usage.get("output_tokens"),
                "tool_calls": ex.get("tool_calls"),
                "seconds": ex.get("wall_clock_seconds") or ex.get("elapsed_seconds"),
                "tokens_omitted": omitted, "sessions": sessions, "sessions_cut": cut,
            })
    df = pd.DataFrame(rows).join(gt, on="case")
    df["fault_true"] = df["gt_fault"].map(FAULT_MAP)
    for k in (1, 2, 3):
        df[f"top{k}"] = df["rank"].apply(lambda r: r is not None and not pd.isna(r) and r <= k)
        df[f"raw_top{k}"] = df["raw_rank"].apply(lambda r: r is not None and not pd.isna(r) and r <= k)
    df["rr"] = df["rank"].apply(lambda r: 0.0 if r is None or pd.isna(r) else 1 / r)
    return df


def egt_rows(results, gt, egt, rep):
    rows, cites_out = [], []
    for method in METHODS:
        for case in gt.index:
            reg, run, accepted, diag, package, ex = run_files(results, method, case)
            annotations = egt[case]["annotations"]
            required = [a for a in annotations if a["egt_label"] == "Required"]
            top = diag["ranking"][0] if diag.get("ranking") else None
            ranking = [service(r["service"]) for r in diag.get("ranking", [])]
            truth = gt.loc[case, "gt_service"]
            ids = top["evidence_ids"] if (top and accepted) else []
            labels, covered = [], set()
            for ev_id in ids:
                ev = package[ev_id]
                label = best_label(annotations, ev)
                labels.append(label)
                covered.update(a["evidence_id"] for a in required if annotation_matches(a, ev))
                cites_out.append({"rep": rep, "method": method, "case": case, "evidence_id": ev_id, "source": ev["source"],
                                  "entity": ev["entity"]["name"], "signal": ev["signal"]["name"],
                                  "egt_label": label or "(sin pareja)"})
            n = len(ids)
            good = sum(l in ("Required", "Supporting") for l in labels)
            matched = sum(l is not None for l in labels)
            claim = service(top["service"]) if top else None
            fault = top["failure_type"] if top else None
            evs = [package[i] for i in ids]
            on_service = any(service(e["entity"]["name"]) == claim for e in evs)
            fault_ok = fault in (None, "unknown") or any(FAULT_SIGNALS.get(fault, lambda e: False)(e) for e in evs)
            rank = (ranking.index(truth) + 1 if truth in ranking else None) if accepted else None
            omitted, sessions, cut = omitted_tokens(run)
            usage = ex.get("usage") or {}
            rows.append({
                "conjunto": "egt12", "rep": rep, "method": method, "case": case, "state": reg["state"],
                "attempts": len(reg["attempts"]), "accepted": accepted, "status": diag.get("status"),
                "pred_top1": claim, "pred_fault": fault, "rank": rank,
                "n_cites": n, "rs_cites": good, "matched_cites": matched,
                "precision_strict": good / n if n else 0.0,
                "precision_matched": good / matched if matched else (0.0 if not accepted else float("nan")),
                "required_total": len(required), "required_cited": len(covered),
                "recall": len(covered) / len(required) if required else float("nan"),
                "grounded": bool(accepted and on_service and fault_ok),
                "grounded_service": bool(accepted and on_service),
                "input_tokens": usage.get("input_tokens"), "output_tokens": usage.get("output_tokens"),
                "tool_calls": ex.get("tool_calls"),
                "seconds": ex.get("wall_clock_seconds") or ex.get("elapsed_seconds"),
                "tokens_omitted": omitted, "sessions": sessions, "sessions_cut": cut,
            })
    df = pd.DataFrame(rows).join(gt[["gt_service", "gt_fault", "base_rate"]], on="case")
    df["fault_true"] = df["gt_fault"].map(FAULT_MAP)
    df["top1"] = df["rank"] == 1
    df["top3"] = df["rank"].apply(lambda r: r is not None and not pd.isna(r) and r <= 3)
    df["rr"] = df["rank"].apply(lambda r: 0.0 if r is None or pd.isna(r) else 1 / r)
    return df, pd.DataFrame(cites_out)


# ------------------------------------------------------------------------------------------- agregación
def bootstrap_diff(df, col, rng):
    """Diferencia P1 - B1 de la media de `col` sobre corridas; remuestrea casos con sus repeticiones."""
    piv = df.pivot_table(index="case", columns="method", values=col, aggfunc="mean")
    piv = piv.astype(float)
    obs = piv["p1"].mean() - piv["b1"].mean()
    idx = rng.integers(0, len(piv), size=(BOOT, len(piv)))
    diffs = piv["p1"].values[idx].mean(axis=1) - piv["b1"].values[idx].mean(axis=1)
    lo, hi = np.percentile(diffs, [2.5, 97.5])
    return obs, lo, hi


def per_rep(df, col):
    t = df.pivot_table(index="rep", columns="method", values=col, aggfunc="mean")
    return t


def stability(df, col):
    t = df.pivot_table(index="case", columns="method", values=col, aggfunc="sum").astype(int)
    return t


def metric_table(df, cols, rng):
    rows = []
    for col in cols:
        d = df.copy()
        d[col] = d[col].astype(float)
        pooled = d.groupby("method")[col].mean()
        reps = per_rep(d, col)
        obs, lo, hi = bootstrap_diff(d, col, rng)
        rows.append({"métrica": col,
                     "B1": pooled["b1"], "P1": pooled["p1"],
                     "B1 por rep": " / ".join(f"{v:.3f}" for v in reps["b1"]),
                     "P1 por rep": " / ".join(f"{v:.3f}" for v in reps["p1"]),
                     "dif P1-B1": obs, "IC95 bajo": lo, "IC95 alto": hi})
    return pd.DataFrame(rows).set_index("métrica")


def fault_summary(d):
    emitted = d[d["accepted"] & d["pred_fault"].notna() & (d["pred_fault"] != "unknown")]
    hit = d[d["top1"]]
    return pd.Series({
        "corridas": len(d),
        "tipo emitido (≠unknown)": len(emitted),
        "tipo correcto": int((emitted["pred_fault"] == emitted["fault_true"]).sum()),
        "aciertos de servicio": len(hit),
        "tipo correcto | servicio correcto": int((hit["pred_fault"] == hit["fault_true"]).sum()),
    })


def old_campaign(gt_h, gt_e, egt):
    """p1-0.3.1, una repetición (exploratorio)."""
    h = holdout_rows(ROOT / "resultados_rcaeval_holdout" / "luna", gt_h, 0)
    e, _ = egt_rows(ROOT / "resultados_egt12" / "luna", gt_e, egt, 0)
    return h, e


# ------------------------------------------------------------------------------------------------ gráficas
def style(ax):
    ax.spines[["top", "right"]].set_visible(False)
    ax.grid(axis="y", color="#e6e6e6", linewidth=0.8)
    ax.set_axisbelow(True)


def plot_topk(dfs, path):
    fig, axes = plt.subplots(1, 2, figsize=(10, 3.8), sharey=True)
    for ax, (name, df, n) in zip(axes, dfs):
        ks = [c for c in ("top1", "top3") if c in df]
        w = 0.36
        for i, m in enumerate(METHODS):
            d = df[df.method == m]
            vals = [d[k].mean() for k in ks]
            reps = [[d[d.rep == r][k].mean() for r in REPS] for k in ks]
            xs = [j + (i - 0.5) * (w + 0.02) for j in range(len(ks))]
            ax.bar(xs, vals, w, color=COLORS[m], label=m.upper())
            for x, v, rv in zip(xs, vals, reps):
                ax.plot([x, x], [min(rv), max(rv)], color="#191919", linewidth=1)
                ax.text(x, max(rv) + 0.02, f"{v:.2f}", ha="center", va="bottom", fontsize=8, color="#191919")
        ax.set_xticks(range(len(ks)), [k.replace("top", "Top-") for k in ks])
        ax.set_ylim(0, 1.12)
        ax.set_title(f"{name} ({n} corridas por método)", loc="left", fontsize=10)
        style(ax)
    axes[0].set_ylabel("Proporción de corridas (rechazo = fallo)")
    axes[0].legend(frameon=False, loc="lower left")
    fig.suptitle("Exactitud Top-k; la línea marca el rango entre las 3 repeticiones", x=0.01, ha="left", fontsize=10)
    plt.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)


def plot_stability(df, path, title):
    t = stability(df, "top1").join(df.groupby("case")["gt_service"].first()).join(df.groupby("case")["gt_fault"].first())
    t = t.sort_values(["gt_service", "gt_fault"])
    fig, ax = plt.subplots(figsize=(6.2, 0.28 * len(t) + 1.2))
    data = t[["b1", "p1"]].values
    ax.imshow(data, cmap="Blues", vmin=0, vmax=3, aspect="auto")
    for i in range(data.shape[0]):
        for j in range(2):
            v = int(data[i, j])
            ax.text(j, i, f"{v}/3", ha="center", va="center", fontsize=8, color="#ffffff" if v == 3 else "#191919")
    ax.set_xticks([0, 1], ["B1", "P1"])
    ax.set_yticks(range(len(t)), [f"{c} {s} {f}" for c, s, f in zip(t.index, t.gt_service, t.gt_fault)], fontsize=7)
    ax.set_title(title, loc="left", fontsize=10)
    ax.tick_params(length=0)
    for s in ax.spines.values():
        s.set_visible(False)
    plt.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)


def plot_truncation(df, path):
    d = df[df.accepted].copy()
    fig, ax = plt.subplots(figsize=(7, 3.6))
    for m in METHODS:
        x = d[d.method == m]
        jitter = np.random.default_rng(1).uniform(-0.06, 0.06, len(x))
        ax.scatter(x["tokens_omitted"] / 1000, x["top1"].astype(float) + jitter, s=14, alpha=0.6, color=COLORS[m], label=m.upper())
    ax.set_yticks([0, 1], ["falla Top-1", "acierta Top-1"])
    ax.set_xlabel("Tokens omitidos por el recorte de Codex en la corrida (miles)")
    ax.set_title("Recorte de salida de Codex y acierto (corridas aceptadas, ambos conjuntos)", loc="left", fontsize=10)
    style(ax)
    ax.legend(frameon=False)
    plt.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)


def plot_cost(df, path):
    d = df[df.accepted]
    cols = [("input_tokens", "Tokens de entrada (miles)", 1000), ("tool_calls", "Llamadas a herramientas", 1),
            ("seconds", "Segundos por corrida", 1)]
    fig, axes = plt.subplots(1, 3, figsize=(10, 3.2))
    for ax, (c, label, div) in zip(axes, cols):
        data = [d[d.method == m][c].dropna() / div for m in METHODS]
        bp = ax.boxplot(data, patch_artist=True, widths=0.5, tick_labels=[m.upper() for m in METHODS])
        for patch, m in zip(bp["boxes"], METHODS):
            patch.set_facecolor(COLORS[m])
            patch.set_alpha(0.75)
        for med in bp["medians"]:
            med.set_color("#191919")
        ax.set_title(label, loc="left", fontsize=10)
        style(ax)
    plt.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)


# ----------------------------------------------------------------------------------------------------- main
def main():
    OUT.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(SEED)
    gt_h = holdout_truth()
    gt_e, egt = egt_truth()
    assert len(gt_h) == 24 and len(gt_e) == 12
    H = pd.concat([holdout_rows(RES / "holdout" / f"r{r}", gt_h, r) for r in REPS], ignore_index=True)
    parts = [egt_rows(RES / "egt12" / f"r{r}", gt_e, egt, r) for r in REPS]
    E = pd.concat([p[0] for p in parts], ignore_index=True)
    C = pd.concat([p[1] for p in parts], ignore_index=True)
    assert len(H) == 144 and len(E) == 72
    H.to_csv(OUT / "por_corrida_holdout.csv", index=False)
    E.to_csv(OUT / "por_corrida_egt12.csv", index=False)
    C.to_csv(OUT / "citas_egt12.csv", index=False)
    ALL = pd.concat([H[["conjunto", "rep", "method", "case", "accepted", "top1", "top3", "rr", "gt_service", "gt_fault",
                        "tokens_omitted", "input_tokens", "tool_calls", "seconds"]],
                     E[["conjunto", "rep", "method", "case", "accepted", "top1", "top3", "rr", "gt_service", "gt_fault",
                        "tokens_omitted", "input_tokens", "tool_calls", "seconds"]]], ignore_index=True)

    report = {}
    # Holdout: primarias y secundarias.
    report["holdout_rank"] = metric_table(H, ["top1", "top3", "rr", "raw_top1", "accepted"], rng)
    acc = H[H.accepted].copy()
    hit = acc[acc.top1]
    ev = []
    for m in METHODS:
        a, h = acc[acc.method == m], hit[hit.method == m]
        ev.append(pd.Series({"aceptadas": len(a), "cita la verdad (todas)": a.cites_truth.mean(),
                             "cita la verdad (aciertos)": h.cites_truth.mean(), "pertinencia en aciertos": h.pertinence.mean(),
                             "precisión de evidencia": a.evidence_precision.mean(),
                             "interpretación directa": a.direct_share.mean(), "citas promedio": a.n_cites.mean()}, name=m.upper()))
    report["holdout_evidencia"] = pd.concat(ev, axis=1)
    report["holdout_tipo_falla"] = H.groupby("method").apply(fault_summary, include_groups=False).T
    report["holdout_abstenciones"] = H[H.status == "abstained"].groupby("method").size().to_frame("abstenciones")
    report["holdout_por_servicio"] = H.pivot_table(index="gt_service", columns="method", values=["top1", "top3"], aggfunc="mean")
    report["holdout_por_falla"] = H.pivot_table(index="gt_fault", columns="method", values=["top1", "top3"], aggfunc="mean")
    report["holdout_estabilidad"] = stability(H, "top1").join(gt_h[["gt_service", "gt_fault"]])
    pred = H.copy()
    pred["pred"] = pred.apply(lambda r: r["pred_top1"] if r["accepted"] else "(rechazado)", axis=1)
    report["holdout_confusion_b1"] = pd.crosstab(pred[pred.method == "b1"]["gt_service"], pred[pred.method == "b1"]["pred"])
    report["holdout_confusion_p1"] = pd.crosstab(pred[pred.method == "p1"]["gt_service"], pred[pred.method == "p1"]["pred"])

    # EGT12.
    report["egt12_evidencia"] = metric_table(E, ["precision_strict", "precision_matched", "recall", "grounded",
                                                 "grounded_service", "top1", "top3"], rng)
    micro = E.groupby("method").apply(lambda d: pd.Series({
        "precisión micro": d.rs_cites.sum() / max(d.n_cites.sum(), 1),
        "recall micro": d.required_cited.sum() / d.required_total.sum(),
        "recall (sin case-0010)": d[d.case != "case-0010"].recall.mean(),
        "citas promedio": d.n_cites.mean(), "línea base azar (precisión con pareja)": d.base_rate.mean()}), include_groups=False).T
    report["egt12_micro"] = micro
    report["egt12_etiquetas"] = pd.crosstab(C["method"], C["egt_label"], margins=True)

    # Conjunto completo de 36 casos (servicio raíz).
    report["todos_36"] = metric_table(ALL, ["top1", "top3", "rr", "accepted"], rng)

    # Recorte de Codex.
    a = ALL[ALL.accepted].copy()
    tr = []
    for m in METHODS:
        d = a[a.method == m]
        med = d.tokens_omitted.median()
        lo, hi = d[d.tokens_omitted <= med], d[d.tokens_omitted > med]
        r = np.corrcoef(d.tokens_omitted, d.top1.astype(float))[0, 1] if d.tokens_omitted.std() else float("nan")
        tr.append(pd.Series({"corridas": len(d), "mediana tokens omitidos": med,
                             "Top-1 con recorte <= mediana": lo.top1.mean(), "Top-1 con recorte > mediana": hi.top1.mean(),
                             "corridas sin recorte": int((d.tokens_omitted == 0).sum()),
                             "Top-1 sin recorte": d[d.tokens_omitted == 0].top1.mean() if (d.tokens_omitted == 0).any() else float("nan"),
                             "correlación punto-biserial": r}, name=m.upper()))
    report["recorte_codex"] = pd.concat(tr, axis=1)

    # Costo.
    report["costo"] = a.groupby("method")[["input_tokens", "tool_calls", "seconds", "tokens_omitted"]].median().T

    # Exploratorio: p1-0.3.1.
    oh, oe = old_campaign(gt_h, gt_e, egt)
    comp = pd.DataFrame({
        "p1-0.3.1 B1": [oh[oh.method == "b1"].top1.mean(), oh[oh.method == "b1"].top3.mean(), oe[oe.method == "b1"].top1.mean(),
                         oe[oe.method == "b1"].precision_strict.mean(), oe[oe.method == "b1"].recall.mean()],
        "p1-0.3.1 P1": [oh[oh.method == "p1"].top1.mean(), oh[oh.method == "p1"].top3.mean(), oe[oe.method == "p1"].top1.mean(),
                         oe[oe.method == "p1"].precision_strict.mean(), oe[oe.method == "p1"].recall.mean()],
        "p1-0.3.2 B1": [H[H.method == "b1"].top1.mean(), H[H.method == "b1"].top3.mean(), E[E.method == "b1"].top1.mean(),
                         E[E.method == "b1"].precision_strict.mean(), E[E.method == "b1"].recall.mean()],
        "p1-0.3.2 P1": [H[H.method == "p1"].top1.mean(), H[H.method == "p1"].top3.mean(), E[E.method == "p1"].top1.mean(),
                         E[E.method == "p1"].precision_strict.mean(), E[E.method == "p1"].recall.mean()],
    }, index=["holdout Top-1", "holdout Top-3", "egt12 Top-1", "egt12 Precision estricta", "egt12 Recall"])
    report["exploratorio_vs_p031"] = comp

    # Gráficas.
    plot_topk([("Holdout (24 casos)", H, 72), ("EGT12 (12 casos)", E, 36)], OUT / "topk.png")
    plot_stability(H, OUT / "estabilidad_holdout.png", "Holdout: aciertos Top-1 por caso (de 3)")
    plot_stability(E, OUT / "estabilidad_egt12.png", "EGT12: aciertos Top-1 por caso (de 3)")
    plot_truncation(ALL, OUT / "recorte_codex.png")
    plot_cost(ALL, OUT / "costo.png")

    pd.set_option("display.width", 250, "display.max_columns", 30, "display.max_rows", 200)
    with open(OUT / "tablas.txt", "w", encoding="utf-8") as stream:
        for name, table in report.items():
            stream.write(f"## {name}\n\n{table.to_string(float_format=lambda v: f'{v:.3f}')}\n\n")
    print((OUT / "tablas.txt").read_text(encoding="utf-8"))


if __name__ == "__main__":
    main()
