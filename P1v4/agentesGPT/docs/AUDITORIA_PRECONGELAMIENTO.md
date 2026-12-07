# Auditoría previa al congelamiento de p1-0.3.2 (2026-12-01)

Objetivo (pedido del usuario): descartar, antes de congelar, cualquier problema de las fuentes, de la información
que reciben los agentes o de su configuración, para que los fallos restantes sean atribuibles al modelo y al método.
Ninguna comprobación llamó al modelo ni miró resultados diagnósticos.

## 1. RCAEval (36 casos): sin problemas

**Fidelidad de la extracción.** Un verificador independiente (pandas/numpy, sin usar `agent_runtime`) recalculó
desde los parquet crudos, para cada caso y cada ventana:
- todas las series de métricas (n, media, mínimo, máximo, p50 y p90);
- el conteo de cada mensaje de log por servicio y fase;
- cada grupo y cada arista de trazas (conteo, códigos de estado, p50 y p90), y los huérfanos;
- la disponibilidad declarada por servicio y fuente, y la topología observada.

Resultado: **36/36 idénticos** a `offline_case.json`. Para validar el verificador se sembraron cinco errores en una
copia y los detectó todos.

**Alcance.** Con `RCA_FULL_REACHABILITY=1`, cada registro del snapshot se alcanza recorriendo las herramientas
(68/68 casos: 36 RCAEval y 32 propios).

**Fugas.** Ningún log ni operación contiene términos de inyección (chaos, stress, netem, inject, experiment, fault).

**Propio del dataset (se declara; no es defecto):**
- sin Kubernetes;
- logs de productcatalogservice solo en 3 casos, y currencyservice sin logs en 2;
- nombres distintos por fuente (frontend, frontendservice, frontend-external), ya avisados en las notas;
- `frontend-check` aparece como columna de métricas en case-0020;
- huérfanos de trazas por debajo del 1 % de los spans (máximo 3024 de 320 661, en case-0031).

## 2. Configuración de los agentes: sin diferencias

Comparé las especificaciones de ejecución reales de B1 y de los cuatro roles de P1 (humo `runs-frase`):
- **Iguales:** mismo binario de Codex 0.167.2, mismo modelo (`gpt-6-luna`), mismo razonamiento (`high`),
  `tool_output_token_limit=100000`, `code_mode` y las mismas funciones desactivadas.
- **Única diferencia:** el nombre del perfil de permisos de cada rol.
- **Límites por sesión:** iguales (500 llamadas, 1800 s, 20 s por herramienta); en P1 cada rol tiene los suyos, que
  es parte de su arquitectura. En el humo ninguna sesión pasó de 54 llamadas ni de 3 minutos.
- **Descripciones de las herramientas:** revisadas una a una en ambos datasets; coinciden con lo que la herramienta
  devuelve (incluido el máximo de 1000 en `max_groups`).
- **Contrato de salida:** la regla "una interpretación por cada ID citado" está escrita en `prompts/b1.md` y en
  `prompts/p1/rca.md`. El `quality_failure` del humo de P1 es, por tanto, del modelo.

## 3. Casos propios (29): línea base PRE contaminada en 19

**Hallazgo.** El ejecutor (`ejecutor_campana/ejecutor/runner.py`) restaura la falla después de exportar, al final de
la ventana POST. Luego espera unos 120 s de asentamiento, o nada si los pods no se reiniciaron, e inyecta el caso
siguiente. Pero la ventana PRE se define como los 300 s anteriores a la inyección. Por eso, en los casos lanzados en
cadena, la PRE cae dentro del caso anterior, con su falla todavía activa.

Solapamiento de la PRE con el caso anterior (hasta su `end_time`), según los manifiestos y
`inyecciones/verdad_*.jsonl`:

