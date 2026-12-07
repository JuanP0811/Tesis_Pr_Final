# Decisiones de diseño de P1 (variante Codex/Luna)

Fecha: 14 de noviembre de 2026. Decisiones del usuario, tomadas tras el plan de P1.

1. **Campaña.** Se corre sobre los 29 casos cuando B1 y P1 estén implementados.
   El cambio de B1 que habilita campañas (lista de hashes de caso, modo campaña) se
   hace al final, no antes.
2. **Sin límites de consumo.** No se impone presupuesto de tokens ni de llamadas; los
   tokens se miden y se reportan. Para ambos métodos, el tope de llamadas y el plazo
   por caso del código se fijan tan altos que no actúan como presupuesto; el plazo solo
   evita procesos colgados. Mismos valores para B1 y P1.
3. **Prompts genéricos.** P1 parte de prompts sin ajustes hechos mirando casos de
   desarrollo (no se portan los `prompts_especialistas_v2` de Gemini). El bloque
   diagnóstico común es literal respecto de `prompts/b1.md`; lo verifica
   `tests/test_p1_prompts.py`.
4. **Especialista fallido: opción A.** Se continúa con ese rol marcado como forzado
   (hallazgos vacíos y registros crudos parciales). Reglas fijadas de antemano:
   - todo caso con un rol forzado se marca y se reporta aparte; los resultados se
     presentan con y sin esos casos;
   - los fallos de infraestructura (cuota, caída del CLI, cierre) pueden repetirse en
     carpeta nueva con la misma regla para B1 y P1;
   - los fallos de calidad diagnóstica no se repetían. **Modificada el 15-nov-2026** (ver decisión 9).
5. **Una sola corrida por caso y método.** Sin repeticiones, salvo las excepciones de la decisión 9.
6. **Sesiones.** Una sesión `codex exec` por rol (metrics, logs, traces, k8s, rca),
   secuenciales, orquestadas por el controlador. Cada sesión sigue siendo única,
   fresca y efímera, sin subagentes de Codex.

Los límites de tamaño de `schemas/findings.schema.json` (20 observaciones, 10 sospechosos,
240 caracteres por texto) son cotas de formato de salida iguales a las de la campaña
Gemini, no presupuestos de consumo.

7. **Variante B: el correlacionador ve hallazgos y registros citados (decisión del usuario, 15-nov-2026).**
   La versión inicial (variante A, decidida por el implementador y no confirmada) dejaba que el `rca`
   leyera todos los registros crudos de los especialistas. El usuario no estuvo de acuerdo: el sentido de
   los especialistas es que filtren, y se quiere medir su efecto. Ahora el pool sellado contiene todos los
   hallazgos validados y, de los registros originales, **solo los que algún hallazgo validado cita**
   (`observations` y `suspects`). El resto queda en la auditoría privada y el `rca` no lo recibe. El `rca`
   sigue citando únicamente IDs entregados por `read_findings`. Cambios: `src/rca_gpt/p1/pool.py`
   (`build_pool`), `prompts/p1/rca.md`, descripción de `read_findings` en `session.py`.
   Alternativas descartadas: A (todo el crudo) y C (solo hallazgos, sin registros).
   Efecto medido en `dev0001`: 0,69 M tokens de entrada frente a 1,83–2,49 M con la variante A.
8. **Un rol forzado** aporta cero hallazgos del modelo y, con la variante B, **ningún registro** al
   pool (no cita nada). El controlador añade una nota `missing_signals` (origen `controller_note`) para
   que el `rca` no trate esa fuente como normal. Sus registros entregados quedan en la auditoría.
9. **Repetición de fallos de calidad: una vez, ambos métodos (decisión del usuario, 15-nov-2026).** Un
   fallo de calidad (el finalizador rechaza la salida) puede repetirse una sola vez en carpeta nueva,
   con `retry --allow-quality-retry`. Los dos intentos quedan en el historial del caso y el caso se
   reporta como excepción a "una corrida por caso y método". Se aplicó en B1 a `case-2002` y `case-2017`
   (citas a registros no entregados). P1 no tuvo fallos de calidad que repetir. Los casos P1 aceptados con
   un rol forzado por calidad (`findings_invalid`, `output_not_json`) no se repiten y se reportan aparte.

## Estado

- Etapa 1 (contrato y prompts): hecha. `schemas/findings.schema.json`, `prompts/p1/`,
  `src/rca_gpt/p1/prompts.py`, `tests/test_p1_prompts.py` (14 pruebas).
- Etapas 2 y 3 (preparación, sesión y servidor MCP por rol, pool sellado, `read_findings`,
  finalizador): hechas y probadas sin modelo. Módulos en `src/rca_gpt/p1/` (`prepare`,
  `session`, `server`, `pool`, `finalize`, `cli`), pruebas en `tests/test_p1_core.py`
  (27 pruebas). Suite completa: 88 pruebas pasan. Ningún archivo de B1 se modificó.
- El finalizador P1 solo admite `offline_wiring_test`; los tipos con Codex llegan con el
  lanzador (Etapa 4). El servidor por rol aún no tiene la variante guardada
  (marcadores ready/closed ligados al aislamiento).
- Etapas 4 y 5 (especificación y etapas por rol, eventos, sellado, orquestador `run`, política
  `config/codex-release-p1.json`, validación local con sandbox y catálogo nativo por rol): hechas.
  Ver [LANZADOR_P1.md](LANZADOR_P1.md). Suite: 115 pruebas pasan. El piloto real sigue
  bloqueado (`model_execution_enabled=false`) hasta que el usuario lo autorice.
- Etapa 6 (piloto real): hecha, 2.º intento válido; ver [PILOTO_P1_LUNA_CASE_DEV0001_01.md](PILOTO_P1_LUNA_CASE_DEV0001_01.md).
- Etapa 7 (calibración): hecha; ver [ETAPA7_CALIBRACION.md](ETAPA7_CALIBRACION.md).
- Repeticiones de `dev0001` y `dev0003` (3 por método): hechas; ver [REPETICIONES_DEV.md](REPETICIONES_DEV.md).
- Etapa 8 (campaña): **hecha el 15-nov-2026** para B1 y P1 con los 29 casos (29 aceptados en cada método).
  Ejecutor `scripts/campaign.py`; registros en `RessultadosB1/` y `ResultadosP1/`; detalle y cifras en
  [CAMPANA.md](CAMPANA.md). Pendiente: evaluación de exactitud (Top-1, Top-3, MRR) contra el Ground Truth.
  Suite: 143 pruebas pasan.
