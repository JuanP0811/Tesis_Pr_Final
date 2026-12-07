# Decisiones ante ambigüedades

No había nadie a quien consultar durante esta ejecución, así que cada punto ambiguo se
decidió y se documenta aquí con su motivo.

## Entrada y ventana

1. **Convención de fases.** PRE = `[t_inject - PRE, t_inject)` y POST =
   `[t_inject, t_inject + POST]`. El instante de inyección pertenece a POST. Cada línea
   de log, cada punto de métrica y cada llamada de traza lleva su fase.
2. **`case_id`.** Se exige `case-[a-z0-9]{4,32}`. Así se impide colar texto libre (por
   ejemplo, un nombre de servicio con guion o mayúsculas) en el nombre de la carpeta.
   Lo único que se valida es la forma; que el identificador sea anónimo depende de quien
   lo asigna.
3. **Candidatos.** Si `--candidates` incluye `loadgenerator`, `redis-cart` o `jaeger`,
   se descartan con un aviso en lugar de fallar. Los nombres deben ser etiquetas
   DNS-1123: así se pueden insertar en PromQL o LogQL sin escapes, y no es posible una
   inyección de consulta.
4. **Ventana que aún no termina.** Si `t_inject + POST` es posterior al momento de
   exportar, no se falla: se registra `window_not_finished` en `missing_signals.json`.
   La consigna pide reflejar la ausencia de datos, no inventarlos.

## `ventana_limpia`

5. **Regla v1 (compatibilidad sin `--other-intervals`).** Es limpia si `|t_inject - t_otro| > PRE + POST` del caso evaluado, para
   toda otra inyección. Como el exportador solo recibe horas, no conoce el PRE/POST de
   las otras inyecciones y asume los mismos (en una campaña son uniformes). Con PRE/POST
   iguales, la regla equivale a que las ventanas no se solapen. La igualdad exacta
   **no** cuenta como limpia, porque la consigna dice "superar".
6. **Sin información.** Sin `--other-injections` ni `--other-intervals`, se falla (código 3). Con
   `--allow-unknown-window-cleanliness`, el campo queda en `false` (el campo es booleano
   y `true` exige una comprobación positiva) y el detalle indica
   `estado: "no_comprobada"`, para no confundirlo con "solapada".
7. Una hora en `--other-injections` idéntica al propio `t_inject` se ignora y queda
   anotada en el detalle, por si se pasa la lista completa de la campaña.

## Prometheus

8. **CPU.** `sum by (pod)(rate(container_cpu_usage_seconds_total[1m]))`.
   **Memoria.** `max by (pod)(container_memory_working_set_bytes)`. Se agrupa por `pod`
   para no depender de la etiqueta `container`, siguiendo la regla de la especificación.
9. **"Espera" y estados breves.** Se usa `max_over_time` sobre PRE, sobre POST y sobre la
   ventana completa, con estas métricas:
   * `kube_pod_container_status_waiting` y `..._waiting_reason`;
   * `..._terminated_reason`;
   * `..._restarts_total`, incluido el incremento dentro de cada fase.

   Para el **último** motivo y código de salida se usa `last_over_time` sobre
   `kube_pod_container_status_last_terminated_reason` y `..._exitcode`, porque
   `max_over_time` daría el máximo y no el último.
10. **Pod más reciente.** Es el de mayor `kube_pod_created` dentro de la ventana; si
    falta ese dato, el último visto. Los pods se descubren con
    `group by (pod)({__name__=~"<cAdvisor|kube-state>", pod=~regex})` sobre la ventana,
    y luego se revisa la regex otra vez del lado de Python.
11. Además de las series de rango, el resultado incluye un resumen por fase (n, min, max,
    mean, last). La salida es "cruda" (puntos completos), con agregados para leerla más
    cómodamente.

## Loki

12. **Selector.** `{namespace="<ns>", service="<svc>"}`. La especificación prohíbe
    `service_name`, `pod` y `container` como filtro; `namespace` no está prohibido y
    evita mezclar servicios homónimos de otros namespaces. `pod` y `container` sí se
    copian a cada línea de salida como datos, nunca como filtro.