| Solapamiento | Casos |
|---|---|
| 293–300 s de 300 | 2002, 2004, 2006, 2011, 2013, 2016, 2019, 2022, 2024, 2026, 2028, 2029 |
| 167–180 s de 300 | 2003, 2005, 2012, 2014, 2015, 2017, 2025 |
| 0 s | 2001, 2007, 2008, 2009, 2010, 2018, 2020, 2021, 2023, 2027 |

**Comprobado en lo que reciben los agentes:**
- case-2002: la CPU de checkoutservice en PRE tiene una media de 0,200 núcleos, que es el límite. Es el estrés de
  CPU de case-2001; en case-2001 la PRE estaba en 0,001. En POST la CPU "baja" y eso parece una recuperación.
- case-2003: currencyservice conserva el pod con la falla OOM de case-2002.
- case-2017: aparece el pod de currencyservice terminado por OOMKilled en case-2016.

**Efecto:** la comparación PRE/POST, base de los dos métodos, compara contra una línea base con otra falla. Introduce
distractores y puede ocultar la señal verdadera cuando se repite el servicio, como en 2003 y 2004 (currencyservice)
o en 2014 (checkoutservice). Afecta igual a B1 y a P1, pero degrada la calidad de la fuente.

**No se puede corregir a posteriori:** `traces_agg.json` solo trae agregados por fase (`raw_spans_included: false`).
Además, la retención de Jaeger y Prometheus ya no cubre esas fechas.

**Persistente en el clúster (no es contaminación entre casos):** el pod `paymentservice-54748fdc4-6tbhs` arrastra
un `last_terminated_reason=OOMKilled` en PRE y en POST de los casos 2001–2017, 2021 y 2029. Es el distractor de
paymentservice ya observado. Es igual en ambas ventanas, así que no es una señal nueva, pero indica que
paymentservice estaba cerca de su límite de memoria.

**Decisión del usuario (2026-12-01):** los 29 casos se recolectan de nuevo, inyectando cada falla solo cuando el sistema haya vuelto a la normalidad (unos 300 s por inyección). La campaña empieza por RCAEval.

## 4. Código de B1 y P1: condiciones de competencia (2026-12-01, segunda pasada)

Revisados: prompts (`b1.md`, `p1/*.md`), sesiones de herramientas (`tools.py`, `p1/session.py`), backend RCAEval
(`offline.py`, `paging.py`), pool y lector de hallazgos (`p1/pool.py`), finalizadores (`finalize.py`,
`p1/finalize.py`), configuración (`case.py`, `p1/prepare.py`) y reparto de herramientas (`tool_roles.json`).

**Sin problemas:**
- La unión de las herramientas de los especialistas es exactamente el catálogo de B1, y todos usan el mismo
  backend.
- Las sesiones de B1 y de P1 aplican los mismos límites, la misma validación de argumentos y el mismo saneamiento.
- La validación final del diagnóstico es la misma función (`validate_result`). `source_assessment` de P1 solo se
  registra: no rechaza entregas.
- Datos de RCAEval: las ventanas duran 720 s en los 36 casos. Las series incompletas en POST son efecto de la
  falla (menos tráfico) y llevan el aviso D5.

**Defectos que afectan a P1 (información o mecánica):**
- **C1. Descripción falsa del especialista de logs en RCAEval.** `role-logs.md` dice que ve "primera y última
  aparición y un ejemplo", que puede filtrar por severidad y pedir hasta 100 grupos. En RCAEval nada de eso es
  cierto: no hay severidad, ni apariciones, ni ejemplos, y el máximo es 1000. En el exportador propio el máximo
  también es 1000.
- **C2. Descripción falsa del especialista de trazas en RCAEval.** `role-traces.md` describe el exportador propio
  ("aristas origen→destino, número de errores, arista cliente y raíz servidor"). En RCAEval cada llamada llega con
  perspectiva cliente y servidor, `status_counts`, operaciones sin emparejar y agregados servidor. B1 solo lee la
  descripción de la herramienta, que es correcta; el especialista lee las dos y se contradicen.
