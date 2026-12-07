"""Genera un notebook Jupyter EJECUTADO de analisis de resultados de campana_run3 (b0_mm v1.1.0).

Patron: cada celda de codigo se exec() contra un namespace compartido; el stdout real y las
figuras reales quedan embebidos como outputs del notebook (nada se escribe a mano).

Uso: py -3 build_notebook_campana_run3.py
Salida: analisis_resultados_campana_run3.ipynb (en esta misma carpeta)
"""
import base64
import contextlib
import io
import sys

import nbformat as nbf
from nbformat.v4 import new_code_cell, new_markdown_cell, new_notebook, new_output

ns = {}
cells = []


def run_cell(code, kind="code"):
    if kind == "markdown":
        cells.append(new_markdown_cell(code))
        return
    buf = io.StringIO()
    outputs = []
    exc = None
    with contextlib.redirect_stdout(buf):
        try:
            exec(compile(code, "<cell>", "exec"), ns)
        except Exception as e:  # noqa: BLE001
            exc = e
    text = buf.getvalue()
    if text:
        outputs.append(new_output("stream", name="stdout", text=text))
    plt = ns.get("plt")
    if plt is not None and plt.get_fignums():
        for num in plt.get_fignums():
            fig = plt.figure(num)
            png_buf = io.BytesIO()
            fig.savefig(png_buf, format="png", bbox_inches="tight", dpi=120)
            png_buf.seek(0)
            b64 = base64.b64encode(png_buf.read()).decode("ascii")
            outputs.append(new_output("display_data", data={"image/png": b64, "text/plain": "<Figure>"}))
            plt.close(fig)
    if exc is not None:
        outputs.append(new_output("error", ename=type(exc).__name__, evalue=str(exc), traceback=[str(exc)]))
        print(f"ERROR en celda: {exc}", file=sys.stderr)
    cell = new_code_cell(code)
    cell["outputs"] = outputs
    cell["execution_count"] = len(cells) + 1
    cells.append(cell)


# =========================================================================================
run_cell(r"""
# Analisis de resultados — B0 unico (`b0_mm` v1.1.0) sobre la campana real de 29 casos

**Alcance exacto de este notebook** (para que quede fijado, no se infla el scope despues):

- Corrida analizada: `campana_run3` — la UNICA corrida oficial del baseline **ya cerrado**
  (`b0_mm` v1.1.0, con el desempate por topologia integrado vía OR). Es el baseline final,
  no el anterior (v1.0.1, 14/29 diagnosticados / 11/29 empate) que vivia en
  `b0_campana/resultados_b0/diagnoses_mm/` y que quedó descartado tras el cierre del baseline.
- Fuentes leidas (todas en disco, nada inventado):
  - `C:/rca_runs/b0_campana/campana_run3/diagnoses_mm/diagnoses/case-20XX.diagnosis.json` (29 archivos, salida cruda de `b0_mm`).
  - `C:/rca_runs/b0_campana/campana_run3_evaluacion/metrics.json` y `.../casos.json` — evaluacion OFICIAL
    ya corrida con `evaluar_b0_oficial.py` contra la verdad de los 29 casos reales
    (`C:/rca_runs/campana/privado/verdad_campana.jsonl` + `verdad_delay_loss.jsonl`), reglas en
    `b0_campana/ANEXO_2_EVALUACION_B0.md`.
- Este notebook NO reimplementa la logica de scoring (hit/strict_hit/etc.): usa directamente
  `casos.json`/`metrics.json` ya calculados por el evaluador oficial, para evitar una segunda
  version de la logica de evaluacion que pueda divergir de la oficial. Si se recalcula algo
  aqui (p. ej. para una tabla nueva), se verifica contra `metrics.json` con un `assert`.
- Fuera de alcance: politica de tolerancia numerica de scoring (deliberadamente diferida, ver
  `resultados_egt_12_casos/evaluator_private/EGT_CONSOLIDACION_FINAL_v1.0.md`); comparacion con
  B1/P1 (no corren sobre b0_mm, requieren su propio analisis).
""", kind="markdown")

