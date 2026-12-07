"""Análisis del piloto F6 de p1-0.4.0 (scripts/piloto_p040.py).

La verdad de EGT12 ya fue abierta con autorización en la evaluación de p1-0.3.2; se lee de una copia byte a byte
de esa evaluación (analisis/datos/por_corrida_egt12_p032.csv), junto con los aciertos de B1 y P1 0.3.2 por caso.
Uso: .venv-native/Scripts/python.exe -B analisis/piloto_p040.py [carpeta_del_piloto]
"""

import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / (sys.argv[1] if len(sys.argv) > 1 else "piloto_p040") / "state.jsonl"
EVAL_032 = ROOT / "analisis/datos/por_corrida_egt12_p032.csv"


def main():
    rows = list(csv.DictReader(EVAL_032.open(encoding="utf-8")))
    gt = {r["case"]: r["gt_service"] for r in rows}
    hits = {}
    for r in rows:
        hits.setdefault((r["case"], r["method"]), []).append(r["top1"] == "True")
    events = [json.loads(line) for line in STATE.read_text(encoding="utf-8").splitlines() if line.strip()]
    done = [e for e in events if e.get("event") == "done"]
    print("caso       verdad                 B1-032 P1-032 | top1 por ronda (✓=verdad)              | control")
    resumen = {"casos": 0, "acierto_final": 0, "acierto_r0": 0, "cambios": 0, "cambios_a_verdad": 0,
               "cambios_desde_verdad": 0, "control_cambios": 0, "control_n": 0}
    for e in done:
        case, truth = e["case"], gt[e["case"]]
        c = e["consultas"] or {}
        tops = c.get("top1_por_ronda") or []
        final = tops[-1] if tops else None
        mark = lambda s: "%s%s" % (s, "✓" if s == truth else "")  # noqa: E731
        ctrl = e.get("control") or {}
        ctrl_top = ctrl["ranking"][0]["service"] if ctrl.get("ranking") else None
        print("%-10s %-22s %s    %s    | %-40s | %s" % (
            case, truth, sum(hits[(case, "b1")]), sum(hits[(case, "p1")]),
            " → ".join(mark(t) for t in tops), mark(ctrl_top) if ctrl_top else "-"))
        rondas = json.loads((ROOT / e["folder"] / "artifacts/consultas.json").read_text(encoding="utf-8"))
        for r in rondas["rondas"]:
            for q in r.get("aceptadas", []):
                o = q["original"]
                v = None
                for info in (r.get("respuestas") or {}).values():
                    v = info["veredictos"].get(q["pregunta_id"], v)
                print("    %s → %-7s A=%s | B=%s | veredicto=%s" % (q["pregunta_id"], q["para"], o["hipotesis_a"][:60],
                                                                 o["hipotesis_b"][:60], v))
                print("        P: %s" % o["pregunta"][:150])
            for x in r.get("rechazadas", []):
                print("    rechazada: %s" % x["motivo"])
        resumen["casos"] += 1
        resumen["acierto_final"] += final == truth
        resumen["acierto_r0"] += bool(tops) and tops[0] == truth
        if len(tops) > 1 and tops[0] != final:
            resumen["cambios"] += 1
            resumen["cambios_a_verdad"] += final == truth
            resumen["cambios_desde_verdad"] += tops[0] == truth
        if ctrl_top:
            resumen["control_n"] += 1
            resumen["control_cambios"] += tops[0] != ctrl_top
        u = e.get("usage") or {}
        print("    tokens entrada=%s  segundos=%s  rondas=%s  final=%s" % (
            u.get("input_tokens"), round(e.get("wall_clock_seconds") or 0), c.get("rondas_con_consultas"), e["final_rca"]))
    print(json.dumps(resumen, ensure_ascii=False))
    for e in events:
        if e.get("event") in ("failed", "stopped"):
            print("FALLO:", e)


if __name__ == "__main__":
    main()