- **C3. `read_findings` no permite releer.** Un cursor ya entregado devuelve una página vacía. Si al correlacionador
  se le recorta una salida (`code_mode`) o pierde una página, no puede recuperarla. Las herramientas de B1 devuelven
  la misma página al repetir la consulta. Ya se vio con Terra: re-pedía cursores y recibía páginas vacías.
- **C4. Tope de esfuerzo anterior a la paginación.** `specialist.md` dice que "unas 15 a 40 consultas suelen
  bastar". Desde D2, un solo barrido de trazas en RCAEval ya son unas 28 páginas. B1 no tiene una indicación
  equivalente.

**Asimetrías de conocimiento (decisión del usuario):**
- **C5.** Los especialistas reciben una sección "Qué puede y qué no puede ver tu fuente", con orientaciones de
  dominio: el error de conexión como síntoma del llamador, comparar las perspectivas cliente y servidor, no
  proponer sospechosos por exclusión. B1 solo recibe las reglas comunes y las descripciones de las herramientas.
- **C6.** El prompt de B1 dice "examina las cuatro fuentes" y el del correlacionador, "los cuatro especialistas".
  En RCAEval son tres. Es menor, pero B1 gasta consultas en Kubernetes sin datos.

**Arquitectura de P1 (se mide, no se toca; se declara):**
- El correlacionador solo ve los registros que citaron los especialistas.
- Cada entrega tiene topes: 20 observaciones, 10 sospechosos y 20 IDs por elemento.
- El controlador agrega contrapartes de llamada.
- P1 dispone de un presupuesto por rol, y el especialista de Kubernetes no se lanza en RCAEval.
- Las entregas de los especialistas se filtran elemento a elemento, mientras que la de B1 se valida completa. El
  correlacionador se valida igual que B1.

**Hallazgo adicional:**
- **C7. Parámetro inservible en RCAEval.** `query_logs` publicaba `severity` con una enumeración vacía: ningún
  valor era válido. Se retira de la especificación RCAEval (`offline.py`); pasarlo sigue siendo un error.

## 5. Correcciones aplicadas (2026-12-02)

**Estructura de los prompts: método común y fichas de fuente por conjunto de datos.**
- `prompts/common.md`: el criterio diagnóstico común. Lo reciben B1, el correlacionador y los cuatro
  especialistas, con el mismo texto. Incluye las orientaciones que antes solo tenían los especialistas
  (C5): un valor igual en PRE y en POST no es un cambio; quien registra errores al llamar suele informar un
  síntoma; un cambio en solicitudes, errores o latencia puede venir de una dependencia; la ausencia de líneas
  o de spans no prueba ausencia de falla.
- `prompts/fuentes/{cluster,rcaeval}/{metrics,logs,traces,k8s,ip}.md`: fichas que solo describen qué
  contiene cada fuente y qué no. B1 y el correlacionador reciben todas; cada especialista, las de sus
  herramientas. El texto de cada ficha es el mismo en todos los roles.
- `src/rca_gpt/fichas.py` compone B1 y comparte la composición con `p1/prompts.py`. El conjunto de datos
  se detecta por el formato del caso (`offline.prompt_variant`). Desaparece `role-metrics.rcaeval.md`.
- C1 y C2: las fichas de logs y de trazas de RCAEval describen lo que la herramienta devuelve. La ficha de
  logs del clúster también se corrige: el máximo es 1000, no 100.
- C6: B1 dice "las fuentes disponibles, descritas más abajo". El correlacionador habla de "los especialistas
  de cada fuente disponible". Los especialistas hablan de "las demás fuentes disponibles".
- El aviso sobre la fotografía de Kubernetes pasa de `common.md` a la ficha de Kubernetes del clúster.

**Mecánica de P1.**
- C3: `FindingsPager` ya no guarda estado. La página depende solo del cursor: repetir un cursor devuelve la
  misma página, como en las herramientas de B1. La descripción de `read_findings` lo dice.