13. **Paginación.** Se pagina hacia adelante: la página siguiente empieza en el último
    timestamp recibido (inclusive), y se descartan los duplicados de esa frontera por
    `(ts, pod, container, línea)`.
    * **Truncamiento.** Solo se marca si de verdad quedaban líneas: se pide una línea
      extra o se hace una consulta de sondeo.
    * **Líneas largas.** Se recortan a 8192 bytes y se marcan con `line_truncated`.
14. **Orden.** `logs.jsonl` va en orden global por timestamp y no por servicio. Así se
    reconstruye la línea temporal sin volver a ordenar.

## Jaeger

15. **API usada.** El API HTTP JSON de la UI (`/api/services` y `/api/traces` con
    `start`/`end` en microsegundos). La llamada de prueba previa comprueba tres cosas, y
    si cualquiera falla aborta con el código 5:
    1. que `/api/services` devuelve `{"data": [...]}`;
    2. que un `start` no numérico se rechaza con HTTP 400, lo que prueba que los
       parámetros se interpretan y no se ignoran;
    3. que las trazas devueltas tienen spans del servicio dentro de `[start, end]`.

    También existe `/api/v3`, pero no se usa.
16. **Aristas.** Se derivan de spans **cliente**. El origen es el servicio del span; el
    destino se busca en este orden:
    1. el servicio del span hijo, si pertenece a otro proceso;
    2. `peer.service`, `net.peer.name` o `server.address` (si no es una IP);
    3. `rpc.service` (`hipstershop.CartService` → `cartservice`);
    4. la IP, buscada en la tabla IP→servicio.

    Esto permite ver aristas **hacia** servicios no instrumentados. Por ejemplo,
    `frontend -> cartservice` sale del span cliente de frontend.
17. **`__root__`.** Agrupa los spans servidor sin padre en la traza. Algunos servicios no
    propagan el contexto, así que sus spans servidor llegan como raíces de trazas
    propias. En ese caso la misma llamada aparece dos veces: como arista cliente desde el
    llamador y como `__root__ -> servicio`. No hay que sumarlas; queda anotado en
    `traces_agg.json.notes`.
18. **Exclusiones.** Se descartan, y se cuentan en `excluded_non_candidate_calls`, las
    llamadas con un extremo en un servicio siempre excluido (la exportación de telemetría
    hacia `jaeger`) o sin ningún extremo candidato.
19. **Estados por servicio.**
    * `unavailable`: servicio no instrumentado (shippingservice, cartservice, adservice,
      o cualquier candidato fuera de la lista de emisores).
    * `no_data`: es emisor pero Jaeger no lo lista o no devolvió trazas en la ventana.
    * `available`: el resto.

    Si **ningún** emisor tiene trazas, se añade además `no_traces_any_service`: la causa
    probable es la retención o un reinicio del backend, no la falta de tráfico.
20. **Recolección.** Se recorre la ventana en tramos (30 s, hasta 300 trazas por tramo)
    para cada emisor. Las trazas se deduplican por `traceID` y se agregan al vuelo, sin
    guardar spans en memoria ni en disco. Un tramo que llega al límite se marca como
    truncado. Si una consulta falla a mitad de la recolección, no se aborta: se registra
    `query_error` y los agregados quedan marcados como parciales.
21. **Por qué esos límites.** El valor inicial era 60 s / 1000 trazas por tramo, y lo
    cambié tras un incidente real durante el desarrollo, descrito en
    `REPORTE_PRUEBAS.md`: el pod de Jaeger, que guarda las trazas en memoria y tiene un
    límite de 768Mi, se reinició por presión de memoria mientras atendía estas consultas,
    y perdió todas las trazas almacenadas. Con los límites nuevos cada respuesta es
    varias veces menor. Sigue siendo un riesgo si Jaeger opera al borde de su límite.
    Recomendación para la campaña: exportar cada caso poco después de que cierre su
    ventana, o dar a Jaeger almacenamiento persistente o más memoria. Esto último es una
    decisión de infraestructura que no tomé.