# =========================================================================================
run_cell(r"""
import json
from pathlib import Path
from collections import Counter

import pandas as pd
import matplotlib
matplotlib.use("Agg")  # backend no interactivo: evita que plt.show() descarte la figura antes de capturarla
import matplotlib.pyplot as plt
matplotlib.rcParams["figure.dpi"] = 110
matplotlib.rcParams["axes.titleweight"] = "bold"

RUN_DIR = Path(r"C:/rca_runs/b0_campana/campana_run3")
DIAG_DIR = RUN_DIR / "diagnoses_mm" / "diagnoses"
EVAL_DIR = Path(r"C:/rca_runs/b0_campana/campana_run3_evaluacion")

metrics = json.loads((EVAL_DIR / "metrics.json").read_text(encoding="utf-8"))
casos = json.loads((EVAL_DIR / "casos.json").read_text(encoding="utf-8"))
df = pd.DataFrame(casos).sort_values("case_id").reset_index(drop=True)

print(f"Casos cargados desde casos.json (evaluacion oficial): {len(df)}")
print(f"Casos .diagnosis.json crudos presentes en disco: {len(list(DIAG_DIR.glob('case-*.diagnosis.json')))}")
assert len(df) == 29, "se esperaban exactamente 29 casos"

# version del motor usada en TODOS los diagnosticos crudos (verificacion de que es el baseline cerrado)
mm_versions = set()
for p in sorted(DIAG_DIR.glob("case-*.diagnosis.json")):
    mm_versions.add(json.loads(p.read_text(encoding="utf-8")).get("mm_version"))
print("Version(es) de b0_mm encontradas en los 29 diagnosticos crudos:", mm_versions)
assert mm_versions == {"1.1.0"}, "se esperaba unicamente la version 1.1.0 (baseline cerrado con topologia)"
""")

# =========================================================================================
run_cell(r"""
## 1. Resumen global de la campana (29 casos)

Distribucion de resultados: diagnosticado vs. abstenido (y, dentro de abstenido, por que motivo).
""", kind="markdown")

run_cell(r"""
status_counts = df["b0.diag.status"].value_counts()
reason_counts = df.loc[df["b0.diag.abstained"], "b0.diag.reason"].value_counts()

print("Estado del diagnostico (29 casos):")
print(status_counts.to_string())
print()
print("Motivo de abstencion (de los", int(df['b0.diag.abstained'].sum()), "abstenidos):")
print(reason_counts.to_string())

# cruce contra metrics.json oficial (no debe divergir)
assert int(status_counts.get("diagnosed", 0)) == metrics["abstencion_b0"]["diagnosticados"]["n"]
assert dict(reason_counts) == metrics["abstencion_b0"]["por_motivo"]
print("\nVerificado: coincide exactamente con metrics.json oficial.")
""")

run_cell(r"""
labels = ["Diagnosticado", "Empate\n(TOP_BAND_TIE)", "Sin candidato\nelegible"]
values = [
    metrics["abstencion_b0"]["diagnosticados"]["n"],
    metrics["abstencion_b0"]["por_motivo"].get("TOP_BAND_TIE", 0),
    metrics["abstencion_b0"]["por_motivo"].get("NO_ELIGIBLE_CANDIDATE", 0),
]
colors = ["#2e7d32", "#ef6c00", "#c62828"]

fig, ax = plt.subplots(figsize=(6.5, 4.2))
bars = ax.bar(labels, values, color=colors)
for b, v in zip(bars, values):
    ax.text(b.get_x() + b.get_width() / 2, v + 0.3, f"{v}/29", ha="center", fontweight="bold")
ax.set_ylabel("N\u00famero de casos")
ax.set_title("Resultado de la campa\u00f1a de 29 casos \u2014 b0_mm v1.1.0 (baseline cerrado)")
ax.set_ylim(0, 22)
plt.tight_layout()
plt.show()
""")

# =========================================================================================
run_cell(r"""
## 2. Desglose de los 19 casos diagnosticados

De los que el motor SI emitio una causa raiz unica: cuantos aciertan servicio+tipo, cuantos
solo el servicio (tipo distinto), y cuantos fallan el servicio.
""", kind="markdown")

