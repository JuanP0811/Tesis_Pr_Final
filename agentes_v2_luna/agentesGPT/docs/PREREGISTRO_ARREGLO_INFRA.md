# Preregistro: corrección del entorno de herramientas (p1-0.3.1 → p1-0.3.2)

Escrito el 2026-12-01, antes de modificar código. Código previo respaldado en
`../respaldos/codigo_p1-0.3.1-rcaeval_antes_arreglo_infra.tar.gz`.

## Objetivo
Que B1 y P1 diagnostiquen con toda la información del caso disponible, bien descrita y sin pérdidas silenciosas,
para que la comparación mida a los métodos y a los modelos y no al entorno. El objetivo de la tesis es medir el
trade-off entre B1 (agente único) y P1 (especialistas + correlacionador).

El arreglo debe servir para los dos tipos de dataset:
- casos RCAEval convertidos (`offline_case.json`);
- casos del exportador propio (`manifest.json`, p. ej. la campaña de 29 casos).

## Origen
Auditoría del 2026-12-01 sobre las campañas `campaign_egt12_luna` y `campaign_rcaeval_holdout_luna`.

El defecto principal se detectó mirando los fallos de los 24 casos del holdout con su verdad. Se declara así: esos
24 casos dejan de ser un holdout ciego. Para limitar el sobreajuste, el criterio de aceptación de este arreglo no
depende de ningún resultado diagnóstico.

## Defectos y corrección

| # | Defecto | Dataset | Corrección |
|---|---|---|---|
| D1 | `query_traces` no permite alcanzar los spans cliente: 15 de 37 grupos por caso con ninguna combinación de filtros. Las "aristas" llevan la duración y los códigos de estado del span **servidor** del destino. | RCAEval | Cada llamada llamador→destino se entrega con dos perspectivas etiquetadas: cliente (medida por el llamador, incluye red y espera) y servidor (tiempo dentro del destino), cada una con duración, conteo y códigos de estado. Las operaciones que no se pueden emparejar se etiquetan como tales. |
| D2 | Recorte silencioso: las respuestas se cortan a 12 000 caracteres descartando registros, sin forma de pedir el resto. | Ambos | Paginación con `cursor` en `query_metrics`, `query_logs` y `query_traces`. Ningún registro se descarta: la respuesta indica `next_cursor` hasta agotar los registros. |
| D3 | Descripciones de `query_traces`, `get_topology` y `query_logs` falsas para RCAEval ("sin filtros devuelve todas las aristas", "topología declarada", "hasta 100 grupos"). | RCAEval (y paginación en ambos) | Descripciones que dicen lo que la herramienta hace. La topología de RCAEval se describe como observada en spans e incompleta. |
| D4 | Los errores de parámetros llegan como "Consulta inválida o no disponible", sin el motivo. | Ambos | El agente recibe el mensaje de validación (texto propio del controlador, saneado). Los demás errores internos siguen siendo genéricos. |
| D5 | La serie `error` sin muestras en PRE aparece como "no_data", sin aviso de que la serie aparece en POST. | RCAEval | Aviso explícito "serie sin muestras en PRE y con muestras en POST" (y el caso inverso). No se imputa ningún cero. |
| D6 | `frontend` (métricas y logs) y `frontendservice` (trazas) aparecen como entidades separadas, sin explicación. | RCAEval | Nota de contexto: algunas entidades tienen nombres distintos según la fuente; list_services indica qué fuentes tiene cada nombre. No se fusionan. |

## Asimetrías estructurales de P1 (decisión del usuario, 2026-12-01)
- **A1. Especialista sin fuente.** Un especialista cuya fuente no se recolectó para ninguna entidad del caso no
  se lanza (p. ej. Kubernetes en RCAEval). Queda como rol omitido, no forzado, con una nota del controlador para
  el correlacionador. En los casos del exportador propio, con datos de Kubernetes, nada cambia.
- **A2. Descarte parcial.** Si un especialista entrega elementos inválidos (citan IDs no recibidos o salen del
  esquema), se descartan solo esos elementos y el resto se conserva, con una nota del controlador. El rol solo
  queda forzado si la entrega completa es inválida (no es un objeto con las tres secciones) o si la sesión falló.

## Qué no cambia
- Prompts de B1 y P1 (salvo las notas de contexto de D6, que son datos del caso), esquemas de diagnóstico,
  lógica de finalización, modelo, razonamiento y versión de Codex.
- La arquitectura de cada método:
  - B1 ve todas las fuentes en un solo contexto;
  - el correlacionador de P1 ve solo hallazgos y registros citados.
- Los datos: `offline_case.json` y los casos del exportador propio no se regeneran; el arreglo es solo de
  presentación.

## Pendiente de medir antes de congelar
- **Recorte de Codex.** En `code_mode`, la salida de cada ejecución JavaScript tiene un tope de 10 000 tokens.
  Se mide con una corrida de prueba con registro de sesión.
  - Si el modelo pierde información, se decide entre desactivar `code_mode` o reducir el tamaño de página.
  - La decisión es del usuario y se registra en una adenda.
