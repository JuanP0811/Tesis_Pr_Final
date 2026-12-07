# Anexo 2 de evaluación (fijado el 2026-11-16 ANTES de calcular métricas de la campaña con el B0 único)
Archivo nuevo porque `ANEXO_EVALUACION_B0.md` y `REGLAS_EVALUACION_B0.md` están hasheados en el congelado y no se modifican.

1. **Un solo B0.** El resultado principal es el B0 único (`diagnoses_mm`). No se reporta `b0_dtf`. La ablación (`metrics_only` = solo métricas y `metrics_plus_k8s` = métricas más Kubernetes) sale de las predicciones intermedias del driver y es solo referencia, nunca una versión de B0.
2. **Correspondencia de tipos (vocabulario de los agentes):** oom→oom_killed, crashloop→crash_loop, cpu→cpu, memory→memory, **delay→network_delay, loss→network_loss**. Reemplaza la regla anterior de que los casos delay/loss quedaban fuera de vocabulario: B0 puede emitir esos tipos.
3. **Subconjuntos:** todos (29); recursos/contenedor (17: cpu, memory, oom, crashloop); red (12: delay, loss). Métricas de tipo y acierto estricto en los 29 y en cada subconjunto.
4. Métricas, reglas de empate, bootstrap (10.000, semilla 17, percentil 95 %) y sensibilidad sin contaminados (no aplica): como en `ANEXO_EVALUACION_B0.md`. Los empates en la banda superior son abstención; `strict_hit` exige estado `diagnosed`.
5. La ablación solo se evalúa en localización (no declara tipo).
6. Ninguna regla se modifica tras ver resultados. B0 se diseñó después de conocer resultados agregados de versiones anteriores (`HISTORIAL_VERSIONES.md`); los 29 casos son la campaña, y el falso positivo observado en dev0003 está declarado como limitación.
