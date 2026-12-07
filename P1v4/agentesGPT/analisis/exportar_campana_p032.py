"""Exporta los resultados de la campaña p1-0.3.2 (PREREGISTRO_P032_RCAEVAL.md) para análisis y gráficas.

Para cada carpeta campaign_p032_<conjunto>_r<k> y cada método escribe resultados_p032/<conjunto>/r<k>/<método>/
con la misma función de registro que usa scripts/campaign.py (casos/<caso>/registro.json, artefactos de los
aceptados, resumen.json y resumen.csv). Además escribe resultados_p032/resumen_todo.csv con una fila por
conjunto × repetición × método × caso. No lee ninguna verdad. Se puede correr las veces que haga falta.
"""
import csv
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import campaign as c  # noqa: E402

OUT = ROOT / "resultados_p032"


def main():
    rows = []
    for folder in sorted(ROOT.glob("campaign_p032_*_r*")):
        m = re.fullmatch(r"campaign_p032_(\w+?)_r(\d+)", folder.name)
        if not m or not (folder / "plan.json").exists():
            continue
        dataset, rep = m.group(1), int(m.group(2))
        plan, state = c.load_plan(folder), c.State(folder)
        for method in c.METHODS:
            target = OUT / dataset / ("r%d" % rep) / method
            target.mkdir(parents=True, exist_ok=True)
            c.case_registry(target, state, plan, method)
        for row in c.summary_rows(plan, state):
            method, case = row["job"].split("/")
            rows.append({"conjunto": dataset, "repeticion": rep, "metodo": method, "caso": case,
                         **{k: json.dumps(v, ensure_ascii=False) if isinstance(v, (list, dict)) else v
                            for k, v in row.items()}})
    if rows:
        fields = list(dict.fromkeys(k for r in rows for k in r))
        with (OUT / "resumen_todo.csv").open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)
    print("exportadas %d filas a %s" % (len(rows), OUT))


if __name__ == "__main__":
    main()