22. Percentiles con interpolación lineal (como `numpy.percentile` por defecto), en ms y
    con 3 decimales.

## Kubernetes

23. **El estado de pods es un snapshot.** kubectl no guarda historia, así que
    `k8s_state.pods` refleja el momento de exportar. Cada pod lleva
    `created_after_window_end`, y en `missing_signals.caveats` se avisa que el estado
    *dentro* de la ventana debe leerse de `metrics.json` (kube-state-metrics con
    `*_over_time`).
24. **Eventos.** Se conservan los eventos cuyo intervalo `[first, last]` se solapa con la
    ventana. Se agrupan por `(kind, nombre del objeto, motivo)` y cada grupo lleva:
    * la suma de `count` (o `series.count`);
    * la primera y la última hora, y la fase de cada una;
    * los tipos;
    * hasta 3 mensajes distintos, recortados a 500 caracteres.

    Interpreté "nunca crudos" como "nunca el objeto Event ni un evento por fila". Los
    mensajes de muestra se mantienen porque explican el motivo; quitarlos haría inútil
    el grupo.
25. **Objetos y servicios.** Un objeto se asigna a un servicio según su tipo:

    | Tipo | Patrón del nombre |
    |---|---|
    | Pod | `svc-x-y` |
    | ReplicaSet | `svc-x` |
    | Deployment / Service | `svc` |

    Los eventos de objetos no candidatos se cuentan en `events_non_candidate` y no se
    incluyen.
26. **TTL de eventos.** El API server purga los eventos (1 h por defecto). Si el inicio de
    la ventana es más antiguo que `--events-ttl-seconds`, se registra
    `events_possibly_expired`.
27. **Versiones.** La del servidor se toma con `kubectl get --raw /version`, que pasa por
    el wrapper. La del **cliente** no se recolecta: `kubectl version` es un verbo fuera
    de get/describe/logs, y abrir una excepción en el wrapper contradiría la regla de
    verbos exclusivos. El manifiesto lo deja explícito.

## IP → servicio y topología

28. `ip_to_service.json` incluye **todos** los Services del namespace (también
    `redis-cart` y `frontend-external`), marcados con `candidate: true/false`, y los IPs
    de pods del snapshot. Un IP que aparece en un error tiene que poder resolverse aunque
    pertenezca a un servicio no candidato.
29. **Dónde va la topología.** La especificación fija los 7 archivos de salida, y añadir
    un octavo podría romper el esquema del Evidence Layer. Por eso la topología va dentro
    de `traces_agg.json.topology`, con sus aristas activas y excluidas, y el sha256 del
    archivo queda en el manifiesto. De la ruta solo se guarda el nombre base.
30. Las aristas con servicios no candidatos (`loadgenerator -> frontend`,
    `cartservice -> redis-cart`) siguen en el grafo activo, porque existen de verdad, y
    llevan `involves_non_candidate` o `involves_excluded_service`. Solo
    `frontend -> shoppingassistantservice` se excluye. La regla es fija: si la arista no
    está en el archivo, igualmente se lista con `present_in_file: false`.

## Escritura y manifiesto

31. **Atomicidad.** Se escribe en `<output-dir>/.tmp-*` (mismo volumen) con `fsync`, y al
    final un `os.replace` lo mueve a `case-XXXX/`.
    * Con `--overwrite`, el caso anterior se mueve a un respaldo que se borra solo si el
      reemplazo funcionó.
    * En Windows, OneDrive o el antivirus bloquean carpetas brevemente, así que hay
      reintentos con espera creciente. Si aun así falla, se borra la carpeta temporal y
      se informa el error.
32. El manifiesto no se incluye a sí mismo en `files`; los hashes son de los otros 6
    archivos. Las versiones de Prometheus y Loki salen de sus endpoints `buildinfo`.
    Jaeger no expone su versión en el API de consulta, y así se anota.