run_cell(r"""
diagn = metrics["abstencion_b0"]["diagnosticados"]
print(json.dumps(diagn, indent=2, ensure_ascii=False))

labels2 = ["Servicio + tipo\ncorrectos", "Solo servicio\ncorrecto\n(tipo distinto)", "Servicio\nincorrecto"]
values2 = [diagn["servicio_y_tipo_correctos"], diagn["servicio_correcto_tipo_distinto"], diagn["servicio_incorrecto"]]
assert sum(values2) == diagn["n"]

fig, ax = plt.subplots(figsize=(6.5, 4.2))
bars = ax.bar(labels2, values2, color=["#2e7d32", "#f9a825", "#c62828"])
for b, v in zip(bars, values2):
    ax.text(b.get_x() + b.get_width() / 2, v + 0.15, f"{v}/{diagn['n']}", ha="center", fontweight="bold")
ax.set_ylabel("N\u00famero de casos (de 19 diagnosticados)")
ax.set_title("Calidad del diagn\u00f3stico cuando el motor SI decide una causa \u00fanica")
plt.tight_layout()
plt.show()
""")

# =========================================================================================
run_cell(r"""
## 3. Tasas por subconjunto: recursos/contenedor (17 casos) vs. red (12 casos)

`recursos_contenedor_17` = cpu/memory/crashloop/oom; `red_12` = delay/loss. Con barras de error
del intervalo de confianza 95% (bootstrap, 10000 remuestreos, semilla 17 \u2014 ya calculado por
el evaluador oficial, no se recalcula aqu\u00ed).
""", kind="markdown")

run_cell(r"""
diag_b0 = metrics["diagnostico_b0"]
subsets = ["recursos_contenedor_17", "red_12", "todos_29"]
metric_keys = ["abstained", "service_hit", "type_hit", "strict_hit"]
metric_labels = ["Abstenido", "Servicio\ncorrecto", "Tipo\ncorrecto", "Servicio+tipo\n(estricto)"]

fig, ax = plt.subplots(figsize=(9, 5))
x = range(len(metric_keys))
width = 0.26
colors_sub = {"recursos_contenedor_17": "#1565c0", "red_12": "#ad1457", "todos_29": "#616161"}
sub_labels = {"recursos_contenedor_17": "Recursos/contenedor (n=17)", "red_12": "Red (n=12)", "todos_29": "Todos (n=29)"}

for i, sname in enumerate(subsets):
    rates = [diag_b0[sname][k]["rate"] for k in metric_keys]
    ci_lo = [diag_b0[sname][k]["ci95"][0] for k in metric_keys]
    ci_hi = [diag_b0[sname][k]["ci95"][1] for k in metric_keys]
    yerr = [[r - lo for r, lo in zip(rates, ci_lo)], [hi - r for r, hi in zip(rates, ci_hi)]]
    pos = [xi + (i - 1) * width for xi in x]
    ax.bar(pos, rates, width=width, label=sub_labels[sname], color=colors_sub[sname],
           yerr=yerr, capsize=3)

ax.set_xticks(list(x))
ax.set_xticklabels(metric_labels)
ax.set_ylabel("Tasa (IC 95% bootstrap)")
ax.set_ylim(0, 1.05)
ax.set_title("b0_mm v1.1.0: tasas por tipo de falla, con intervalo de confianza")
ax.legend()
plt.tight_layout()
plt.show()
""")

# =========================================================================================
run_cell(r"""
## 4. Exactitud por tipo de falla verdadero (los 6 tipos reales inyectados)
""", kind="markdown")

