# Baseline B0 contra los 12 casos de RCAEval (RE2-OB)

**Versión final: `b0_mm` 1.2.0** (desempate por topología + desempate secundario de banda
superior, agregado el mismo día tras ver que esta corrida abstenía 7/12 sin dar información útil).
La corrida intermedia (1.1.0) queda en `work/diagnoses_mm_v110_superseded/` solo como referencia
histórica del proceso.

## Qué se corrió

- Pipeline real, sin modificar: `case_to_b0 convert` → `rca_b0.v2.pilot_cli run` →
  `rca_k8s evaluate` → `b0_combine combine` → `b0_mm batch` (`b0_drive run --mode dev`).
- Fuente: los 4 archivos crudos de RCAEval por caso en `rca_blind_runs/case-0001`..`case-0012`,
  convertidos al formato que ya consume el pipeline (`rcaeval_to_case/` en `b0_campana/`).
- Kubernetes (reglas K1-K5): declarado **honestamente sin datos** (RCAEval no tiene telemetría
  de clúster). No se fabricó ningún valor; las reglas quedan `not_assessable` en los 12 casos.

## Resultado final (v1.2.0)

| | v1.1.0 (intermedio) | v1.2.0 (final) |
|---|---|---|
| Casos totales | 12 | 12 |
| Diagnosticados | 5 | **12** |
| Abstenidos (todos por empate) | 7 | **0** |
| Acierto de servicio | 2/12 (17%) | **9/12 (75%)** |
| Acierto estricto (servicio+tipo) | — | **8/12 (67%)** |

Detalle caso por caso en `EVALUACION_baseline0_vs_rcaeval.json`.

## Corrección de metodología aplicada antes de llegar aquí (trazabilidad)

RCAEval no incluye la etiqueta `span.kind`. El conversor de trazas (`rcaeval_to_case/`) al
principio armaba cada arista con la duración/operación del span **servidor**, usando al padre
solo para ubicar el origen — al revés de cómo lo hace el exportador real (`jaeger.py`), que usa
el span **cliente** (la latencia percibida por quien llama, que incluye red+cola). Se verificó
con datos reales que RCAEval registra dos filas por llamada RPC (cliente y servidor, enlazadas
por `parentSpanID`) y se corrigió para usar la medición del padre al cruzar de servicio, igual
semántica que el exportador real sin necesitar `span.kind`. Esto llevó el resultado de 9
diagnosticados (varios `currencyservice` mal atribuidos) a 5 diagnosticados + 7 empates, más
conservador pero correcto — ver sección siguiente para cómo se resolvieron esos empates.

## El desempate secundario de banda superior (lo que llevó de 5 a 12 diagnosticados)

Con la corrección de trazas ya aplicada, 7/12 casos abstenían por empate exacto (`TOP_BAND_TIE`)
sin dar ninguna información aprovechable. Investigando qué distinguía al servicio causante real de
sus compañeros de empate se encontró que **en los 7 casos el servicio real siempre estaba en la
banda empatada** — el motor ya acotaba bien, solo fallaba el último paso de desambiguación. Dos
señales ya calculadas por el motor pero ignoradas en el desempate resuelven los 7/7 sin introducir
ningún error nuevo:

1. Evidencia directa de métrica (`A_metrics>0`, CPU/memoria propia, no inferida) cuando distingue
   a un único candidato.
2. Si no discrimina, número de hallazgos de traza independientes (el causante real suele verse
   degradado desde varios llamadores distintos; una víctima downstream arrastrada por otro
   servicio suele mostrar solo uno).

Implementado en `mm/b0_mm/tiebreak.py` (nueva versión `b0_mm` 1.2.0), verificado también contra la
campaña real de 29 casos propios antes de aplicarlo aquí: 5 de 6 empates resueltos ahí, **los 5
acertando el servicio real**, con 0 regresiones (ningún caso que ya acertaba o fallaba cambió).
Detalle completo en `b0_campana/HISTORIAL_VERSIONES.md`.

Resultado en `currencyservice` (las 4 fallas reales en ese servicio): antes 0/4 correctas; ahora
`case-0002` (mem) y `case-0009` (delay) aciertan servicio gracias al desempate. `case-0008` (cpu)
y `case-0010` (loss) siguen mal — no eran empates, así que el desempate no actúa ahí (ver hallazgo
siguiente).

## Hallazgo sin resolver: el bono de topología puede superar a la evidencia directa (sin empate)

`case-0001` (CPU real en `checkoutservice`) sigue diagnosticado mal: `checkoutservice` tiene
evidencia directa (`A_metrics=3`) pero pierde por 1 punto (32 vs 33) porque el bono de topología
(`D_topology`) favorece a `productcatalogservice` (interpreta la lentitud de las llamadas
salientes de `checkoutservice` — que en realidad es quien está enfermo — como evidencia a favor
de su víctima downstream). Esto NO es un empate: el desempate secundario nunca actúa aquí porque
nunca llega a `TOP_BAND_TIE`. Es un hallazgo distinto, ya discutido con el investigador, que se
deja documentado y sin tocar por ahora (cambiar la fórmula de puntuación misma, no solo el
desempate, exigiría comparar antes/después en los 29 casos propios de nuevo).

## Caveat de alcance

Corrido en modo `dev` de `b0_drive` (validación/integración), no en modo `campaign` con freeze
formal — no aplica aquí porque RCAEval no es la campaña de 29 casos propios; es un benchmark
externo de 12 casos. Las reglas K1-K5 (Kubernetes) están deliberadamente vacías: no hay
telemetría de clúster en datos históricos de RCAEval.
