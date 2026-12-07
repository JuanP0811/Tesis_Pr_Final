# TAREA herramientas v0 (backend ONLINE de herramientas para B1 y P1)

Trabajo SOLO en la carpeta "agentes". Esta tarea CONTINUA "agentes v0": reutiliza la interfaz
abstracta de herramientas, el LLMClient, el presupuesto agregado y el bucle ya construidos.
No leas carpetas hermanas. No necesitas clave de API, red ni cluster. No modifiques el
exportador. No crees archivos fuera de "agentes".

## Arquitectura obligatoria: fuente de caso + capa de herramientas

Esta tarea implementa SOLO la fuente ONLINE, pero con una separacion que permite anadir despues
una fuente OFFLINE (otro formato de entrada, otra tarea) sin tocar las herramientas:

- `CaseSource` (interfaz): carga y verifica un caso y lo expone ya NORMALIZADO, en memoria:
  (1) metricas como series por (entidad, senal) con tiempo en segundos Unix enteros;
  (2) logs como lineas (entidad, segundo, mensaje) con el campo de severidad solo si la fuente lo
  tiene (opcional: la fuente offline NO lo tiene);
  (3) aristas y agregados de trazas con estado de disponibilidad por entidad;
  (4) estado de Kubernetes y resolucion de IP (opcionales: la fuente offline NO los tiene);
  (5) ventanas reference y analysis como intervalos [inicio, fin) en segundos Unix enteros;
  (6) la lista de entidades de tipo servicio presentes en el caso y la disponibilidad de cada
  fuente por entidad con el vocabulario del esquema (available, partial, unavailable,
  not_collected, unknown) y su motivo.
- La capa de herramientas SOLO usa `CaseSource`. Nunca lee archivos del caso directamente.
- Cada herramienta declara de que capacidades depende. Si la fuente no tiene la capacidad (por
  ejemplo limites de recursos, estado de Kubernetes o resolucion de IP), la herramienta devuelve
  un resultado "not_collected" con motivo; NUNCA un valor inventado ni un cero. Los indicadores
  derivados (cpu_vs_limit, memory_vs_limit) solo existen si la fuente aporta el limite.
- Los nombres de entidad se conservan EXACTAMENTE como aparecen en cada fuente (identidad
  "raw-local"): no los fusiones ni los normalices. Dos fuentes de un mismo caso pueden llamar de
  forma distinta a la misma cosa. Un interruptor de configuracion `alias_hints` (defecto: false)
  permitiria en el futuro declarar equivalencias; mientras este en false, ninguna herramienta
  sugiere equivalencias entre nombres.
- La lista cerrada de servicios que acepta submit_diagnosis la entrega cada fuente a partir de las
  entidades que existen en ESE caso (nunca de la verdad de referencia), y se pasa a la politica de
  diagnostico del runtime por ejecucion.

## Entrada

- Una carpeta de caso `case-XXXX/` generada por el exportador. Ejemplos reales de desarrollo en
  `fixtures_reales/` (copiados por el usuario). Archivos del caso: metrics.json, logs.jsonl,
  traces_agg.json, k8s_state.json, ip_to_service.json, missing_signals.json, manifest.json.
- PRIMERO inspecciona los fixtures para descubrir los campos reales. No inventes nombres de
  campo. Documenta el esquema que encuentres en docs/esquema_caso.md y marca lo que no pudiste
  confirmar. Los casos pueden venir de versiones distintas del exportador (el manifest indica la
  version): soporta las que haya en fixtures_reales y declara las diferencias.

## Integridad y aislamiento

- Al cargar un caso, recalcula el sha256 de cada archivo y compara con manifest.json. Si no
  coincide, error claro y no se sirve ningun dato.
- El caso es de solo lectura: el backend nunca escribe dentro de su carpeta (prueba que lo
  verifica con checksums antes y despues).
- Solo se lee la carpeta del caso indicada. Rechaza rutas con ".." o fuera de ella (prueba incluida).
- Ninguna herramienta lee ni acepta parametros que apunten a verdad de referencia o causa raiz.

## Herramientas (nombres fijos; parametros con listas cerradas)

Servicios validos: los de la lista de candidatos del caso (en la fuente online, los diez
candidatos del exportador: adservice, cartservice, checkoutservice, currencyservice, emailservice,
frontend, paymentservice, productcatalogservice, recommendationservice, shippingservice).
Fases validas: PRE, POST (PRE = ventana reference, POST = ventana analysis). Un valor fuera de
lista se rechaza con un error que enumera los validos.

