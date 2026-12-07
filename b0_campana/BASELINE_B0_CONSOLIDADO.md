# B0 — cierre del baseline y flujo técnico de ejecución

**Versión congelada: `b0_mm` 1.2.0.** Este documento consolida (a) cómo se llegó a esa versión
y con qué evidencia queda respaldada, y (b) el flujo técnico reproducible: qué comando se
ejecuta en cada paso, qué archivos lee, qué archivos escribe.

## 1. Qué es B0

B0 es el baseline determinista de la tesis: reglas fijas (sin LLM), congeladas antes de evaluar,
que usan las mismas fuentes multimodales (métricas, logs, trazas, Kubernetes) y la misma
topología que después usarán los agentes B1/P1, y producen la misma salida estructurada. Sirve
para medir cuánto aporta el razonamiento con LLM frente a una lógica de decisión fija.

## 2. Línea de tiempo de versiones

Este fue un proceso iterativo: se empezó corriendo B0 contra casos de prueba con reglas separadas
por fuente (métricas por un lado, Kubernetes por otro, topología por otro), cada capa evaluada
por separado. Al ver los resultados agregados de esas primeras capas (buen desempeño en fallos de
recursos/contenedor, casi nulo en fallos de red) se identificó que el diagnóstico necesitaba
condiciones **multimodales**: reglas que combinen métricas, logs, trazas, Kubernetes y topología
en un solo motor, no evaluadas en silos. De ahí nació `b0_mm`, la capa de código que integra todas
las fuentes en una sola salida estructurada, y sobre la que se hicieron los dos ajustes
posteriores (desempate por topología y desempate secundario) hasta llegar a la versión final.

| Versión | Qué cambió |
|---|---|
| `b0_core` + `b0_k8s` | Reglas sobre métricas + Kubernetes, sin trazas |
| `b0_dtf` | + topología y precedencia temporal |
| `b0_mm` 1.0.1 | Unificación: un solo B0 multimodal, con trazas (T, F, D originales; tipos `network_*`) |
| `b0_mm` 1.1.0 | + desempate por topología (bit `D_topology`/`T_topology`, por OR con las trazas) |
| `b0_mm` 1.2.0 (**final**) | + desempate secundario de banda superior (evidencia directa de métrica, luego número de hallazgos de traza independientes) |

Cada cambio está declarado como post-hoc en `HISTORIAL_VERSIONES.md`, con la evidencia que lo
motivó y el resultado medido antes/después — nunca se ajustó un umbral mirando a ciegas, y nunca
se maquilló un cambio como si hubiera estado pre-registrado.

**Cómo se llegó a la versión final**: se partió de evaluar las fuentes por separado (métricas,
Kubernetes, topología) y, al ver que ninguna por sí sola bastaba para diagnosticar bien casos de
red, se construyó `b0_mm` como el motor determinista multimodal único de B0: combina evidencia de
métricas (CPU/memoria vía la regla `V2.LA.NATIVE_SHIFT`), eventos de Kubernetes (reinicios y
terminaciones vía las reglas K1-K5), trazas (latencia y tasa de error PRE/POST vía `TR-LAT`/
`TR-ERR`) y topología declarada del servicio (desempate por orden de aparición de la anomalía y
por relación llamador-llamado), todo puntuado con pesos fijos (10×A + 3×F + 2×T + 1×D) y agrupado
en bandas de empate. Sobre ese mismo motor, ya con las cuatro fuentes integradas, se añadió
después el desempate secundario (sección 3) cuando se vio que los empates de la banda superior no
estaban usando toda la evidencia ya calculada.

## 3. El cambio final: desempate secundario (1.1.0 → 1.2.0)

**Problema detectado**: corriendo B0 1.1.0 contra los 12 casos de RCAEval, 7 de 12 abstenían por
empate exacto (`TOP_BAND_TIE`), sin señalar ningún candidato — cero información útil.

**Investigación**: en los 7 empates, el servicio causante real SIEMPRE estaba entre los 2-4
candidatos empatados. El motor ya acotaba bien; solo fallaba el último paso de desambiguación.
Se encontraron dos señales que el motor ya calculaba pero el desempate ignoraba:

1. **Evidencia directa de métrica** (`A_metrics > 0`: CPU/memoria propia del servicio, no
   inferida). Si solo uno de los empatados la tiene, gana ese.
2. **Número de hallazgos de traza independientes.** Si la señal anterior no discrimina, gana
   quien tenga más llamadores/operaciones distintas mostrando degradación — el causante real
   suele verse afectado desde varios lados; una víctima downstream arrastrada por otro servicio
   suele mostrar solo una arista (la de quien la arrastra).
