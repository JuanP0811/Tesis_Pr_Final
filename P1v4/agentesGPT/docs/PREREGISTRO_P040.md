# Preregistro: B1 contra P1 con p1-0.4.0 en el holdout RCAEval (24 casos × 2 repeticiones)

Escrito el 2026-12-04. En ese momento no se había lanzado ninguna corrida de p1-0.4.0 sobre estos casos. El
usuario ordenó lanzar la campaña ese mismo día, con 2 repeticiones, sobre los 24 casos del holdout.

## Cambio respecto del plan aprobado
El plan de p1-0.4.0 (`docs/PLAN_P040.md`) preveía evaluar en los 29 casos propios recolectados de nuevo. Esa
recolección no está terminada: está detenida en case-2020 mientras se corrige la restauración de red
(`ejecutor_campana`, fase 6). Por eso el usuario decidió evaluar en el holdout. Los 29 casos propios quedan como
réplica posible, con su propio preregistro.

## Objetivo y preguntas
Comparar B1 (agente único) con P1 en la versión p1-0.4.0, en la que el rca puede consultar a los especialistas.
Las dos arquitecturas usan las mismas fuentes, fichas, modelo y límites.

- **P-1 (principal).** Top-1 y Top-3 del servicio raíz de B1 y de P1 v4.
- **P-2 (protocolo).** Dentro de P1 v4, ¿las respuestas de los especialistas acercan o alejan el Top-1 de la
  verdad? Se mide como el cambio del ranking provisional (rca de la ronda 0) al final, comparado con el cambio que
  produce una segunda pasada sin respuestas (condición de control).
- **P-3 (costo).** Tokens y tiempo por método, y cuánto añade cada ronda en P1.

No se plantea ninguna hipótesis direccional: los pilotos no permiten anticipar el signo del efecto.

## Casos
- Holdout RCAEval de Online Boutique: 24 casos, case-0013..0036. Los hashes son los mismos que
  `campaign_rcaeval_holdout_luna/cases.lock.json` (comprobado al escribir `campaign_p040_holdout_r*/cases.lock.json`).
- Fuentes: métricas, logs y trazas. No hay estado de Kubernetes, y P1 no lanza ese especialista; el pool lo declara.
- La verdad está en la carpeta privada del holdout y **no se abre** hasta que terminen las dos repeticiones, y solo
  con autorización del usuario.
- **Limitación que se declara.** Los autores conocen los resultados por caso de p1-0.3.2 en este holdout, cuya
  verdad se abrió con autorización para evaluar esa versión. La motivación de p1-0.4.0 (el rca elige al llamador
  aunque tenga la evidencia del servicio verdadero) salió del análisis de esos errores.
  - Ningún prompt ni parámetro se ajustó con casos del holdout: los dos pilotos usaron solo EGT12 0002, 0009,
    0004, 0005 y 0011.
  - Aun así, el holdout no es ciego para el diseño de la v4, y el resultado debe leerse con esa reserva.

## Métodos congelados
- Código, prompts, esquemas, políticas y tests en `CONGELAMIENTO_p1-0.4.0.json`. Se verifica con
  `scripts/freeze.py verify` antes de cada repetición.
- Los archivos de habilitación y este preregistro se sellan en `CONGELAMIENTO_p1-0.4.0-campana.json`.
- **B1:** su código (`src/rca_gpt/*.py`, `prompts/b1.md`, `prompts/common.md` y `prompts/fuentes/`) es idéntico al
  de p1-0.3.2. Solo cambian sus archivos de política.
- **P1 v4:**
  - La ronda 0 es igual a la de p1-0.3.2, salvo que el prompt del rca incluye el bloque de consultas.
  - Hasta 2 rondas de consulta, con un máximo de 3 consultas por ronda.
  - El especialista ve las hipótesis en orden A/B barajado con semilla.
  - Cada especialista consultado responde en una sesión nueva, con un tope de 60 llamadas y 600 s.
  - El rca de la ronda 2 está obligado a diagnosticar.
- Modelo `gpt-6-luna`, razonamiento `high`, Codex 0.167.2 (copia propia en `P1v4/tools`). Los dos métodos tienen
  los mismos límites por sesión: 500 llamadas, 1800 s y 20 s por herramienta.

## Repeticiones y orden
| Repetición | Carpeta | Semilla |
|---|---|---|
| r1 | `campaign_p040_holdout_r1` | 20261205 |
| r2 | `campaign_p040_holdout_r2` | 20261206 |