1. list_services(): servicios candidatos y, para cada uno, disponibilidad por fuente
   (metricas, logs, trazas, kubernetes): available | no_data | unavailable | unknown,
   tomada de manifest/missing_signals/traces_agg.
2. get_topology(): aristas activas y excluidas (con su motivo) que el exportador guardo.
3. query_metrics(service, metric, phase): metric en {cpu_cores, cpu_vs_limit, memory_bytes,
   memory_vs_limit, restarts, last_terminated_reason, last_exit_code, waiting_state}. Devuelve
   resumen por pod y fase (n, min, max, media, ultimo), marca el pod mas reciente y los limites.
   cpu_vs_limit y memory_vs_limit son DERIVADOS (kind="derived", con la formula en el resultado).
4. query_logs(service, phase, text=None, severity=None, max_groups=10): agrupa mensajes
   identicos tras normalizar (numeros, uuid, direcciones de correo y de IP se reemplazan por
   marcadores) y devuelve plantilla, conteo, primera y ultima hora y un ejemplo recortado.
   Incluye siempre el total de lineas medido de ese servicio y fase y el campo "exacto".
5. query_traces(phase, src=None, dst=None): agregados por (origen, destino, operacion): conteo,
   errores, p50 y p90 en ms. Respeta los indicadores partial/reliable del caso y el estado por
   servicio (available | no_data | unavailable).
6. get_k8s_state(service): resumen del snapshot de pods (reinicios, ultimo motivo y codigo de
   salida) y eventos agrupados (conteo, primera y ultima hora, hasta 3 mensajes de muestra).
7. resolve_ip(ip): servicio al que pertenece una IP de cluster, segun ip_to_service.json.

## Reglas de resultado (obligatorias)

- Cada resultado es un JSON compacto con: evidence_id, kind ("direct" | "derived"), source,
  service, phase, window, data, caveats (lista), truncated (bool) y narrow_hint si se trunco.
- evidence_id deterministico: "EV-" + 8 primeros hex de sha256(case_id, herramienta, argumentos
  canonicos, contenido del resultado). La misma consulta produce el mismo id.
- Tope de tamano por resultado: max_result_chars (parametro; defecto 6000). Si se excede, se
  trunca CON truncated=true y una pista para acotar. Nunca se trunca en silencio.
- Ausente NO es normal: una senal no disponible se devuelve como "unavailable", "no_data" o
  "unknown", nunca como valor sano. Las trazas de servicios que no emiten spans son
  "unavailable".
- Un cero medido es evidencia, pero no distingue "no hubo actividad" de "los logs no
  llegaron": incluir esa advertencia en caveats cuando el conteo sea cero.
- Las fases PRE y POST pueden tener distinta duracion: devuelve tambien tasas por segundo
  (lineas por segundo, llamadas por segundo) para que se puedan comparar.
- Si el caso marca las trazas como partial o no confiables, copia esa advertencia a caveats.
- Los eventos y el estado de pods son una fotografia tomada al exportar, no el estado durante
  la ventana: advertirlo siempre. Si el manifest indica eventos posiblemente purgados, tambien.
- Si un error de red menciona una IP de cluster, la herramienta que lo muestre debe poder
  resolverla con resolve_ip.
- Una llamada puede aparecer dos veces en las trazas (como arista cliente y como raiz de un
  servicio que no propaga contexto): no sumarlas, y dejar la nota en caveats.

## Conjuntos de herramientas por rol (configuracion, no codigo)

- b1: todas las herramientas.
- p1_metrics: query_metrics, list_services, get_topology.
- p1_logs: query_logs, resolve_ip, list_services, get_topology.
- p1_traces: query_traces, list_services, get_topology.
- p1_k8s: get_k8s_state, resolve_ip, list_services, get_topology.
- p1_rca: list_services y get_topology (recibe los hallazgos de los especialistas como mensaje;
  el diseno de P1 es otra tarea).

Todos los roles usan las MISMAS funciones y los MISMOS topes: la unica diferencia entre B1 y P1
debe ser que cada especialista ve un subconjunto. get_topology esta disponible por igual para
todos los roles de B1 y de P1. Nota: el metodo basado en reglas v2 NO usa topologia; esa
asimetria entre B0 y los metodos con LLM se declara y se discute en la tesis, no se oculta.