3. Si ninguna de las dos discrimina a un único candidato, se sigue absteniendo exactamente igual
   que antes — el cambio nunca inventa una respuesta donde de verdad no hay evidencia suficiente.

**Implementación**: `mm/b0_mm/tiebreak.py` (función pura `resolve_variant_tie`, no muta su
entrada), enganchada justo después de construir las bandas de puntuación, sin tocar
`variant.py`, `components.py` ni `b0_combine` (paquete compartido con otro subsistema). Cuando
resuelve el empate, reparte la banda empatada en dos (ganador solo + el resto) para que ambos
archivos de salida (`diagnosis.json` y `result_b0.json`) queden coherentes entre sí.

**Verificación antes de aplicarlo a ciegas**: 74/74 pruebas (66 preexistentes sin ningún cambio
de comportamiento + 8 nuevas), y luego se reejecutó la campaña real de 29 casos propios ANTES de
confiar en el cambio para RCAEval.

## 4. Resultado final medido (las dos campañas)

### 29 casos propios (campaña real, cluster Online Boutique)

| Métrica | 1.0.1 (sin trazas) | 1.1.0 (+ topología) | **1.2.0 (+ desempate secundario)** |
|---|---|---|---|
| Diagnosticados | 14 | 19 | **24** |
| Abstenidos por empate | 11 | 6 | **1** |
| Abstenidos sin candidato | 4 | 4 | 4 (sin cambio) |
| Acierto de servicio (top1, /29) | — | 13 (0,45) | **18 (0,62)** |
| Acierto estricto servicio+tipo (/29) | — | 9 (0,31) | **11 (0,38)** |
| Recursos/contenedor (17), acierto estricto | 6 (0,35) | 9 (0,53) | 9 (0,53; sin cambio — el desempate no toca tipo) |
| Red (12), acierto estricto | 0 | 0 | 0 (sin cambio; limitación conocida, no corregida) |

**Cero regresiones**: los 5 empates que se resolvieron acertaron el servicio real en los 5; los
casos que ya acertaban o fallaban antes del cambio siguen exactamente igual (`servicio_incorrecto`
se mantuvo en 6 en ambas versiones).

### 12 casos de RCAEval (benchmark externo, RE2-OB)

| Métrica | 1.1.0 | **1.2.0 (final)** |
|---|---|---|
| Diagnosticados | 5 | **12** |
| Abstenidos | 7 | **0** |
| Acierto de servicio | 2/12 (17%) | **9/12 (75%)** |
| Acierto estricto servicio+tipo | — | **8/12 (67%)** |

## 5. Lo que NO se tocó (limitaciones conocidas, declaradas, no corregidas)

- **Fallos de red (delay/loss) en los 29 casos propios**: 0% de acierto estricto, sin cambios en
  ninguna versión. El mecanismo de onset usado para el desempate por topología solo mira
  CPU/memoria, no ayuda aquí por diseño.
- **`case-0001` de RCAEval** (CPU real en `checkoutservice`): sigue mal diagnosticado — pero NO
  por empate. `checkoutservice` tiene evidencia directa pero pierde por 1 punto porque el bono de
  topología (`D_topology`) favorece a su víctima downstream (`productcatalogservice`), que
  solo se ve afectada porque `checkoutservice` (el verdadero enfermo) la llama más lento. El
  desempate secundario nunca actúa aquí porque nunca hay empate exacto. Se presentó al
  investigador como hallazgo aparte (corregir la fórmula de puntuación, no solo el desempate) y
  se decidió dejarlo documentado sin tocar por ahora.
- **Falso positivo conocido en `dev0003`** (caso sin fallo real): `b0_mm` señala
  `currencyservice`/`network_delay` por una sola arista con cambio marginal. Decisión del
  investigador (Opción A, tomada antes de esta serie de cambios): no ajustar la regla de latencia
  para no sobreajustar a un solo caso dev.

## 6. Flujo técnico de ejecución (reproducibilidad)

### 6.1 Visión general: 5 pasos, un motor final

```
convert → pilot → k8s → combine  →  mm  →  (official / evaluación externa)
└────── orquestados por b0_drive ──────┘   └─ b0_pipeline / evaluar_b0_oficial.py
```

Los 4 primeros pasos preparan evidencia por caso (sin decidir nada); `mm` es el único paso que
produce el diagnóstico final. `convert`/`pilot`/`k8s`/`combine` son los mismos para cualquier
fuente de datos (cluster real o RCAEval) — lo único que cambia entre fuentes es cómo se producen
los 6 archivos de entrada por caso (sección 6.3).