33. Solo biblioteca estándar. `requests` y `pytest` no están garantizados en el entorno,
    y las pruebas usan `unittest`.

## Datos de desarrollo

34. **`case-dev0001` no se regeneró con la versión final del código.** Se generó con la
    0.1.0. Después del reinicio de Jaeger, las trazas de su ventana ya no existían, y sus
    eventos estaban cerca de expirar. Regenerarlo habría reemplazado datos reales por
    vacíos. Hay dos diferencias visibles respecto de la 0.1.1:
    * usa la etiqueta `__entry__` en lugar de `__root__`;
    * la exportación de telemetría figura con destino `traceservice`, inferido de
      `rpc.service`. En la 0.1.1 se identifica como `jaeger` y se excluye.

    Al leer ese caso, ignore las aristas con destino `traceservice`.
35. **Port-forward de Jaeger.** Durante el desarrollo murió por el reinicio del pod. Lo
    volví a levantar con `kubectl port-forward` sobre el Service de Jaeger, que es el
    mismo comando no mutante documentado en el README, para poder completar la segunda
    corrida. No se modificó ningún recurso del clúster.

## Versión 0.2.0

36. **Protección a priori.** `--jaeger-memory-guard=0.7`, sin calibración. Se evalúa
    justo antes de las consultas, incluido el sondeo. Prometheus consulta el máximo de
    working set por pod en los últimos 5 minutos y la suma de límites actuales de memoria
    por pod en `monitoring`, con nombre `jaeger` o prefijo `jaeger-`. Se compara cada par
    del mismo pod, nunca máximos de pods distintos. La igualdad permite consultar;
    superar el umbral bloquea toda llamada HTTP a Jaeger. Medidas y consultas quedan en
    `manifest.jaeger_memory` y en el detalle de `jaeger_memory_guard`.
37. **Medida desconocida.** Un error o dato inválido/ausente produce
    `jaeger_memory_unknown`; se continúa con 30 s / 300 trazas efectivos aunque los
    parámetros solicitados fueran otros. Los parámetros originales se conservan y
    `manifest.limits` declara los efectivos. Un pod con proporción conocida excesiva
    basta para bloquear aunque haya otra medida desconocida. La protección es una
    observación previa: no garantiza que la memoria no aumente durante las consultas.
38. **Reinicios durante la lectura.** Se guardan dos snapshots con hora en
    `manifest.jaeger_state`, obtenidos solo con `get pods --namespace monitoring` por
    el wrapper existente. Se comparan nombre/UID y, por contenedor, contador y último
    estado completo de terminación; se excluye la hora del snapshot de la comparación.
    Un cambio produce `jaeger_restarted_during_export`, `partial: true` y
    `reliable: false`. También se detecta reemplazo de pods. Si falla un snapshot, no se
    presume estabilidad: el resultado de comparación es `null` y no se declara
    confiabilidad. Se toman ambos snapshots también si la protección omite la consulta,
    dejando `collection_attempted: false`.
39. **Sondeo protegido.** La verificación previa general consulta solo Prometheus y
    Loki. El sondeo Jaeger se mueve entre los snapshots y detrás de la protección.
    Sigue abortando ante un API inválido si no se observó reinicio; si hubo cambio se
    conserva un manifiesto con señales ausentes y agregados parciales. Truncamientos y
    errores de recolección también hacen explícitos `partial` y `reliable`. Ausencia de
    trazas nunca demuestra ausencia de actividad.
40. **Cero medido frente a señal ausente.** Los conteos Loki van a
    `metrics.log_volume[servicio][fase] = {lines, exacto}`, incluidos los ceros. Se cuentan
    las entradas recuperadas y deduplicadas de `logs.jsonl` según la convención PRE/POST
    de la decisión 1. Si hay truncamiento de líneas, los conteos son límites inferiores
    y ambas fases llevan `exacto: false`; por criterio conservador se usa también false
    si se recortó contenido por bytes. Un servicio cuya consulta falló no tiene conteo.
    Se retira `no_lines_in_phase` de las nuevas salidas de señales ausentes. Un cero
    medido es evidencia, pero no distingue entre «no hubo actividad» y «Loki no recibió
    los logs». Los casos históricos conservan su esquema original.