- **Contexto de B1.** Con paginación, B1 puede leer más. Se mide el contexto máximo en la prueba de humo, y toda
  compactación se registra como evento.

## Criterio de aceptación (no depende de resultados diagnósticos)
1. **RCAEval (36 casos):**
   - todo grupo de trazas, toda arista (en ambas perspectivas), toda plantilla de log y toda serie de métricas del
     snapshot aparece en alguna respuesta, recorriendo los cursores de consultas válidas;
   - ningún registro se pierde ni se duplica entre páginas.
2. **Exportador propio (casos de `fixtures_reales`):** lo mismo para aristas, métricas y plantillas de logs.
3. Ninguna respuesta supera `max_result_chars`.
4. Los mensajes de validación son visibles.
5. A1 y A2 cubiertos por tests.
6. La suite existente pasa, con los tests ajustados solo donde el comportamiento cambió a propósito.

## Validación con modelo
Prueba de humo con B1 y P1 en 2 o 3 casos exploratorios (EGT12) y 1 o 2 casos del exportador propio. Sirve solo
para verificar el uso de las herramientas nuevas. No se mira el acierto para ajustar nada.

## Registro de implementación (2026-12-01)

### Ampliación de D2 durante la implementación
Encontrada aplicando el mismo criterio de alcanzabilidad, sin mirar resultados.

En los casos del exportador propio, `query_logs` entrega todas las plantillas en **un solo registro**. Hay hasta 600
plantillas por servicio y fase, y el tope de `max_groups` era 100. Con el arreglo:
- ese registro se reparte en partes que caben en una página, marcadas con `groups_part`;
- `max_groups` admite hasta 1000; el valor por defecto sigue en 10.

Resultado: en los casos verificados, todas las plantillas son alcanzables (antes faltaban unas 800 por caso).

### Archivos
- **Nuevo:** `src/rca_gpt/paging.py`, con la paginación (D2) compartida por ambos backends.
- **`src/rca_gpt/offline.py`:**
  - D1: `trace_calls` y `query_traces` con las perspectivas cliente y servidor;
  - D3: descripciones de `get_topology`, `query_traces` y `query_logs`;
  - D5: avisos de serie ausente;
  - D6: nota de nombres por fuente;
  - `make_backend` aplica la paginación también a los casos del exportador propio.
- **`src/rca_gpt/legacy.py`:** importaciones auxiliares.
- **`src/rca_gpt/tools.py` y `src/rca_gpt/p1/session.py`:** D4 (`denial_message`) y nota de topología según el dataset.
- **`src/rca_gpt/p1/prompts.py` y `src/rca_gpt/p1/runner.py`:** A1 (`source_collected`, rol omitido).
- **`src/rca_gpt/p1/pool.py`:** A2 (`filter_findings`) y A1 en el pool.
- **`src/rca_gpt/p1/finalize.py`:** registro de roles omitidos.
- **`src/rca_gpt/p1/prepare.py`:** `ARCHITECTURE_VERSION = "p1-0.3.2"`.
- **`agent_runtime/`:** sin cambios.

### Tests
- **Nuevo:** `tests/test_infra_fix.py`, con los criterios de aceptación. `RCA_FULL_REACHABILITY=1` recorre todos los
  casos.
- **Ajustados solo por el cambio de comportamiento buscado:**
  - `test_offline_rcaeval.py`: las descripciones incluyen la nota de paginación;
  - `test_p1_core.py`: A2, descarte parcial;
  - `test_transport_seal.py` y `test_p1_launch.py`: D4, el rechazo lleva el motivo de validación.

## Fase 2, primera tanda (2026-12-01, 12:44–12:50)
Corridas de humo con `local-validation/humo-032/medir.py`: el lanzador de campaña sin `--ephemeral`, para conservar
la sesión de Codex.

### D7. Aviso de reconexión tratado como fatal (corregido)
Con alta demanda del proveedor, Codex emite `{"type":"error","message":"Reconnecting... 2/5 (...)"}` y reintenta
por su cuenta. Los lectores de eventos (`events.py` de B1 y `RoleEvents` de P1) lo trataban como error fatal y
cortaban la sesión. Efecto asimétrico:
- en B1, el caso completo pasa a fallo de infraestructura y se reintenta;
- en P1, el especialista queda forzado y el caso se acepta degradado.

Ocurrió 8 veces en las campañas anteriores y 3 en esta tanda (B1 case-0011; especialistas logs y traces de P1
case-0008).

Corrección: el aviso de reconexión se cuenta (`transient_reconnects`) y no corta la sesión. Si Codex agota los
reintentos, falla por `turn.failed` o por su código de salida, como antes. Cualquier otro `error` sigue siendo
fatal.

### D8. Recorte de salida en `code_mode` (medido; decisión pendiente)
En B1 case-0008 el modelo agrupó 24 consultas en una sola ejecución JavaScript, con unos 54 000 tokens de salida.
Codex le entregó unos 10 000 y descartó el centro: `…44191 tokens truncated…`. Las otras 8 ejecuciones llegaron
completas. El contexto final fue de unos 53 000 de 258 000 tokens.

El recorte no depende de nuestro código: lo aplica Codex a la salida de cada ejecución de `code_mode`.