### 6.2 Paso por paso

**Paso 1 — `convert`** (paquete `convert/case_to_b0`)
```
python -m case_to_b0 convert --case-dir <fuente>/<caso> --out-root <work>/convert \
    --purpose <texto> --authorization-basis <texto> [--campaign-scope case-a,case-b,...]
```
- Lee: `<caso>/metrics.json`, `<caso>/logs.jsonl` (formato exportador, sección 6.4).
- Escribe: `work/convert/inputs/<caso>/` (parquet determinista), `work/convert/permits/<caso>.permit.json`, `work/convert/audit/<caso>.conversion_audit.json`.

**Paso 2 — `pilot`** (paquete `core/src/rca_b0/v2/pilot_cli.py`)
```
python -m rca_b0.v2.pilot_cli run --permit work/convert/permits/<caso>.permit.json \
    --job-root work/jobs/<caso> --output-root work/pilot/<caso> \
    --units-registry core/frozen_inputs/units_registry.v1.json \
    --operational-units core/frozen_inputs/operational_units.v2.json --integration-pilot
```
- Lee: el `permit.json` del paso 1.
- Escribe: `work/pilot/<caso>/ranking_decision_v2.json`, `heuristic_findings_v2.json` — evidencia de métricas (regla `V2.LA.NATIVE_SHIFT`), sin trazas ni Kubernetes.

**Paso 3 — `k8s`** (paquete `rca_k8s`)
```
python -m rca_k8s evaluate --case-dir <fuente>/<caso> --out work/k8s/<caso>.json
```
- Lee: `<caso>/metrics.json` (`services.<svc>.over_time`, `series.container_ready`), `<caso>/k8s_state.json` (`events_grouped`).
- Escribe: `work/k8s/<caso>.json` — evaluación de las reglas K1-K5.

**Paso 4 — `combine`** (paquete `combine/b0_combine`)
```
python -m b0_combine combine --pilot-dir work/pilot/<caso> --k8s-json work/k8s/<caso>.json \
    --case-id <caso> --out work/predictions/<caso>.prediction.json
python -m b0_combine aggregate --predictions-dir work/predictions \
    --expected-cases <lista> --out work/predictions_aggregate.json
```
- Lee: salidas de los pasos 2 y 3.
- Escribe: `work/predictions/<caso>.prediction.json` (variantes `b0_core`/`b0_k8s`), y el agregado de la campaña.

Orquestación de los pasos 1-4 (uno por caso, en secuencia): `b0_drive run --mode {dev|campaign} --cases-root <fuente> --work-root <work> [--cases c1,c2,...] [--freeze ../FREEZE.json]`.

**Paso 5 — `mm`** (paquete `mm/b0_mm`) — el motor de diagnóstico
```
python -m b0_mm batch --run-dir <work> --cases-dir <fuente> --out-dir <work>/diagnoses_mm
```
- Lee, por caso: `ranking_decision_v2.json`/`heuristic_findings_v2.json` (paso 2), `k8s/<caso>.json` (paso 3), `predictions/<caso>.prediction.json` (paso 4, de aquí saca el universo de servicios candidatos), y **directamente de la fuente** (no del `work`) `traces_agg.json`, `missing_signals.json`, `manifest.json`. Opcional: el parquet de métricas + manifiesto de experimento del `convert/inputs`, para el desempate por topología (onset de CPU/mem); si no están, ese bit queda en 0 sin romper nada.
- Escribe: `work/diagnoses_mm/diagnoses/<caso>.diagnosis.json`, `results/<caso>.result_b0.json`, `diagnoses_aggregate.json`, `mm_components.json`.

**Paso 6 (opcional) — congelado formal y evaluación externa**
```
python -m b0_drive freeze create/verify --out|--freeze ...
python -m b0_mm freeze create/verify --localization-freeze ... --diag-freeze ... --dtf-freeze ... --out|--freeze ...
python evaluar_b0_oficial.py --run-dir <work> --truth-dir <verdad> --out-dir <eval>
```
`evaluar_b0_oficial.py` lee `diagnoses_mm/diagnoses/*.json` + `predictions/*.json` + los `.jsonl` de verdad, y escribe `metrics.json` (tasas con IC 95% bootstrap) y `casos.json`.

### 6.3 Dos fuentes de datos, un mismo pipeline desde "convert" en adelante

