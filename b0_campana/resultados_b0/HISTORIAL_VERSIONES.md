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