41. **Anonimato verificable.** Una prueba recorre los archivos Python de código y tests,
    README, DECISIONES y REPORTE_PRUEBAS; excluye datos, fixtures y `runs_dev/`. La lista
    restringida se construye por fragmentos, sin etiquetas completas literales. También
    se buscan asociaciones explícitas entre candidatos y escenarios. Es un control
    léxico de patrones definidos, no una garantía semántica de anonimato frente a toda
    paráfrasis posible. Se verificó su sensibilidad añadiendo temporalmente una etiqueta
    restringida al README: la prueba falló y después se retiró la modificación.
42. **Validación aislada.** Se usan únicamente backends sintéticos. Incluso el test de
    endpoints no disponibles inyecta errores sin abrir sockets. Todos los temporales de
    pruebas se crean dentro de `exportador` y se limpian. No se regeneran las corridas de
    desarrollo ni se ajusta el umbral con ellas; sus versiones históricas se mantienen
    en este documento y en el reporte.

## Versión 0.3.0: intervalos y exigencia de limpieza

43. **Prioridad explícita.** `--other-intervals T1/R1,T2/` (repetible) activa
    `v2-intervalos`, incluso vacío; tiene prioridad sobre `--other-injections`.
    La entrada programática es una lista de pares `(datetime, datetime | None)`.
    Sin intervalos se conserva v1, incluida su igualdad sucia y omisión de la hora
    propia. `criterio_version` queda en el manifiesto y dentro del detalle.
44. **Intersección.** PRE y POST se comparan con cada intervalo ajeno
    `[inyección, restauración + COLA]`. COLA es `--window-margin-seconds`, default
    120. Solo cuenta solape de duración positiva; tocar un borde es limpio.
    Se registran segundos PRE/POST y total, sin doble conteo. Una inyección ajena
    simultánea cuenta en v2, pues solo los timestamps no identifican un caso.
45. **Restauración desconocida.** `T/` conserva `t_restaurado: null` y usa como
    restauración efectiva `T + --assumed-fault-duration-seconds` (default 360).
    Asumir seis minutos evita convertir una falla desconocida en un instante;
    es una cota configurable y no calibrada. A continuación se añaden la COLA normal
    y otra COLA de seguridad: defaults = `T + 360 + 120 + 120 = T + 600 s`.
    Se conserva el supuesto y el fin efectivo, sin presentarlos como observación.
    No cubre fallas más largas que el supuesto. Duración y margen no pueden ser
    negativos; una restauración anterior a la inyección es entrada inválida.
46. **Bloqueo y códigos.** `--require-clean-window` exige true tanto en v1 como
    en v2. El caso completo se escribe atómicamente, incluido el manifiesto false,
    antes de devolver 4 y explicar el estado por stderr. También bloquea
    `no_comprobada` si se permitió exportar sin información. Sin exigencia se
    conserva 0 tras exportar, aun con false. Los códigos son: 0 exportado,
    2 parámetros/topología/E/S, 3 limpieza desconocida sin permiso, 4 ventana
    no limpia exigida, 5 API Jaeger, 6 preflight. El código 4 ya estaba ocupado
    por preflight en 0.2.0; se traslada a 6 para cumplir el contrato nuevo sin
    confundir errores. Se documenta la migración en help y README.
47. **Regresión y evidencia relativa.** Una separación de 369 s no supera 600 s:
    v1 ya la marca sucia. Se prueba ese dato relativo y, por separado, una
    separación de 738 s (= 2 × 369) con restauración dentro de PRE, que v1 da
    limpia y v2 da solapada. Las horas son sintéticas; no se lee ningún paquete
    hermano para construir el test.