run_cell(r"""
por_tipo = metrics["por_tipo_verdadero"]
tipos = sorted(por_tipo.keys())
n_por_tipo = [por_tipo[t]["n"] for t in tipos]
strict_por_tipo = [por_tipo[t]["servicio_y_tipo_correctos"] for t in tipos]
servicio_por_tipo = [por_tipo[t]["servicio_correcto"] for t in tipos]
rate_strict = [s / n for s, n in zip(strict_por_tipo, n_por_tipo)]
rate_servicio = [s / n for s, n in zip(servicio_por_tipo, n_por_tipo)]

fig, ax = plt.subplots(figsize=(9, 5))
xpos = range(len(tipos))
w = 0.35
b1 = ax.bar([x - w/2 for x in xpos], rate_servicio, width=w, label="Servicio correcto", color="#1565c0")
b2 = ax.bar([x + w/2 for x in xpos], rate_strict, width=w, label="Servicio + tipo correctos (estricto)", color="#2e7d32")
for bars, nums in [(b1, servicio_por_tipo), (b2, strict_por_tipo)]:
    for b, n, tot in zip(bars, nums, n_por_tipo):
        ax.text(b.get_x() + b.get_width()/2, b.get_height() + 0.02, f"{n}/{tot}", ha="center", fontsize=9)
ax.set_xticks(list(xpos))
ax.set_xticklabels([f"{t}\n(n={n})" for t, n in zip(tipos, n_por_tipo)])
ax.set_ylabel("Tasa de acierto")
ax.set_ylim(0, 1.15)
ax.set_title("Exactitud por tipo de falla inyectada \u2014 b0_mm v1.1.0")
ax.legend()
plt.tight_layout()
plt.show()

print("Detalle por tipo:")
print(pd.DataFrame(por_tipo).T)
""")

# =========================================================================================
run_cell(r"""
## 5. Empate residual (`TOP_BAND_TIE`): los 6 casos que quedan

El cambio de topolog\u00eda redujo el empate de 11/29 a 6/29. \u00bfD\u00f3nde se concentran los que quedan?
""", kind="markdown")

run_cell(r"""
tie_rows = df[df["b0.diag.reason"] == "TOP_BAND_TIE"][["case_id", "true_service", "true_type", "group", "b0.diag.top_band_size", "b0.diag.candidate_hit"]]
tie_rows = tie_rows.rename(columns={"b0.diag.top_band_size": "tamano_banda_empatada", "b0.diag.candidate_hit": "verdadero_en_la_banda"})
print(tie_rows.to_string(index=False))

print()
print("Por grupo:")
print(tie_rows["group"].value_counts().to_string())
print()
print("Tamano de banda (cuantos servicios empatados en primer lugar):")
print(tie_rows["tamano_banda_empatada"].value_counts().sort_index().to_string())
print()
print(f"El servicio verdadero SI estaba dentro de la banda empatada en {tie_rows['verdadero_en_la_banda'].sum()}/{len(tie_rows)} casos.")
""")

run_cell(r"""
fig, axes = plt.subplots(1, 2, figsize=(11, 4.3))

grp_counts = tie_rows["group"].value_counts()
axes[0].bar(grp_counts.index.map({"recursos_contenedor": "Recursos/\ncontenedor", "red": "Red"}), grp_counts.values, color=["#1565c0", "#ad1457"])
for i, v in enumerate(grp_counts.values):
    axes[0].text(i, v + 0.05, str(v), ha="center", fontweight="bold")
axes[0].set_title("Empates residuales por grupo (n=6)")
axes[0].set_ylabel("N\u00famero de casos")

band_counts = tie_rows["tamano_banda_empatada"].value_counts().sort_index()
axes[1].bar(band_counts.index.astype(str), band_counts.values, color="#ef6c00")
for i, v in enumerate(band_counts.values):
    axes[1].text(i, v + 0.05, str(v), ha="center", fontweight="bold")
axes[1].set_title("Tama\u00f1o de la banda empatada")
axes[1].set_xlabel("N\u00famero de servicios empatados en 1\u00ba lugar")
axes[1].set_ylabel("N\u00famero de casos")

plt.tight_layout()
plt.show()
""")

# =========================================================================================
run_cell(r"""
## 6. Comparaci\u00f3n pareada: b0_mm vs. la variante de ablaci\u00f3n (solo m\u00e9tricas+K8s, sin trazas)

`ablacion_metricas_k8s` = variante sin trazas de red (solo m\u00e9tricas de recursos + reglas K8s).
\u00bfEn qu\u00e9 casos agrega valor tener trazas (b0_mm completo) sobre esta ablaci\u00f3n?
""", kind="markdown")

