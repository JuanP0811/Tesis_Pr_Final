"""Evaluación de la campaña en los 29 casos propios (docs/PREREGISTRO_PROPIOS29.md + ADENDA_PROPIOS29_DEGRADADOS.md).

La verdad (`privado_propios_v2/registro_fusionado_v4`) se abrió el 2026-12-06 con autorización del usuario, con todas las
corridas terminadas. Escribe en `Tesis/resultados_propios29/`.

Métodos:
- b1, p1_032: campaign_p032_propios29_r{1,2} (agentes_v2_luna).
- p1_v4: campaign_p040_propios29_r{1,2} (P1v4), con el control de `control/<corrida>/control.json`.
Cuenta el ÚLTIMO intento de cada trabajo; el primer intento sirve para la sensibilidad (adenda).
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

TESIS = Path(__file__).resolve().parents[1]
OUT = TESIS / "resultados_propios29"
TRUTH = Path("C:/rca_runs/privado_propios_v2/registro_fusionado_v4")
EXPORT = Path("C:/rca_runs/export_propios_v4")
REPOS = {"p032": TESIS / "agentes_v2_luna/agentesGPT", "p040": TESIS / "P1v4/agentesGPT"}
CASES = ["case-%d" % i for i in range(2001, 2030)]
ROLLOUT = ["case-2002", "case-2004", "case-2009", "case-2011", "case-2013", "case-2014", "case-2016"]  # R1, fijado antes
SEED, BOOT = 20261206, 10000
COLORS = {"b1": "#257de0", "p1_032": "#f47230", "p1_v4": "#1a9850"}
LABEL = {"b1": "B1", "p1_032": "P1 0.3.2", "p1_v4": "P1 v4"}
FAULT = {"cpu": "cpu", "memory": "memory", "oom": "oom_killed", "crashloop": "crash_loop",
         "delay": "network_delay", "loss": "network_loss"}


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def svc(name):
    return "frontend" if name == "frontendservice" else name


# --------------------------------------------------------------------------------------------- verdad
def truth():
    rows = [json.loads(l) for l in TRUTH.read_text(encoding="utf-8").splitlines() if l.strip()]
    out = {}
    for case in CASES:
        t = load(EXPORT / case / "manifest.json")["times"]["t_inject"]
        hit = [r for r in rows if r["case_id"] == case and r["t_inject"] == t]
        assert len(hit) == 1, (case, len(hit))
        r = hit[0]
        out[case] = {"gt_service": svc(r["service"]), "gt_type": r["type"], "gt_fault": FAULT[r["type"]],
                     "contaminado": r["contaminado"], "restore": r["restore_result"], "error": r["error"]}
    df = pd.DataFrame(out).T
    df.index.name = "case"
    return df


# --------------------------------------------------------------------------------------------- corridas
def attempts(campaign):
    table = {}
    for line in (campaign / "state.jsonl").read_text(encoding="utf-8").splitlines():
        e = json.loads(line)
        if e["event"] == "started":
            table.setdefault(e["job"], []).append({"folder": e["folder"].replace("\\", "/")})
        elif e["event"] == "finished":
            table[e["job"]][-1]["category"] = e["category"]
    return table


def read_diag(root, method, version, att):
    run = root / att["folder"]
    ok = att["category"] in ("accepted", "accepted_degraded")
    if ok:
        art = run / "artifacts"
        return run, True, load(art / "diagnosis.json"), {e["evidence_id"]: e for e in load(art / "evidence-package.json")["evidences"]}, load(art / "execution.json")
    if method == "b1":
        raw = run / "private/launcher/diagnosis.raw.json"
        return run, False, load(raw) if raw.exists() else {"ranking": []}, {}, {}
    if version == "p032":
        raw = run / "private/p1/rca/launcher/output.raw.json"
        return run, False, load(raw) if raw.exists() else {"ranking": []}, {}, {}
    rounds = load(run / "private/p1/consultas/rondas.json")["rondas"]
    last = [r for r in rounds if r.get("ranking")]
    return run, False, {"ranking": last[-1]["ranking"] if last else []}, {}, {}


def rounds_of(run):
    for p in (run / "artifacts/consultas.json", run / "private/p1/consultas/rondas.json"):
        if p.exists():
            return load(p)
    return None


def row_for(root, campaign, method, version, rep, case, att, which, gt):
    run, ok, diag, package, ex = read_diag(root, method, version, att)
    ranking = [svc(r["service"]) for r in diag.get("ranking", [])]
    top = diag["ranking"][0] if diag.get("ranking") else None
    truth_svc = gt.loc[case, "gt_service"]
    rank = ranking.index(truth_svc) + 1 if truth_svc in ranking else None
    cites = top["evidence_ids"] if (top and ok) else []
    ents = [svc(package[e]["entity"]["name"]) for e in cites if e in package]
    interp = {i["evidence_id"]: i for i in diag.get("evidence_interpretations", [])}
    usage = ex.get("usage") or {}
    r = {"method": method, "rep": rep, "case": case, "which": which, "state": att["category"], "accepted": ok,
         "run": run.name, "ranking": ranking, "pred_top1": ranking[0] if ranking else None,
         "pred_fault": (top or {}).get("failure_type"), "rank": rank if ok else None, "raw_rank": rank,
         "n_cites": len(cites) if ok else None,
         "cites_truth": (truth_svc in ents) if ok else None,
         "pertinence": (sum(e == ranking[0] for e in ents) / len(ents)) if ok and ents else None,
         "evidence_precision": (sum(e == truth_svc for e in ents) / len(ents)) if ok and ents else None,
         "direct_share": (sum(interp.get(e, {}).get("inference_level") == "direct" for e in cites) / len(cites)) if ok and cites else None,
         "input_tokens": usage.get("input_tokens"), "output_tokens": usage.get("output_tokens"),
         "tool_calls": ex.get("tool_calls"), "seconds": ex.get("wall_clock_seconds") or ex.get("elapsed_seconds"),
         "forced_roles": ",".join(ex.get("forced_roles", []) or []), "attempts": 0}
    if method == "p1_v4":
        rounds = rounds_of(run)
        r["n_rondas"] = len(rounds["rondas"]) if rounds else None
        r["consultas"] = sum(len(x.get("aceptadas", [])) for x in rounds["rondas"]) if rounds else None
        r["top1_r0"] = svc(rounds["rondas"][0]["ranking"][0]["service"]) if rounds and rounds["rondas"][0].get("ranking") else None
        ctrl = campaign / "control" / run.name / "control.json"
        c = load(ctrl) if ctrl.exists() else None
        r["control_top1"] = svc(c["ranking"][0]["service"]) if c and c.get("ranking") else None
        r["control_input_tokens"] = ((c or {}).get("usage") or {}).get("input_tokens")
    return r


def collect(gt):
    rows = []
    for version, camp, methods in (("p032", "campaign_p032_propios29_r%d", ("b1", "p1")), ("p040", "campaign_p040_propios29_r%d", ("p1",))):
        root = REPOS[version]
        for rep in (1, 2):
            campaign = root / (camp % rep)
            table = attempts(campaign)
            for m in methods:
                name = "b1" if m == "b1" else ("p1_032" if version == "p032" else "p1_v4")
                for case in CASES:
                    ats = table["%s/%s" % (m, case)]
                    for which, att in (("ultimo", ats[-1]), ("primero", ats[0])):
                        r = row_for(root, campaign, name, version, rep, case, att, which, gt)
                        r["attempts"] = len(ats)
                        rows.append(r)
    df = pd.DataFrame(rows).join(gt, on="case")
    for k in (1, 3):
        df["top%d" % k] = df["rank"].apply(lambda v: v is not None and not pd.isna(v) and v <= k)
        df["raw_top%d" % k] = df["raw_rank"].apply(lambda v: v is not None and not pd.isna(v) and v <= k)
    df["rr"] = df["rank"].apply(lambda v: 0.0 if v is None or pd.isna(v) else 1 / v)
    df["rollout"] = df["case"].isin(ROLLOUT)
    return df


# --------------------------------------------------------------------------------------------- estadística
def paired(df, col, a, b, rng, cases):
    d = df[(df.which == "ultimo") & df.case.isin(cases)]
    piv = d.pivot_table(index="case", columns="method", values=col, aggfunc="mean").astype(float)
    diff = piv[a] - piv[b]
    idx = rng.integers(0, len(piv), size=(BOOT, len(piv)))
    boots = diff.values[idx].mean(axis=1)
    lo, hi = np.percentile(boots, [2.5, 97.5])
    return diff.mean(), lo, hi, piv[a].mean(), piv[b].mean()


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(SEED)
    gt = truth()
    D = collect(gt)
    D.to_csv(OUT / "por_corrida.csv", index=False)
    gt.to_csv(OUT / "verdad_abierta.csv")
    L = D[D.which == "ultimo"]
    strata = {"todos (29)": CASES, "sin rollout (22)": [c for c in CASES if c not in ROLLOUT], "rollout (7)": ROLLOUT}
    rep = {}

    rep["verdad_resumen"] = pd.crosstab(gt.gt_service, gt.gt_type, margins=True)
    rep["rollout_vs_tipo"] = pd.crosstab(gt.index.isin(ROLLOUT), gt.gt_type, margins=True).rename(index={True: "rollout (R1)", False: "resto"})
    rep["estados"] = pd.crosstab([L.method, L.rep], L.state)
    rep["intentos_extra"] = L[L.attempts > 1][["method", "rep", "case", "attempts", "state"]].sort_values(["method", "rep", "case"])

    # P-1 por estrato
    rows = []
    for sname, cs in strata.items():
        for col in ("top1", "top3", "rr", "raw_top1", "accepted"):
            for a, b in (("b1", "p1_032"), ("b1", "p1_v4"), ("p1_v4", "p1_032")):
                d, lo, hi, ma, mb = paired(D, col, a, b, rng, cs)
                rows.append({"estrato": sname, "métrica": col, "a": LABEL[a], "b": LABEL[b], "media a": ma, "media b": mb,
                             "dif a-b": d, "IC95 bajo": lo, "IC95 alto": hi})
    rep["P1_diferencias"] = pd.DataFrame(rows)

    tab = L.assign(estrato="todos").groupby(["method"])[["top1", "top3", "rr", "raw_top1", "accepted"]].mean().T
    rep["P1_global"] = tab
    byrep = L.pivot_table(index="rep", columns="method", values="top1", aggfunc="mean")
    rep["P1_top1_por_rep"] = byrep
    for sname, cs in list(strata.items())[1:]:
        rep["P1_global " + sname] = L[L.case.isin(cs)].groupby("method")[["top1", "top3", "rr", "raw_top1", "accepted"]].mean().T
    st = L.pivot_table(index="case", columns="method", values="top1", aggfunc="sum").astype(int).join(gt[["gt_service", "gt_type"]])
    st["rollout"] = st.index.isin(ROLLOUT)
    rep["P1_aciertos_por_caso_de_2"] = st
    rep["P1_estabilidad"] = pd.DataFrame({m: st[m].value_counts().reindex([0, 1, 2], fill_value=0) for m in ("b1", "p1_032", "p1_v4")}).rename(index=lambda k: "%d/2" % k)
    rep["P1_por_servicio"] = L.pivot_table(index="gt_service", columns="method", values=["top1", "top3"], aggfunc="mean")
    rep["P1_por_tipo"] = L.pivot_table(index="gt_type", columns="method", values=["top1", "top3"], aggfunc="mean")
    for m in ("b1", "p1_032", "p1_v4"):
        x = L[L.method == m].copy()
        x["pred"] = x.apply(lambda r: r["pred_top1"] if r["accepted"] else "(rechazado)", axis=1)
        rep["confusion_" + m] = pd.crosstab(x.gt_service, x.pred)

    # evidencia
    acc = L[L.accepted]
    ev = []
    for m in ("b1", "p1_032", "p1_v4"):
        a = acc[acc.method == m]
        h = a[a.top1]
        ev.append(pd.Series({"aceptadas": len(a), "cita la verdad (todas)": a.cites_truth.astype(float).mean(),
                             "cita la verdad (aciertos)": h.cites_truth.astype(float).mean(), "pertinencia en aciertos": h.pertinence.mean(),
                             "precisión de evidencia": a.evidence_precision.mean(), "interpretación directa": a.direct_share.mean(),
                             "citas promedio": a.n_cites.mean()}, name=LABEL[m]))
    rep["evidencia"] = pd.concat(ev, axis=1)
    def fault_ok(d):
        em = d[d.accepted & d.pred_fault.notna() & (d.pred_fault != "unknown")]
        return pd.Series({"corridas": len(d), "tipo emitido (≠unknown)": len(em), "tipo correcto": int((em.pred_fault == em.gt_fault).sum()),
                          "tipo correcto | servicio correcto": int(((d.top1) & (d.pred_fault == d.gt_fault)).sum()), "aciertos de servicio": int(d.top1.sum())})
    rep["tipo_de_falla"] = L.groupby("method").apply(fault_ok, include_groups=False).T

    # sensibilidad primer intento (adenda)
    F = D[(D.which == "primero") & (D.method == "p1_v4")]
    rep["sensibilidad_primer_intento_v4"] = pd.DataFrame({
        "último intento": L[L.method == "p1_v4"][["top1", "top3", "accepted"]].mean(),
        "primer intento": F[["top1", "top3", "accepted"]].mean()}).T
    rep["trabajos_con_reintento"] = D[(D.method == "p1_v4") & (D.attempts > 1)][["rep", "case", "which", "state", "top1"]].sort_values(["case", "which"])

    # P-2: P1 v4
    V = L[L.method == "p1_v4"].copy()
    VA = V[V.accepted]
    W = VA[VA.consultas > 0]
    def t(b, a):
        c = Counter(("acierto" if x else "error") + "→" + ("acierto" if y else "error") for x, y in zip(b, a))
        return pd.Series({k: c.get(k, 0) for k in ("acierto→acierto", "acierto→error", "error→acierto", "error→error")})
    gtv = lambda col, d: d[col] == d["gt_service"]
    Wc = W[W.control_top1.notna()]
    tr = pd.concat([t(gtv("top1_r0", Wc), Wc.top1).rename("ronda 0 → final"),
                    t(gtv("top1_r0", Wc), gtv("control_top1", Wc)).rename("ronda 0 → control")], axis=1)
    tr.loc["efecto neto"] = tr.loc["error→acierto"] - tr.loc["acierto→error"]
    tr.loc["n"] = tr.sum() - tr.loc["efecto neto"]
    rep["P2_transicion"] = tr
    rep["P2_uso"] = pd.Series({"corridas v4 aceptadas": len(VA), "con consultas": len(W), "consultas por corrida": VA.consultas.mean(),
                               "controles": int(V.control_top1.notna().sum())}).to_frame("valor")
    rep["P2_top1_ronda0_final_control"] = pd.Series({
        "ronda 0 (aceptadas)": gtv("top1_r0", VA).mean(), "final (aceptadas)": VA.top1.mean(),
        "ronda 0 (con consultas)": gtv("top1_r0", Wc).mean(), "final (con consultas)": Wc.top1.mean(),
        "control (con consultas)": gtv("control_top1", Wc).mean()}).to_frame("Top-1")
    qrows = []
    SERV = r"adservice|cartservice|checkoutservice|currencyservice|emailservice|frontendservice|frontend|paymentservice|productcatalogservice|recommendationservice|shippingservice"
    def origin(text):
        text = text or ""
        pos = text.lower().find("origen")
        hits = [(m.start(), svc(m.group(0))) for m in re.finditer(SERV, text)]
        after = [s for p, s in hits if pos >= 0 and p > pos]
        return after[0] if after else (hits[0][1] if hits else None)
    for _, r in V[V.accepted].iterrows():
        run = REPOS["p040"] / ("campaign_p040_propios29_r%d" % r.rep) / "runs" / r.run
        rounds = rounds_of(run)
        if not rounds:
            continue
        rr = rounds["rondas"]
        for i, rnd in enumerate(rr):
            verdicts = {}
            for info in (rnd.get("respuestas") or {}).values():
                verdicts.update(info.get("veredictos", {}))
            nxt = rr[i + 1] if i + 1 < len(rr) else None
            nxt_top = svc(nxt["ranking"][0]["service"]) if nxt and nxt.get("ranking") else (r.pred_top1 if nxt is None else None)
            for q in rnd.get("aceptadas", []):
                o = q["original"]
                a, b = origin(o.get("hipotesis_a")), origin(o.get("hipotesis_b"))
                v = verdicts.get(q["pregunta_id"], "sin_respuesta")
                side = "a" if a == r.gt_service and b != r.gt_service else "b" if b == r.gt_service and a != r.gt_service else "ninguna"
                qrows.append({"rep": r.rep, "case": r.case, "ronda": rnd["ronda"], "para": q["para"], "origen_a": a, "origen_b": b,
                              "verdad_en": side, "veredicto": v, "apoya": {"apoya_a": a, "apoya_b": b}.get(v),
                              "top1_antes": svc(rnd["ranking"][0]["service"]) if rnd.get("ranking") else None, "top1_despues": nxt_top})
    Q = pd.DataFrame(qrows)
    Q.to_csv(OUT / "consultas.csv", index=False)
    if len(Q):
        rep["P2_destinos_veredictos"] = pd.crosstab(Q.para, Q.veredicto, margins=True)
        disc = Q[Q.verdad_en.isin(["a", "b"])]
        fr = []
        for para, d in list(disc.groupby("para")) + [("todos", disc)]:
            ab = d[d.veredicto.isin(["apoya_a", "apoya_b"])]
            good = int((ab.veredicto.str[-1] == ab.verdad_en).sum())
            fr.append(pd.Series({"preguntas con la verdad en una hipótesis": len(d), "veredictos A/B": len(ab), "apoya la verdad": good,
                                 "apoya la falsa": len(ab) - good, "ambas/ninguna/no_observable": len(d) - len(ab),
                                 "fiabilidad (sobre A/B)": good / len(ab) if len(ab) else float("nan")}, name=para))
        rep["P2_fiabilidad"] = pd.concat(fr, axis=1)
        sup = Q[Q.apoya.notna() & Q.top1_despues.notna()]
        rep["P2_seguimiento"] = pd.Series({"veredictos A/B": len(sup), "Top-1 siguiente = apoyado": int((sup.apoya == sup.top1_despues).sum()),
                                           "seguimiento": (sup.apoya == sup.top1_despues).mean()}).to_frame("valor")

    # costo
    rep["costo_mediana_aceptadas"] = acc.groupby("method")[["input_tokens", "output_tokens", "tool_calls", "seconds"]].median().T
    rep["costo_total"] = L.groupby("method")[["input_tokens", "output_tokens", "seconds"]].sum().T

    # señal observable por caso (qué fuente muestra un cambio en el servicio verdadero)
    sig = []
    for case in CASES:
        s = gt.loc[case, "gt_service"]
        m = load(EXPORT / case / "metrics.json")
        t0 = pd.Timestamp(m["window"]["t_inject"]).timestamp()
        ser = m["services"][s]["series"]
        def split(name):
            pts = [p for e in ser.get(name, []) for p in e["points"] if p[1] is not None]
            return [p[1] for p in pts if p[0] < t0], [p[1] for p in pts if p[0] >= t0]
        cpu0, cpu1 = split("cpu_usage_cores"); mem0, mem1 = split("memory_working_set_bytes")
        rs0, rs1 = split("restarts_total"); rd0, rd1 = split("container_ready")
        ratio = lambda a, b: (np.median(b) / np.median(a)) if a and b and np.median(a) > 0 else float("nan")
        tr_ = load(EXPORT / case / "traces_agg.json")
        e_pre = e_post = err_pre = err_post = 0
        p50r = []
        for e in tr_["edges"]:
            if e["target"] == s and "Health" not in e["operation"] and e.get("PRE") and e.get("POST"):
                e_pre += e["PRE"]["count"]; e_post += e["POST"]["count"]
                err_pre += e["PRE"]["error_count"]; err_post += e["POST"]["error_count"]
                if e["PRE"]["p50_ms"] > 0 and e["PRE"]["count"] >= 10 and e["POST"]["count"] >= 10:
                    p50r.append(e["POST"]["p50_ms"] / e["PRE"]["p50_ms"])
        lv = m["log_volume"][s]
        sig.append({"case": case, "servicio": s, "tipo": gt.loc[case, "gt_type"],
                    "cpu_post/pre": ratio(cpu0, cpu1), "mem_post/pre": ratio(mem0, mem1),
                    "reinicios_nuevos": (max(rs1) - max(rs0)) if rs0 and rs1 else float("nan"),
                    "ready_min_post": min(rd1) if rd1 else float("nan"),
                    "trazas_llamadas_pre/post": "%d/%d" % (e_pre, e_post), "errores_trazas_pre/post": "%d/%d" % (err_pre, err_post),
                    "p50_max_post/pre": max(p50r) if p50r else float("nan"),
                    "logs_pre/post": "%d/%d" % (lv["PRE"]["lines"], lv["POST"]["lines"])})
    S = pd.DataFrame(sig).set_index("case")
    S["señal_metricas"] = (S["cpu_post/pre"] >= 1.5) | (S["mem_post/pre"] >= 1.3) | (S["reinicios_nuevos"] > 0) | (S["ready_min_post"] < 1)
    S["señal_trazas"] = (S["p50_max_post/pre"] >= 1.5) | S["errores_trazas_pre/post"].apply(lambda v: int(v.split("/")[1]) > int(v.split("/")[0]))
    S["trazas_caen"] = S["trazas_llamadas_pre/post"].apply(lambda v: int(v.split("/")[1]) < 0.5 * max(1, int(v.split("/")[0])))
    S["señal_alguna"] = S[["señal_metricas", "señal_trazas", "trazas_caen"]].any(axis=1)
    S.to_csv(OUT / "senal_observable.csv")
    rep["senal_resumen"] = pd.crosstab(S.tipo, [S.señal_metricas, S.señal_trazas], margins=True)
    rep["senal_casos_sin_ninguna"] = S[~S.señal_alguna][["servicio", "tipo", "cpu_post/pre", "mem_post/pre", "p50_max_post/pre", "trazas_llamadas_pre/post"]]
    rep["señal_vs_acierto"] = L.merge(S[["señal_alguna"]], left_on="case", right_index=True).pivot_table(index="señal_alguna", columns="method", values="top1", aggfunc="mean")

    # R2: eventos Unhealthy y verdad
    r2 = []
    for case in CASES:
        k = load(EXPORT / case / "k8s_state.json")
        for e in k["events_grouped"]:
            if e["reason"] == "Unhealthy" and not e["object_kind"].endswith("Chaos"):
                r2.append({"case": case, "evento_servicio": svc(e["service"]), "verdad": gt.loc[case, "gt_service"], "coincide": svc(e["service"]) == gt.loc[case, "gt_service"]})
    rep["R2_eventos_unhealthy_vs_verdad"] = pd.DataFrame(r2).set_index("case") if r2 else pd.DataFrame()

    # gráficas
    fig, ax = plt.subplots(figsize=(8, 3.8))
    groups = [("Top-1", "top1"), ("Top-3", "top3")]
    w = 0.26
    for i, m in enumerate(("b1", "p1_032", "p1_v4")):
        d = L[L.method == m]
        xs = [j + (i - 1) * (w + 0.02) for j in range(2)]
        vals = [d[k].astype(float).mean() for _, k in groups]
        ax.bar(xs, vals, w, color=COLORS[m], label=LABEL[m])
        for x, (_, k), v in zip(xs, groups, vals):
            rv = d.groupby("rep")[k].mean()
            ax.plot([x, x], [rv.min(), rv.max()], color="#191919", lw=1)
            ax.text(x, rv.max() + 0.02, "%.2f" % v, ha="center", fontsize=8)
    ax.set_xticks(range(2), [g for g, _ in groups]); ax.set_ylim(0, 1.12)
    ax.set_ylabel("Proporción de corridas (rechazo = fallo)")
    ax.set_title("29 casos propios; la línea marca el rango entre las 2 repeticiones", loc="left", fontsize=10)
    ax.spines[["top", "right"]].set_visible(False); ax.legend(frameon=False, fontsize=8, loc="lower left")
    plt.tight_layout(); fig.savefig(OUT / "topk.png", dpi=150); plt.close(fig)
    s2 = st.sort_values(["gt_service", "gt_type"])
    fig, ax = plt.subplots(figsize=(6.6, 0.28 * len(s2) + 1.2))
    ax.imshow(np.column_stack([s2["b1"] / 2, s2["p1_032"] / 2, s2["p1_v4"] / 2]), cmap="Blues", vmin=0, vmax=1, aspect="auto")
    for i in range(len(s2)):
        for j, c in enumerate(("b1", "p1_032", "p1_v4")):
            v = int(s2[c].iloc[i]); ax.text(j, i, "%d/2" % v, ha="center", va="center", fontsize=8, color="#fff" if v == 2 else "#191919")
    ax.set_xticks([0, 1, 2], ["B1", "P1 0.3.2", "P1 v4"])
    ax.set_yticks(range(len(s2)), ["%s %s %s%s" % (c[-4:], s, t, " *" if c in ROLLOUT else "") for c, s, t in zip(s2.index, s2.gt_service, s2.gt_type)], fontsize=7)
    ax.set_title("Aciertos Top-1 por caso (* = rollout visible)", loc="left", fontsize=10)
    ax.tick_params(length=0)
    for sp in ax.spines.values():
        sp.set_visible(False)
    plt.tight_layout(); fig.savefig(OUT / "estabilidad.png", dpi=150); plt.close(fig)

    pd.set_option("display.width", 250, "display.max_columns", 40, "display.max_rows", 400, "display.max_colwidth", 60)
    with open(OUT / "tablas.txt", "w", encoding="utf-8") as f:
        for name, table in rep.items():
            f.write("## %s\n\n%s\n\n" % (name, table.to_string(float_format=lambda v: "%.3f" % v)))
    print((OUT / "tablas.txt").read_text(encoding="utf-8"))


if __name__ == "__main__":
    main()
