# Resultados de B0 — campaña de 29 casos (case-2001 … case-2029)

Ejecutado el 2026-11-16 con el comando único `b0_pipeline run --mode campaign` y el congelado `FREEZE_B0_v2.json` (verificado antes y después de la corrida).
Corrida original: `C:/rca_runs/b0_campana/campana_run2` (fuera de OneDrive); esta carpeta es una copia verificada por hash.

## Un solo B0
Motor determinista con todas las reglas: A (cambio persistente de CPU/memoria), F (eventos Kubernetes y errores en trazas), T y D (trazas), tipo de falla (oom_killed > crash_loop > memory > cpu > network_loss > network_delay), bandas sin desempate.
Usa las mismas fuentes y la misma topología que los agentes y emite la misma estructura de salida.

## Dónde está cada resultado
- `official/online__<caso>__b0__r1/result.json`: el resultado de B0 por caso, en el formato de los agentes (ranking de hasta 3 candidatos, `failure_type`, evidencias). `official/index.json` los resume.
- `diagnoses_mm/diagnoses/<caso>.diagnosis.json`: diagnóstico completo (estado, causa raíz o candidatos, hallazgos de métricas, Kubernetes y trazas, desglose de puntuación). `diagnoses_mm/mm_components.json`: desglose A/F/T/D por servicio y caso.
- `pipeline_summary.json` y `pipeline_log.json`: estado de la ejecución (sin rutas absolutas ni relojes). `ablation_reference` es una referencia, no una versión de B0.
- `predictions/`, `pilot/`, `k8s/`, `convert/`, `jobs/`, `driver_log.jsonl`: salidas intermedias del flujo.
- `FREEZE_B0_v2.json`, `FREEZE.json`, `REGLAS_EVALUACION_B0.md`, `ANEXO_EVALUACION_B0.md`, `HISTORIAL_VERSIONES.md`: congelado, reglas de evaluación y cronología.

## Limitaciones declaradas
- La regla de latencia de trazas puede dar falsos positivos en ventanas sin fallo (observado en un caso dev). No se corrigió a propósito.
- Sin series temporales en las trazas no hay persistencia por bloques (solo agregados PRE/POST). `adservice`, `cartservice` y `shippingservice` no emiten spans: son no evaluables, no sanos.
- B0 no desempata: un empate en la banda superior es una abstención.
- B0 se diseñó después de conocer resultados agregados de versiones anteriores (ver `HISTORIAL_VERSIONES.md`).

## Evaluación contra la verdad — `evaluacion/`
Ejecutada después de la corrida con el scorer `evaluar_b0_oficial.py` y las reglas fijadas antes en `ANEXO_EVALUACION_B0.md` y `ANEXO_2_EVALUACION_B0.md` (verdad: `agentes/agentesGPT/inyecciones/`, 29 casos: 17 recursos/contenedor + 12 de red).
`metrics.json`: localización y diagnóstico de B0 y de la referencia de ablación, por subconjunto, con IC bootstrap por casos (10.000, semilla 17). `casos.json` incluye la verdad por caso: mantenerlo fuera de cualquier entrada de agentes.