run_cell(r"""
pareado = metrics["pareado_b0_vs_ablacion_metricas_k8s"]
print(json.dumps(pareado, indent=2, ensure_ascii=False))

subsets2 = ["recursos_contenedor_17", "red_12", "todos_29"]
cats = ["ambos", "solo_b0_acierta_top1_strict", "solo_ablacion_acierta_top1_strict", "ninguno"]
cat_labels = ["Ambos\naciertan", "Solo b0_mm\n(con trazas)\nacierta", "Solo ablaci\u00f3n\n(sin trazas)\nacierta", "Ninguno\nacierta"]

fig, ax = plt.subplots(figsize=(9, 5))
x = range(len(cats))
width = 0.26
for i, sname in enumerate(subsets2):
    vals = [pareado[sname][c] for c in cats]
    pos = [xi + (i - 1) * width for xi in x]
    ax.bar(pos, vals, width=width, label=sub_labels[sname], color=colors_sub[sname])

ax.set_xticks(list(x))
ax.set_xticklabels(cat_labels)
ax.set_ylabel("N\u00famero de casos")
ax.set_title("b0_mm (con trazas) vs. ablaci\u00f3n sin trazas \u2014 acierto top1 estricto")
ax.legend()
plt.tight_layout()
plt.show()
""")

# =========================================================================================
run_cell(r"""
## 7. Hallazgos (basados \u00fanicamente en los n\u00fameros anteriores)

1. **El baseline cerrado (`b0_mm` v1.1.0) diagnostica 19/29 casos (65.5%)**, frente a 14/29 (48.3%)
   del baseline anterior sin topolog\u00eda \u2014 mejora real y medida, no proyectada.
2. **El empate (`TOP_BAND_TIE`) bajo de 11/29 a 6/29**, concentrado casi todo en el grupo
   recursos/contenedor; en los 6 casos que persisten, el servicio verdadero SI sigue dentro de
   la banda empatada (nunca se perdi\u00f3 por completo, solo quedo sin desempatar).
3. **La exactitud es muy desigual por tipo de falla**: `crashloop`, `memory` y `oom` llegan a
   100% de servicio+tipo correctos; `cpu` y, sobre todo, `delay`/`loss` (red) se quedan en 0% de
   acierto estricto (aunque el servicio verdadero SI suele estar en la banda superior: 5/6 en cpu,
   2/6 en delay, 3/6 en loss). El motor localiza razonablemente bien pero **no tipifica bien
   los fallos de red**.
4. **Las trazas s\u00ed aportan valor incremental**: en el pareado contra la ablaci\u00f3n sin trazas,
   hay casos donde `b0_mm` completo acierta y la ablaci\u00f3n no (y viceversa en menor medida),
   confirmando que ninguna de las dos se\u00f1ales (m\u00e9tricas+K8s vs. trazas) domina siempre a la otra.
5. **Conclusi\u00f3n para la tesis**: el cierre del baseline con topolog\u00eda resuelve una fracci\u00f3n real
   del problema de empate (no todo), y el punto d\u00e9bil que queda abierto no es el empate sino la
   **tipificaci\u00f3n de fallos de red** \u2014 un hallazgo distinto, que no se intent\u00f3 resolver en este
   cambio (correctamente, seg\u00fan lo acordado: el cambio se limit\u00f3 al empate, no a la calidad
   general del motor).
""", kind="markdown")


def write_notebook(out_path):
    nb = new_notebook(cells=cells)
    nb["metadata"] = {
        "kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"},
        "language_info": {"name": "python", "version": sys.version.split()[0]},
    }
    nbf.validate(nb)
    with open(out_path, "w", encoding="utf-8") as f:
        nbf.write(nb, f)
    print("Escrito:", out_path)


if __name__ == "__main__":
    write_notebook(r"C:\Users\JPbau\Documents\Ultimo Semestre\Tesis\b0_campana\resultados_b0\analisis_resultados\analisis_resultados_campana_run3.ipynb")
