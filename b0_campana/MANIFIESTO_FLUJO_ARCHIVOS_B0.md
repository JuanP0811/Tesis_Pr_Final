# Manifiesto técnico: flujo de ejecución y archivos de B0

Documento de reproducibilidad. A diferencia de `HISTORIAL_VERSIONES.md` (qué cambió y por qué en
cada versión) y `RESUMEN_CIERRE_BASELINE_B0.md` (cierre narrativo), este documento es puramente
técnico: qué comando se ejecuta en cada paso, qué archivos lee, qué archivos escribe.

## 1. Visión general: 5 pasos, un motor final

```
convert → pilot → k8s → combine  →  mm  →  (official / evaluación externa)
└────── orquestados por b0_drive ──────┘   └─ b0_pipeline / evaluar_b0_oficial.py
```

Los 4 primeros pasos preparan evidencia por caso (sin decidir nada); `mm` es el único paso que
produce el diagnóstico final. `convert`/`pilot`/`k8s`/`combine` son los mismos para cualquier
fuente de datos (cluster real o RCAEval) — lo único que cambia entre fuentes es cómo se producen
los 6 archivos de entrada por caso (sección 3).

## 2. Paso por paso

### Paso 1 — `convert` (paquete `convert/case_to_b0`)
```
python -m case_to_b0 convert --case-dir <fuente>/<caso> --out-root <work>/convert \
    --purpose <texto> --authorization-basis <texto> [--campaign-scope case-a,case-b,...]
```
- **Lee**: `<caso>/metrics.json`, `<caso>/logs.jsonl` (formato exportador, ver sección 4).
- **Escribe**: `work/convert/inputs/<caso>/` (parquet determinista), `work/convert/permits/<caso>.permit.json` (permiso firmado con alcance/autorización), `work/convert/audit/<caso>.conversion_audit.json`.

### Paso 2 — `pilot` (paquete `core/src/rca_b0/v2/pilot_cli.py`)
```
python -m rca_b0.v2.pilot_cli run --permit work/convert/permits/<caso>.permit.json \
    --job-root work/jobs/<caso> --output-root work/pilot/<caso> \
    --units-registry core/frozen_inputs/units_registry.v1.json \
    --operational-units core/frozen_inputs/operational_units.v2.json --integration-pilot
```
- **Lee**: el `permit.json` del paso 1 (que a su vez referencia los parquet de `convert/inputs`).
- **Escribe**: `work/pilot/<caso>/ranking_decision_v2.json`, `work/pilot/<caso>/heuristic_findings_v2.json` — evidencia de métricas (regla `V2.LA.NATIVE_SHIFT`), sin trazas ni Kubernetes.

### Paso 3 — `k8s` (paquete `rca_k8s`)
```
python -m rca_k8s evaluate --case-dir <fuente>/<caso> --out work/k8s/<caso>.json
```
- **Lee**: `<caso>/metrics.json` (campos `services.<svc>.over_time` y `services.<svc>.series.container_ready`), `<caso>/k8s_state.json` (campo `events_grouped`).
- **Escribe**: `work/k8s/<caso>.json` — evaluación de las reglas K1-K5 (reinicios, `CrashLoopBackOff`, `OOMKilled`, etc.).

### Paso 4 — `combine` (paquete `combine/b0_combine`)
```
python -m b0_combine combine --pilot-dir work/pilot/<caso> --k8s-json work/k8s/<caso>.json \
    --case-id <caso> --out work/predictions/<caso>.prediction.json
python -m b0_combine aggregate --predictions-dir work/predictions \
    --expected-cases <lista> --out work/predictions_aggregate.json
```
- **Lee**: salidas de los pasos 2 y 3.
- **Escribe**: `work/predictions/<caso>.prediction.json` (variantes `b0_core` [solo métricas] y `b0_k8s` [métricas+K8s], bandas y servicios sin rankear), y el agregado de la campaña.

**Orquestación de los pasos 1-4** (uno por caso, en secuencia): `b0_drive run --mode {dev|campaign} --cases-root <fuente> --work-root <work> [--cases c1,c2,...] [--freeze ../FREEZE.json]`. En modo `campaign` exige lista de casos exacta y freeze; en modo `dev` no.

### Paso 5 — `mm` (paquete `mm/b0_mm`) — el motor de diagnóstico
```
python -m b0_mm batch --run-dir <work> --cases-dir <fuente> --out-dir <work>/diagnoses_mm
```
- **Lee, por caso**:
  - `work/pilot/<caso>/ranking_decision_v2.json` y `heuristic_findings_v2.json` (paso 2)
  - `work/k8s/<caso>.json` (paso 3)
  - `work/predictions/<caso>.prediction.json` (paso 4) — de aquí saca el universo de servicios candidatos
  - `<fuente>/<caso>/traces_agg.json`, `missing_signals.json`, `manifest.json` (**directamente de la fuente, no del `work`** — ver sección 4)
  - opcional: `work/convert/inputs/<caso>/<caso>_metrics.parquet` + `_experiment_manifest.json`, para el desempate por topología (onset de CPU/mem); si no están, ese bit queda en 0 sin romper nada.
