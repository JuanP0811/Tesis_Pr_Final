# Preregistro: B1 contra P1 en RCAEval con p1-0.3.2 (36 casos × 3 repeticiones)

Escrito el 2026-12-02. En ese momento no se había lanzado ninguna corrida de p1-0.3.2 sobre estos casos ni se
había abierto ninguna verdad. El usuario ordenó lanzar la campaña el mismo día.

## Objetivo
Comparar B1, un agente único, con P1, formado por especialistas por fuente y el correlacionador `rca`. Las dos
arquitecturas usan las mismas fuentes, con las mismas descripciones, y el mismo criterio común. La versión
p1-0.3.2 corrige los defectos de entorno D1–D8 y A1–A2 (`PREREGISTRO_ARREGLO_INFRA.md`) y C1–C7
(`AUDITORIA_PRECONGELAMIENTO.md`). La única diferencia que queda entre los dos métodos es su arquitectura, que
se declara en la sección 4 de la auditoría.

## Casos
- **Holdout:** 24 casos RCAEval de Online Boutique, case-0013..0036. Son los mismos casos y hashes que
  `campaign_rcaeval_holdout_luna/cases.lock.json`. La verdad está en la carpeta privada del holdout y no se abre
  hasta que terminen las tres repeticiones, y solo con autorización del usuario.
- **EGT12:** 12 casos con verdad de evidencias (EGT), case-0001..0012. Son los mismos casos y hashes que
  `campaign_egt12_luna/cases.lock.json`. La EGT v1.0 está en `resultados_egt_12_casos/evaluator_private/` y no se
  usa hasta que terminen las tres repeticiones.
- Fuentes: métricas, logs y trazas. No hay estado de Kubernetes ni tabla de direcciones IP.
- Advertencias que se mantienen de los preregistros anteriores:
  - B0 y otros métodos usaron estos casos.
  - En la campaña de p1-0.3.1 ya se evaluaron B1 y P1 en ellos.
  - Los arreglos de p1-0.3.2 se dedujeron de auditar el código y las fuentes, no de los resultados por caso.
  - Aun así, los autores ya conocían esos resultados agregados, y esto se declara como limitación.

## Métodos congelados
- B1 y P1 corren el código congelado en `CONGELAMIENTO_p1-0.3.2.json` (hash agregado `fb9e1750…`), que se
  verifica con `scripts/freeze.py verify`.
- El dataset se detecta solo y cada rol recibe las fichas de fuente de RCAEval.
- Configuración: modelo `gpt-6-luna`, razonamiento `high`, Codex 0.167.2 y los mismos límites por sesión en los
  dos métodos (500 llamadas, 1800 s y 20 s por herramienta).
- P1 no lanza el especialista de Kubernetes, porque la fuente no se recolectó (A1). El pool lo declara.
- Lo único que cambia después del congelamiento son los archivos de la sección "Habilitación". Sus hashes
  están en `CONGELAMIENTO_p1-0.3.2-campana.json`.

## Repeticiones y orden
- Hay 3 repeticiones. Cada una es una carpeta de campaña con su propia semilla. Dentro de cada carpeta, el plan
  entrelaza B1 y P1 caso a caso.

  | Repetición | Holdout | EGT12 |
  |---|---|---|
  | r1 | `campaign_p032_holdout_r1` (semilla 20261202) | `campaign_p032_egt12_r1` (semilla 20261212) |
  | r2 | `campaign_p032_holdout_r2` (semilla 20261203) | `campaign_p032_egt12_r2` (semilla 20261213) |
  | r3 | `campaign_p032_holdout_r3` (semilla 20261204) | `campaign_p032_egt12_r3` (semilla 20261214) |

- Orden de lanzamiento: holdout r1, EGT12 r1, holdout r2, EGT12 r2, holdout r3 y EGT12 r3. Una carpeta se
  empieza solo cuando termina la anterior.

## Reglas de ejecución
- Un fallo de infraestructura (cuota, red o proceso) se repite en una carpeta nueva con `--retry-infra`, hasta
  3 intentos por trabajo.
- Un fallo de calidad (una salida que rechaza el finalizador) no se repite y cuenta como fallo.
- Un especialista forzado de P1 se marca y se reporta aparte.
- Entre trabajos no se cambian prompts, código, políticas ni casos. Si algo obligara a cambiarlos, la campaña
  se detiene y se declara.

## Evaluación (al cerrar las tres repeticiones de un conjunto)
**Holdout.** Usa las mismas métricas que `PREREGISTRO_RCAEVAL_HOLDOUT.md`:
- Primarias:
  - Top-1 y Top-3 del servicio raíz, contando los rechazos como fallo;
  - calidad de la evidencia del primer puesto.
- Secundarias:
  - tipo de falla;
  - Top-1 del ranking crudo;
  - abstenciones;
  - tokens.
- `frontendservice` equivale a `frontend`.

**EGT12.** Usa las mismas reglas que `PREREGISTRO_EGT12.md` y su adenda: el emparejamiento de
`analisis/egt_matching.py` (sha `dc399c60…`, sin cambios) y la unidad "evidencias del primer sospechoso".

**Agregación de las repeticiones:**
- Métrica principal de cada método: la proporción sobre todas las corridas, es decir, 72 casos × repetición
  en el holdout y 36 en EGT12.
- Se reporta también el valor de cada repetición y su rango.
- Por caso se reporta en cuántas de las 3 repeticiones acierta cada método. Esa cifra sirve para medir la
  estabilidad.
- La diferencia entre métodos se reporta con un intervalo bootstrap que remuestrea casos, conservando juntas
  las repeticiones de cada caso.

**Comparación con p1-0.3.1.** La comparación con las campañas `campaign_rcaeval_holdout_luna` y
`campaign_egt12_luna` (una repetición) es exploratoria: describe el efecto de los arreglos, pero no es el
resultado principal.

## Habilitación
La campaña se habilitó así:
- `campaign_enabled=true` en `config/codex-release.json` y `config/codex-release-p1.json`, y en sus copias de
  `config/release/*.luna.json`;
- los dos tests de política (`tests/test_launcher_contracts.py` y `tests/test_p1_launch.py`) exigen ahora ese
  valor.

No cambió nada más.
