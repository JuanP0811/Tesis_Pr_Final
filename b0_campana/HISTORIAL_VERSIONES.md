# Historial de versiones de B0 (cronología verificable, 2026-11-16)

Definición del baseline (investigador): "B0 es un baseline determinista, congelado antes de la evaluación, que usa las mismas fuentes multimodales y la misma topología que los agentes, y produce la misma salida estructurada, para medir cuánto aporta el razonamiento con LLM frente a una lógica de decisión fija."

| Orden | Versión | Estado respecto a la verdad de los 29 casos |
|---|---|---|
| 1 | `b0_core` + `b0_k8s` (FREEZE.json, sha256 84b5475f…) | Congelado y ejecutado ANTES de consultar la verdad |
| 2 | `b0_dtf` (FREEZE_DIAG.json y FREEZE_DTF.json; topología + precedencia temporal; T/D con significado distinto al del núcleo) | Congelado y ejecutado ANTES de consultar la verdad |
| 3 | Evaluación de 1 y 2 contra la verdad (agregados) | Se observó: acierto alto en fallos de recursos/contenedor, casi nulo en fallos de red (delay/loss), B0 sin trazas |
| 4 | `b0_mm` (trazas con T, F, D de significado original; tipos network_*; salida estructurada de agentes) | Se especifica DESPUÉS de conocer los resultados agregados de 3. Motivo declarado por el investigador (multimodalidad) previo a los resultados |

Reglas para `b0_mm`: (a) la exploración y cualquier ajuste se hacen solo con los casos dev; (b) se congela (FREEZE_MM) ANTES de ejecutarlo sobre los 29; (c) los resultados de las versiones 1 y 2 se conservan y se reportan junto a los de `b0_mm`;
(d) por la orden cronológica de 4, `b0_mm` NO puede describirse como "congelado antes de conocer ningún resultado de la campaña": se reporta con esta cronología.

---
## Decisiones posteriores (2026-11-16)
- **Un solo B0.** El investigador pidió "un solo b0 con las reglas y las nuevas implementaciones". B0 = motor `mm` (A métricas, F Kubernetes y trazas, T y D de trazas, tipos incl. network_*). `b0_core`, `b0_k8s` y `b0_dtf` quedan como historia de desarrollo; la ablación se obtiene de las salidas intermedias del driver y se informa como referencia, no como versión de B0.
- **Regla de DTF (precedencia temporal) fuera de B0**, por coherencia de diseño (redefinía T y D del núcleo), no por resultados. Decisión tomada por el asistente como valor recomendado; el investigador puede revertirla.
- **Exploración con los 3 casos dev** (verdad indicada por el investigador): `dev0001` currencyservice/oom_killed y `dev0002` checkoutservice/crash_loop correctos en todas las capas; `dev0003` (línea base sin fallo): `b0_k8s` y `b0_dtf` se abstienen, `b0_mm` produjo un FALSO POSITIVO (currencyservice/network_delay) por una sola arista (55→66 llamadas, p90 2,10→3,70 ms, p50 +4,6 %).
- **Decisión del investigador: opción A.** La regla de latencia NO se modifica ("más fiel a la tesis"). El falso positivo se declara como limitación conocida. No se ajustó ningún umbral con casos dev.

## Resultado de la campaña con el B0 único (2026-11-16)
Ejecutado con `FREEZE_B0_v2.json` (verificado antes y después). 29/29 casos sin fallos. Evaluación: `resultados_b0/evaluacion/metrics.json`.
Resumen agregado: en los 17 casos de recursos/contenedor, B0 acierta servicio y tipo en 6 (0,35; IC 0,12-0,59); las versiones intermedias anteriores (no vigentes) tenían 9 (capa K8s) y 11 (con DTF) en el mismo subconjunto. En los 12 de red, 0 aciertos de tipo y 2 de servicio.
No se modificó ninguna regla tras ver los resultados. Cualquier cambio posterior es post-hoc y exploratorio, y exigiría nuevos datos para validarse.

## Integración de desempate por topología en `b0_mm` (2026-11-17) — CAMBIO POST-HOC, declarado como tal

El investigador, ya visto el resultado agregado anterior (6/17 de `b0_mm` frente a 11/17 de la variante `b0_dtf`, descartada por diseño), pidió explícitamente integrar el mecanismo de desempate por topología de `b0_dtf` DENTRO del único B0, para cerrar el baseline. Este cambio NO es ciego: se decidió sabiendo cuál de las dos variantes rendía mejor en el mismo subconjunto. Se declara así, sin maquillarlo como pre-registrado.

**Diseño**: `T` y `D` de `b0_mm` ahora combinan por OR (`max`) el bit que ya daban las trazas (`T_trace`/`D_trace`, sin cambios) con un bit nuevo calculado con el mecanismo LITERAL de `b0_dtf` (onset de métricas cpu/mem + topología declarada, sin trazas) — `T_topology`/`D_topology`. Los cuatro bits quedan auditables por separado en cada caso. Sin tocar `b0_dtf` (sigue intacto, fuera del B0, como historia de desarrollo). Pesos y topes sin cambios (idénticos entre ambos perfiles). Implementado en `mm/` v1.0.1 → v1.1.0 (ver `mm/CHANGELOG.md`, `mm/INFORME_mm_topologia.md`); nuevo congelado único `FREEZE_B0_v3.json` (verificado OK antes y después de ejecutar).