- **Escribe**: `work/diagnoses_mm/diagnoses/<caso>.diagnosis.json` (diagnóstico completo, con `score_breakdown`, `tie_break` si aplica, `caveats`), `work/diagnoses_mm/results/<caso>.result_b0.json` (proyección mínima para el evaluador de agentes), `diagnoses_aggregate.json`, `mm_components.json`.

### Paso 6 (opcional) — congelado formal y evaluación externa
```
python -m b0_drive freeze create/verify --out|--freeze ...
python -m b0_mm freeze create/verify --localization-freeze ... --diag-freeze ... --dtf-freeze ... --out|--freeze ...
python evaluar_b0_oficial.py --run-dir <work> --truth-dir <verdad> --out-dir <eval>
```
`evaluar_b0_oficial.py` (en `resultados_b0/evaluacion/`) lee `work/diagnoses_mm/diagnoses/*.json` + `work/predictions/*.json` + los `.jsonl` de verdad, y escribe `metrics.json` (tasas con IC 95% bootstrap) y `casos.json` (fila por caso).

## 3. Dos fuentes de datos, un mismo pipeline desde "convert" en adelante

### 3a. 29 casos propios (cluster real Online Boutique, namespace `online-boutique`)
El exportador en vivo (`exportador/rca_exporter`, fuera de `b0_campana/`) produce directamente los
6 archivos de la sección 4 por caso, en `agentes/fixtures_reales/case-20XX/`. Desde ahí corre
exactamente el flujo de la sección 2, sin ningún paso adicional.

### 3b. 12 casos de RCAEval (benchmark externo RE2-OB, sin cluster)
La fuente son 4 archivos crudos por caso en `rca_blind_runs/case-000X/`
(`<caso>_metrics.parquet`, `<caso>_logs.parquet`, `<caso>_traces.parquet`,
`<caso>_experiment_manifest.json`) — formato nativo de RCAEval, no el del exportador. El paquete
nuevo `rcaeval_to_case` (en `b0_campana/rcaeval_to_case/`) construye a partir de esos 4 archivos
los mismos 6 archivos de la sección 4 (replicando la semántica del exportador real, incluida la
agregación de trazas PRE/POST), dejando `k8s_state.json` y los campos de Kubernetes
**deliberadamente vacíos** (RCAEval no tiene telemetría de clúster; no se fabrica ningún valor).
Desde ahí corre exactamente el mismo flujo de la sección 2, sin tocar ningún paquete de
producción (`convert`, `pilot`, `k8s`, `combine`, `mm` quedan intactos).

```
python -m rcaeval_to_case build --case-dir rca_blind_runs/<caso> --case-id <caso> --out-dir <carpeta_destino>/<caso>
```

## 4. Los 6 archivos por caso que consume el pipeline (formato "exportador")

| Archivo | Quién lo lee | Contenido |
|---|---|---|
| `metrics.json` | `convert` (paso 1), `k8s` (paso 3) | Ventana PRE/POST (`window`) + por servicio: series `cpu_usage_cores`/`memory_working_set_bytes` (señal real) y, para K8s, `over_time`/`series.container_ready` (vacío si no hay telemetría de clúster) |
| `logs.jsonl` | `convert` (paso 1) | Una línea JSON por entrada de log: `service`, `ts_ns`, `line` |
| `k8s_state.json` | `k8s` (paso 3) | `events_grouped`: eventos de Kubernetes (vacío si no hay telemetría) |
| `traces_agg.json` | `mm` (paso 5), directo de la fuente | Aristas agregadas PRE/POST por `(origen, destino, operación)`: conteo, errores, p50/p90 |
| `missing_signals.json` | `mm` (paso 5), directo de la fuente | Qué señales faltan y por qué (honesto, nunca se omite) |
| `manifest.json` | `mm` (paso 5), vía `load_topology` | Solo necesita `topology_file_sha256` — fija qué topología de servicio usar |

## 5. Dónde queda cada campaña

- **29 casos propios**: fuente en `agentes/fixtures_reales/case-20XX/`; corrida congelada de
  referencia en `C:/rca_runs/b0_campana/campana_run3/` (versión `b0_mm` 1.1.0) y
  `campana_run3_mm120/` (versión final 1.2.0); evaluación oficial en
  `campana_run3_evaluacion/` y `campana_run3_mm120_evaluacion/`.
- **12 casos RCAEval**: fuente en `rca_blind_runs/case-0001`..`case-0012`; conversión intermedia
  en `C:/rca_runs/rcaeval_baseline0/cases_dir/`; resultado final copiado a
  `resultados_egt_rcaeval/resultados_baseline0/` (dentro de la tesis en Documents).