## Compatibilidad con el Evidence Layer (esquema evidence-package.schema.json, 1.0.0-rc.1)

Esta seccion MANDA sobre las anteriores donde haya contradiccion. Hay una copia del esquema en
`schemas/evidence-package.schema.json` (la copia el usuario): leela antes de implementar.

- Cada registro de evidencia que devuelva una herramienta sigue la forma del esquema (nucleo
  observacional): evidence_id; source en {metrics, logs, traces, kubernetes}; entity {type, name};
  signal {name, kind, category} con category en {application, resource, telemetry,
  infrastructure}; observation {summary}, estrictamente observacional y sin atribucion causal;
  comparisons (lista opcional, con al menos un elemento si existe) con scope, statistic,
  reference_value, analysis_value, absolute_change (analysis menos reference), relative_change
  (FRACCION, no porcentaje; omitirlo si la referencia es 0) y unit solo si se conoce; y relation
  {caller, callee, operation, perspective en {client, server, paired}} solo si describe una
  relacion identificable.
- Reference es la fase PRE y analysis la fase POST. Las ventanas van en segundos Unix UTC enteros.
- Consecuencia de las comparaciones: query_metrics y query_traces devuelven en UN solo registro
  la comparacion reference frente a analysis (el parametro `phase` deja de ser necesario en ellas;
  query_metrics acepta un servicio y una lista opcional de metricas y devuelve un registro por
  metrica). query_logs mantiene `phase` para elegir las lineas de ejemplo, y su conteo y tasa se
  devuelven siempre como comparacion entre ambas ventanas.
- La procedencia (dataset, case_id, source_file, time_window con reference y analysis) la
  completa el BACKEND, nunca el agente. case_id debe cumplir ^case-[0-9]{4,8}$; source_file es
  un alias neutral (por ejemplo "metrics" o "traces_agg"), nunca un nombre que revele algo.
- Las herramientas NO devuelven "interpretation" ni "anomaly": son del metodo que diagnostica. Un
  registro de herramienta lleva ademas campos propios (kind "direct" o "derived", caveats,
  truncated, narrow_hint) que no forman parte del esquema y se descartan al empaquetar.
- La disponibilidad por fuente y entidad usa el vocabulario del esquema: available, partial,
  unavailable, not_collected, unknown, siempre con un "reason". En los casos sin Kubernetes (por
  ejemplo los de un benchmark externo) esa fuente es not_collected y NUNCA se inventa.
- Los nombres de entidad y de senal salen tal cual de la fuente del caso. No los renombres ni los
  fusiones por similitud: la evaluacion de evidencia compara contra esos nombres.
- El nombre de una entidad de tipo servicio se escribe igual que en la lista cerrada de servicios.

## Anonimato

- Ningun resultado contiene rutas absolutas del usuario ni nombres de carpetas hermanas. El caso
  se identifica solo por case-XXXX.
- El codigo, las pruebas, el README y la documentacion NO asocian ningun servicio con un tipo de
  fallo ni con un escenario. Los fixtures reales contienen datos reales y se excluyen de ese
  control. Escribe una prueba lexica propia (terminos de fallo construidos por partes, sin
  literales completos) y comprueba que falla si introduces uno a proposito.

## Pruebas

- Unitarias con fixtures sinteticos pequenos: validacion de listas cerradas, determinismo de
  evidence_id, truncado con aviso, normalizacion de logs, tasas por segundo, semantica de
  ausentes, rechazo de rutas fuera del caso, hashes erroneos, caso inmutable.
- Prueba de humo sobre cada carpeta de fixtures_reales: carga y verificacion de hashes, cada
  herramienta responde dentro del tope y sin error para todos los servicios, y el caso sin
  trazas se refleja como "no_data"/"unavailable" y no como actividad normal.
- Ejecuta todas las pruebas y muestra el recuento real.

## Cierre

Informe final: archivos creados o cambiados (rutas exactas), pruebas nuevas, esquema del caso
que descubriste con los campos NO confirmados, tamano tipico de respuesta de cada herramienta
(caracteres y tokens estimados como caracteres/4) sobre los fixtures, y todo lo que NO hiciste
o dejaste dudoso. No marques como hecho nada que no hayas ejecutado.
