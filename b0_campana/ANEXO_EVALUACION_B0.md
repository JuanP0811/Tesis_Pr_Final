# Anexo a REGLAS_EVALUACION_B0.md (documento aparte para no alterar el hash del congelado)
---
## Anexo 2026-11-16 (fijado antes de ejecutar el scorer; el investigador autorizó leer la verdad solo para métricas agregadas)
Verdad: `agentes/agentesGPT/inyecciones/verdad_campana.jsonl` (17 casos: cpu 6, memory 4, crashloop 4, oom 3) + `verdad_delay_loss.jsonl` (12 casos: delay 6, loss 6) = case-2001…2029, sin contaminados ni errores.
**Vocabulario.** B0 solo puede emitir `oom_killed`, `crash_loop`, `memory`, `cpu`. Los 12 casos `delay`/`loss` quedan fuera de ese vocabulario por construcción.
Reglas: (1) métricas de SERVICIO (localización) sobre los 29 casos y sobre los dos subconjuntos (17 con tipo en vocabulario, 12 de red); (2) métricas de TIPO y `strict_hit` solo sobre los 17 casos en vocabulario;
en los 12 de red `type_hit`, `strict_hit` y `candidate_type_hit` son falsos por construcción y NO se interpretan como error de razonamiento; el acierto estricto sobre 29 se reporta aparte con ese denominador y su advertencia.
(3) Capas: `b0_core`, `b0_k8s`, `b0_dtf` (localización con las bandas de cada variante); diagnóstico: capa `diagnose` (sobre b0_k8s) y `dtf`. (4) Comparación pareada b0_k8s vs b0_dtf por conteo de casos discordantes, sin p-valores.
(5) Bootstrap por casos, 10.000 remuestreos, semilla 17, percentil 95 % (igual que el evaluador online). (6) Sensibilidad sin contaminados: no aplica (`contaminado=false` en los 29).
(7) Ninguna regla, umbral ni peso se modifica tras ver resultados; cualquier cambio posterior se declara como post-hoc y exploratorio, con los resultados originales intactos.