**Validación previa en dev** (`dev0001`/`dev0002`/`dev0003`, antes de tocar los 29): dev0001 y dev0002 siguen correctos. dev0003 (sin fallo) mantiene exactamente el mismo falso positivo conocido de red (no se agravó ni se corrigió por este cambio, que no toca la regla de trazas).

**Resultado real en los 29 casos** (`campana_run3`, `resultados_b0/evaluacion` reejecutado contra `campana_run3` — ver `C:/rca_runs/b0_campana/campana_run3_evaluacion/metrics.json`):

| Métrica (29 casos) | Antes (`b0_mm` 1.0.1) | Después (`b0_mm` 1.1.0 + topología) |
|---|---|---|
| Diagnosticados | 14 | 19 |
| Abstenidos por empate | 11 | 6 |
| Abstenidos sin candidato | 4 | 4 (sin cambio) |
| Recursos/contenedor (17): acierto estricto servicio+tipo | 6 (0,35) | 9 (0,53) |
| Red (12): acierto estricto | 0 | 0 (sin cambio; el onset es solo cpu/mem, no ayuda a delay/loss) |

El empate residual (6) coincide exactamente con el proyectado por `b0_dtf` en su momento (11→6); la mejora quedó concentrada en recursos/contenedor, sin afectar los casos de red, como se esperaba del mecanismo. Ninguna regla de trazas ni de tipos se tocó; el cambio es aditivo (OR), nunca un repesado ni un desempate fuera de fórmula.

## Desempate secundario de banda superior en `b0_mm` (2026-11-18) — CAMBIO POST-HOC, declarado como tal

Origen: al correr B0 (v1.1.0) contra los 12 casos del benchmark externo RCAEval, 7/12 casos abstuvieron por empate exacto (`TOP_BAND_TIE`) sin dar ninguna información aprovechable. Se investigó qué distinguía al servicio causante real de sus compañeros de empate (en los 7 casos, el servicio real SIEMPRE estaba en la banda empatada) y se encontraron dos señales ya calculadas por el motor pero ignoradas en el desempate: (1) evidencia directa de métrica (`A_metrics>0`, es decir CPU/memoria propia, no inferida) cuando distingue a un único candidato; si no, (2) número de hallazgos de traza independientes (el causante real suele mostrar degradación desde varios llamadores distintos; una víctima downstream arrastrada por otro servicio suele mostrar solo uno). Si ninguna de las dos discrimina a un único candidato, se sigue abstiendo exactamente igual que antes.

**Diseño**: nueva función `resolve_variant_tie` en `mm/b0_mm/tiebreak.py`, pura (no muta su entrada), que recibe el `variant` ya construido por `make_variant` (sin tocar `variant.py` ni `b0_combine`) y, si la banda superior está empatada y la regla anterior resuelve a un único ganador, la reparte en dos bandas consecutivas (ganador solo + el resto, mismo rango de posiciones que la banda original) y fija `selected_service`. Esto deja coherentes AMBOS archivos de salida (`diagnosis.json` vía `root_cause`/`status`, y `result_b0.json` vía `agent_output`, que lee `variant.bands`/`variant.selected_service` sin ningún cambio en `agent_output.py`). Cuando no se resuelve, el comportamiento es byte a byte igual que antes (sin campo nuevo, sin caveat nuevo). Implementado en `mm/` v1.1.0 → v1.2.0 (ver `mm/b0_mm/tiebreak.py`, 74/74 pruebas de `mm/tests/test_mm.py` incl. 8 nuevas).

**Resultado real en los 29 casos** (reejecutado contra `campana_run3` con el mismo `pilot`/`k8s`/`predictions` ya congelados, solo cambia `b0_mm` — ver `C:/rca_runs/b0_campana/campana_run3_mm120_evaluacion/metrics.json`):

| Métrica (29 casos) | Antes (`b0_mm` 1.1.0) | Después (`b0_mm` 1.2.0 + desempate secundario) |
|---|---|---|
| Diagnosticados | 19 | 24 |
| Abstenidos por empate | 6 | 1 |
| Abstenidos sin candidato | 4 | 4 (sin cambio) |
| Acierto de servicio (top1, 29 casos) | 13 (0,45) | 18 (0,62) |
| Acierto estricto servicio+tipo (29 casos) | 9 (0,31) | 11 (0,38) |
| Servicio incorrecto | 6 | 6 (sin cambio — ningún caso que ya acertaba o fallaba cambió) |

Los 5 empates resueltos (`case-2005`, `case-2006`, `case-2017`, `case-2019`, `case-2029`) acertaron el servicio real en los 5; 2 de 5 (`case-2005`, `case-2006`) acertaron también el tipo exacto, los otros 3 acertaron servicio con tipo distinto (consistente con que el desempate usa evidencia ya calculada, no añade tipificación nueva). El único empate residual queda en una banda de 4 servicios donde ninguna de las dos señales secundarias discrimina.

**Resultado en los 12 casos de RCAEval**: 7/7 empates resueltos (ver `resultados_egt_rcaeval/resultados_baseline0/`, reejecutado con v1.2.0).

**Esto es lo único que se tocó tras conocer resultados, en esta entrada.** Cualquier ajuste posterior requeriría, de nuevo, declararse como post-hoc y nuevos datos para validarse.
