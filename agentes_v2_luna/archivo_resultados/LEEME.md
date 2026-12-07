# Resultados archivados

## p1-0.3.2: B1 frente a P1 en RCAEval (36 casos × 3 repeticiones), 2026-12-03
Este es el resultado definitivo de P1 p1-0.3.2: especialistas por fuente y un correlacionador de una sola
pasada. Queda archivado tal como se obtuvo para defenderlo en la tesis, aunque más adelante exista otra
versión de P1.

- `p1-0.3.2_rcaeval36_resultados_2026-12-03.zip` contiene:
  - las 6 carpetas de campaña;
  - `resultados_p032/`, con la evaluación, el informe y las figuras;
  - los congelamientos, el preregistro y los scripts de exportación y evaluación.
- El SHA-256 del zip está en `p1-0.3.2_rcaeval36_resultados_2026-12-03.zip.sha256`.
- Cada archivo tiene su hash en `agentesGPT/resultados_p032/SELLO_RESULTADOS_p1-0.3.2.json`. El agregado es
  `64375200b573eb31…` y cubre 20 137 archivos.
- El código que los produjo está congelado en `CONGELAMIENTO_p1-0.3.2.json`, con el agregado `fb9e1750…`, más
  su anexo de campaña.

**Resultado principal:** Top-1 en el holdout, B1 0,958 y P1 0,667 (IC de la diferencia [−0,44; −0,14]). El
informe completo está en `resultados_p032/evaluacion/INFORME_EVALUACION_P032.md`.

## Código congelado de p1-0.3.2
- `p1-0.3.2_codigo_congelado_2026-12-03.zip` contiene:
  - `src`, `prompts`, `schemas`, `config`, `scripts`, `tests`, `docs` y `analisis`;
  - los bootstraps, los congelamientos y las inspecciones nativas;
  - `agent_runtime` y `fixtures_rcaeval`.
- Su hash está en el `.sha256`.
- En `agentes_v2_luna`, los archivos de código de p1-0.3.2 quedaron de solo lectura. El desarrollo de P1 v4
  continúa por separado en `Tesis/P1v4`.