Las corridas de esta tanda no son resultados. Se repiten tras D7 y tras la decisión sobre D8.

### D8. Decisión del usuario (2026-12-01): avisar y medir
**No se puede desactivar `code_mode`.**
- Los modelos gpt-6 declaran `tool_mode=code_mode_only` en Codex 0.167.2.
- Con `features.code_mode=false`, la inspección del catálogo (sin inferencia) muestra que el ejecutor sigue presente
  y que, además, reaparecen APIs nativas anidadas (`apply_patch`, recursos MCP, reloj).
- Se mantiene la política aprobada (`isolation.CODE_MODE = True`; mismo `policy_sha256`).

**Avisar.** Una sola frase, idéntica en `prompts/b1.md` y `prompts/p1/auxiliaries.md`, dentro del párrafo que ya
describe el entorno de ejecución: indica el tope de 10 000 tokens por ejecución y cómo evitar el recorte (resumir
dentro del script o `max_output_tokens`). Describe el entorno; no da indicaciones diagnósticas.

**Medir.** `codex exec` se lanza sin `--ephemeral` en B1 y P1. Al terminar cada sesión, el controlador copia el
registro de Codex a `private/.../launcher/codex-session.jsonl` y escribe `codex-session-metrics.json`:
- ejecuciones;
- ejecuciones recortadas;
- tokens originales y omitidos.

Se reporta como covariable por corrida. La medición nunca hace fallar una corrida.

## Fase 2, segunda tanda
Mismos 6 trabajos, con D7 y D8 aplicados y con el lanzador normal (`medir.py` ya no es necesario).

### D8. Prueba corta: `tool_output_token_limit` = 100000 (B1, case-0011)
Codex acepta la clave en modo estricto. No entra en `auxiliary_policy_digest`, así que la política aprobada no
cambia.

Hallazgo al revisar las sesiones de la segunda tanda: tras el aviso en el prompt, los modelos usan el pragma
`// @exec: {"max_output_tokens": N}` y **eligen ellos mismos** presupuestos de 3 500 a 10 000 tokens.

| Corrida | Presupuesto pedido | Original | Conservado |
|---|---|---|---|
| Segunda tanda | 10 000 | 76 350 | 10 000 |
| Con el límite en 100 000 | 24 000 | 54 375 | 24 000 |
| Con el límite en 100 000 | 12 000 | 23 414 | 12 000 |

Codex respeta exactamente lo que el modelo pide. El recorte que queda:
- es visible para el modelo: la salida incluye "Warning: truncated output (original token count: N)";
- depende de una decisión del propio modelo, que conoce el tope y puede subirlo hasta 100 000.

Antes del aviso, el recorte era un límite oculto del entorno (10 000 por defecto).

Se mantiene `isolation.TOOL_OUTPUT_TOKEN_LIMIT = 100000`, para que el techo no limite al modelo; el aviso en el
prompt; y la medición por corrida.

### D8. Aviso con el techo declarado (2026-12-01)
El aviso decía el tope por defecto (10 000) pero no el máximo, así que el modelo elegía presupuestos sin conocer el
techo. Se añadió "de hasta 100000 tokens" a la frase, idéntica en `prompts/b1.md` y `prompts/p1/auxiliaries.md`.
`test_exec_output_cap_sentence_is_identical_and_matches_config` comprueba que la frase es idéntica en B1 y en todos
los roles de P1 y que la cifra coincide con `isolation.TOOL_OUTPUT_TOKEN_LIMIT`. Suite: 177 tests pasan.

Humo de confirmación (`local-validation/humo-032/correr-frase.sh`, `runs-frase/`, case-0011):

| Corrida | Ejecuciones recortadas | Tokens omitidos | Presupuestos pedidos |
|---|---|---|---|
| B1 | 1 de 10 | 25 991 (antes: 91 000 en la segunda tanda, 42 000 en la prueba corta) | ninguno (usa el valor por defecto) |
| P1 metrics | 1 de 6 | 7 984 | 7 000, 18 000, 30 000 |
| P1 logs | 1 de 6 | 7 846 | ninguno |
| P1 traces | 0 de 9 | 0 | ninguno |
| P1 rca | 0 de 9 | 0 | ninguno |

Sin fallos de infraestructura, sin roles forzados, sin rechazos de herramientas; trazas en ambas perspectivas.

**P1 quedó como `quality_failure`.** El rca citó `EV-f555dd4e` en el ranking sin incluir su interpretación
("Interpretaciones deben cubrir exactamente las citas sin duplicados"). Es un incumplimiento del contrato de salida
por parte del modelo: el rca no tuvo recortes, el validador (`finalize.validate_result`) es el mismo para B1 y P1 y
no cambió en este arreglo, y la campaña ya trata este caso según `docs/CAMPANA.md` (repetición solo por decisión
explícita). No es un defecto del entorno.

Defecto menor del script de humo (no de la campaña): `correr.sh` y `correr-frase.sh` imprimen `código=$?`
después de `$(date)`, así que siempre mostraban 0 (corregido con `rc=$?`). `scripts/campaign.py` usa `returncode` y no tiene este problema.