**29 casos propios** (cluster real Online Boutique): el exportador en vivo
(`exportador/rca_exporter`) produce directamente los 6 archivos de la sección 6.4 por caso, en
`agentes/fixtures_reales/case-20XX/`. Desde ahí corre exactamente el flujo de 6.2, sin pasos
adicionales.

**12 casos de RCAEval** (benchmark externo RE2-OB, sin cluster): la fuente son 4 archivos crudos
por caso en `rca_blind_runs/case-000X/` (`<caso>_metrics.parquet`, `<caso>_logs.parquet`,
`<caso>_traces.parquet`, `<caso>_experiment_manifest.json`) — formato nativo de RCAEval, no el
del exportador. El paquete nuevo `rcaeval_to_case` (en `b0_campana/rcaeval_to_case/`) construye a
partir de esos 4 archivos los mismos 6 archivos de la sección 6.4 (replicando la semántica del
exportador real, incluida la agregación de trazas PRE/POST), dejando `k8s_state.json` y los
campos de Kubernetes **deliberadamente vacíos** (RCAEval no tiene telemetría de clúster; no se
fabrica ningún valor). Desde ahí corre exactamente el mismo flujo de 6.2, sin tocar ningún
paquete de producción.

```
python -m rcaeval_to_case build --case-dir rca_blind_runs/<caso> --case-id <caso> --out-dir <carpeta_destino>/<caso>
```

### 6.4 Los 6 archivos por caso que consume el pipeline (formato "exportador")

| Archivo | Quién lo lee | Contenido |
|---|---|---|
| `metrics.json` | `convert` (paso 1), `k8s` (paso 3) | Ventana PRE/POST + por servicio: series `cpu_usage_cores`/`memory_working_set_bytes` (señal real) y, para K8s, `over_time`/`series.container_ready` (vacío si no hay telemetría de clúster) |
| `logs.jsonl` | `convert` (paso 1) | Una línea JSON por entrada de log: `service`, `ts_ns`, `line` |
| `k8s_state.json` | `k8s` (paso 3) | `events_grouped`: eventos de Kubernetes (vacío si no hay telemetría) |
| `traces_agg.json` | `mm` (paso 5), directo de la fuente | Aristas agregadas PRE/POST por `(origen, destino, operación)`: conteo, errores, p50/p90 |
| `missing_signals.json` | `mm` (paso 5), directo de la fuente | Qué señales faltan y por qué (honesto, nunca se omite) |
| `manifest.json` | `mm` (paso 5), vía `load_topology` | Solo necesita `topology_file_sha256` — fija qué topología de servicio usar |

## 7. Dónde queda todo

- **Código**: `b0_campana/mm/b0_mm/` (motor, versión 1.2.0); `b0_campana/mm/tests/test_mm.py`
  (74 pruebas); `b0_campana/HISTORIAL_VERSIONES.md` (cronología completa con cada decisión y su
  evidencia).
- **29 casos propios**: fuente en `agentes/fixtures_reales/case-20XX/`; corrida de referencia
  (1.1.0) en `C:/rca_runs/b0_campana/campana_run3/`, versión final (1.2.0) en
  `campana_run3_mm120/`; evaluación oficial en `campana_run3_evaluacion/` y
  `campana_run3_mm120_evaluacion/` — **todavía no copiados a la carpeta de la tesis en
  Documents** (pendiente si se quiere ahí).
- **12 casos RCAEval**: fuente en `rca_blind_runs/case-0001`..`case-0012`; conversión intermedia
  en `C:/rca_runs/rcaeval_baseline0/cases_dir/`; resultado final copiado a
  `resultados_egt_rcaeval/resultados_baseline0/` (dentro de la tesis en Documents) —
  diagnósticos finales en `work/diagnoses_mm_v120/`, evaluación en
  `EVALUACION_baseline0_vs_rcaeval.json`, informe en `INFORME_baseline0_vs_rcaeval.md`.
- **EGT de RCAEval** (verdad de referencia de los 12 casos, consolidada por separado):
  `resultados_egt_12_casos/evaluator_private/case-00XX_egt_final_v1.0.json`.

## 8. Pendiente para un cierre técnico completo

El cierre de la versión 1.1.0 tuvo un archivo de congelado formal con hash
(`FREEZE_B0_v3.json`, verificado antes y después de ejecutar). **La versión 1.2.0 todavía no
tiene su propio archivo de congelado formal** (sería `FREEZE_B0_v4.json`, vía
`b0_mm freeze create`) — los resultados de arriba ya están medidos y son reales, pero el sellado
formal con hash de código/perfil/topología para esta versión exacta aún no se generó.