- C4: `specialist.md` aclara que seguir el cursor de una misma consulta no cuenta como consulta nueva.
  Además, si la fuente no muestra señal, el especialista lo declara en `missing_signals` en lugar de proponer
  un sospechoso por exclusión. Esta regla antes estaba solo en los roles de métricas y de logs.

**Tests nuevos.**
- `tests/test_p1_prompts.py`, con ambos conjuntos de datos:
  - el bloque común es idéntico en B1 y en cada rol;
  - fuera de las fichas, cada prompt compuesto es igual letra por letra en los dos conjuntos;
  - cada ficha llega con el mismo texto a B1, al correlacionador y solo a los especialistas que tienen su
    herramienta;
  - las fichas no contienen orientaciones de diagnóstico;
  - no quedan "cuatro fuentes" ni "cuatro especialistas";
  - cada conjunto de datos tiene su propia huella.
- `tests/test_fichas.py`: cada afirmación verificable de una ficha se contrasta con la especificación y con
  las respuestas reales del backend, en case-2001 y en case-0011. Cubre:
  - el catálogo de métricas;
  - por pod frente a por servicio;
  - el máximo y el valor por defecto de `max_groups`;
  - la severidad;
  - los campos de los grupos de logs;
  - las perspectivas y `status_counts` de trazas;
  - Kubernetes y direcciones recolectados o no.

  También comprueba que la ficha no contradice la descripción de la herramienta. Se validó sembrando tres
  errores: "hasta 100" en logs del clúster, severidad en logs de RCAEval y una perspectiva mal nombrada en
  trazas. Los tres fallaron el test.
- `tests/test_p1_core.py`: repetir un cursor de `read_findings` devuelve la misma página.

Prompts compuestos para revisión: `local-validation/prompts-compuestos/{cluster,rcaeval}-{b1,p1-<rol>}.md`.

## 6. Congelamiento de p1-0.3.2 (2026-12-02)

**Inspección del catálogo nativo** (`local-validation/inspeccion-032.sh`, sin inferencia):
- Se inspeccionaron B1 y los cinco roles de P1 en case-0001 (RCAEval) y en case-2001 (exportador propio).
- Los 12 informes quedan `approved_bounded_auxiliaries`, con los mismos `policy_sha256` (`7f2629f6…`) y
  `codex_sha256` (`6f65c42e…`) que los informes aprobados anteriores.
- Cada rol expone solo sus herramientas MCP y los tres auxiliares (`functions.exec`, `functions.wait` y
  `clock.sleep`), sin APIs nativas anidadas.
- Para el correlacionador se selló un pool vacío (`v2-luna-p1-native-01.outcomes.json`), como en la
  inspección anterior.
- `debug prompt-input` no renderiza las descripciones de las herramientas MCP. Esas descripciones las
  cubren los tests de sesión y de fichas.

**Políticas** (`config/codex-release.json` y `config/codex-release-p1.json`, con copia en
`config/release/*.luna.json`):
- `approval_scope=p032_rcaeval36_luna`.
- Autorizan solo los 36 hashes de RCAEval (case-0001..0036).
- Los informes aprobados son los de case-0001.
- `campaign_enabled=false`: `campaign.py` no lanza hasta la orden explícita del usuario, después del
  preregistro de la campaña.
- Las políticas anteriores quedan en `config/archivo/*.p031-antes-de-p032.json`.
- Los tests de política se actualizaron a este alcance.

**Archivo de congelamiento:** `CONGELAMIENTO_p1-0.3.2.json`, escrito y verificable con `scripts/freeze.py`.
- Contiene el hash de cada archivo de código, prompts y fichas, esquemas, configuración, tests y
  `agent_runtime`, de los 36 `offline_case.json` y de los informes de inspección.
- El hash agregado tiene un método declarado en el propio archivo.
- No incluye los archivos de la campaña (`campaign_*`): entran con su preregistro.
- Suite: 203 pruebas pasan. Verificación de alcance completo (68 casos): 78 pasan.