- Dentro de cada carpeta, el plan entrelaza B1 y P1 caso a caso, con orden aleatorio y semilla (48 trabajos).
- r2 empieza solo cuando r1 termina sin trabajos pendientes. Entre repeticiones no se mira ninguna verdad.
- Se eligieron 2 repeticiones en vez de 3 para ahorrar cuota. Por caso hay 0/2, 1/2 o 2/2 aciertos, y un 1/2 se
  reporta como inestable.

## Condición de control
- En cada corrida de P1 v4 aceptada con al menos una consulta aceptada se lanza una sesión rca nueva
  (`scripts/control_p040.py`, la misma lógica de los pilotos). Usa el pool v0 y el prompt de la ronda 0, y no
  recibe respuestas.
- Se registra en `control/<corrida>/control.json` y en el estado de la campaña (evento `control`).
- No cambia la categoría del trabajo ni entra en P-1 ni en P-3, aunque su costo se reporta aparte.

## Reglas de ejecución
- Un fallo de infraestructura (cuota, red o proceso) se repite en una carpeta nueva con `--retry-infra`, hasta 3
  intentos por trabajo. Dos fallos de infraestructura seguidos detienen la tanda.
- Un fallo de calidad (salida rechazada por el finalizador) no se repite y cuenta como fallo.
- Un especialista forzado de P1 se marca y se reporta aparte (`accepted_degraded`).
- Si falla una sesión de respuesta, sus preguntas quedan `sin_respuesta`. Si falla `rca.r<n>`, se conserva el
  diagnóstico anterior (`rca_fallback`). En ambos casos la corrida cuenta como aceptada, y se reporta.
- Entre trabajos no se cambian prompts, código, políticas ni casos. Si algo obligara a cambiarlos, la campaña se
  detiene y se declara.

## Evaluación (al cerrar las dos repeticiones)
**Primarias (P-1):** las mismas métricas que `PREREGISTRO_RCAEVAL_HOLDOUT.md`.
- Top-1 y Top-3 del servicio raíz, contando rechazos y fallos como error.
- Calidad de la evidencia del primer puesto.
- Las métricas se calculan como proporción sobre las 48 corridas de cada método, junto con el valor de cada
  repetición.
- Por caso se reporta en cuántas de las 2 repeticiones acierta cada método.
- La diferencia B1 − P1 v4 se reporta con un intervalo bootstrap que remuestrea casos, manteniendo juntas sus
  repeticiones.
- `frontendservice` equivale a `frontend`.

**Protocolo (P-2), solo en P1 v4:**
- tasa de corridas con consultas, consultas por corrida, rechazadas por motivo, destinos y veredictos;
- tabla de transición del Top-1, de la ronda 0 al final: acierto→acierto, acierto→error, error→acierto y
  error→error;
- efecto neto: (error→acierto) − (acierto→error), comparado con el mismo cálculo del control (ronda 0 → segunda
  pasada);
- fiabilidad de las respuestas: proporción de veredictos que apoyan la hipótesis cuyo origen es la verdad, por
  especialista;
- seguimiento: proporción de rondas en que el Top-1 del rca siguiente coincide con el veredicto recibido.

**Costo (P-3):** tokens de entrada, de entrada en caché y de salida, llamadas a herramientas y tiempo, por método.
En P1, además, desglose por ronda y costo del control aparte.

**Secundarias:**
- tipo de falla del primer puesto;
- Top-1 por servicio raíz;
- abstenciones.

**Comparación exploratoria con p1-0.3.2.** Se compara con `campaign_p032_holdout_r1..r3`: mismos casos y hashes,
3 repeticiones, verdad ya abierta. No es el resultado principal, por dos motivos: se corrió en otras fechas y no
entrelazada, y la versión 0.3.2 influyó en el diseño de la v4.

## Antecedentes (pilotos de desarrollo en EGT12, no confirmatorios)
- Piloto 1: 4/5 Top-1 y consultas en 1/5 casos.
- Piloto 2, con el disparador objetivo de la versión congelada:
  - 3/5 Top-1 y consultas en 5/5 casos;
  - 2 cambios de Top-1, 1 hacia la verdad y 1 alejándose;
  - el control también cambió en 1/5.

Detalle en `docs/PLAN_P040.md`.

## Habilitación
- `campaign_enabled=true` y `approval_scope="p040_holdout_luna"` en `config/codex-release.json`,
  `config/codex-release-p1.json` y sus copias en `config/release/*.luna.json`.
- Los dos tests de política (`tests/test_launcher_contracts.py` y `tests/test_p1_launch.py`) exigen esos valores.
- No cambia nada más.
