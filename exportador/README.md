# Exportador RCA (`rca_exporter`)

Versión actual: **0.3.1**. Cambios en `CHANGELOG.md`.

Dada una ventana de incidente (`t_inject`, duración PRE y POST), el exportador genera
una carpeta anónima `case-XXXX/` con la evidencia del clúster. Solo lee: consultas
HTTP GET a Prometheus, Loki y Jaeger, y `kubectl` limitado a `get`, `describe` y `logs`.

```
case-XXXX/
  metrics.json         Prometheus + log_volume de Loki por servicio y fase (incluidos ceros)
  logs.jsonl           Loki: una línea JSON por entrada de log (filtrado por la etiqueta `service`)
  traces_agg.json      Jaeger: agregados por (origen, destino, operación) y fase. Sin spans crudos.
                       Incluye la topología declarada (aristas activas y excluidas)
  k8s_state.json       kubectl: snapshot de pods + eventos agrupados por (objeto, motivo)
  ip_to_service.json   kubectl get svc: IP de clúster -> servicio (+ IPs de pods del snapshot)
  missing_signals.json Qué fuentes o señales faltan y por qué
  manifest.json        sha256 y tamaño de cada archivo, versiones, horas, parámetros,
                       truncamientos y `ventana_limpia`
```

Requisitos: Python ≥ 3.9 (solo usa la biblioteca estándar) y `kubectl` en el PATH
(no hace falta en `--dry-run`).

## Uso rápido

Desde esta carpeta:

```bash
python -m rca_exporter \
  --case-id case-0001 \
  --t-inject 2026-01-01T00:00:00Z \
  --topology-file /ruta/a/topologia.txt \
  --other-injections 2026-01-01T00:30:00Z,2026-01-01T01:00:00Z \
  --output-dir runs
```

El comando termina con un resumen JSON en stdout (ruta del caso, `ventana_limpia`,
truncamientos, tiempos y tamaños). Los logs de progreso van a stderr.

Si se prefiere instalarlo: `pip install -e .` y luego usar el comando `rca-exporter ...`.

### Modo `--dry-run`

`--dry-run` usa backends sintéticos con la misma forma que las respuestas reales de
Prometheus, Loki, Jaeger y kubectl. No abre conexiones de red ni ejecuta kubectl.
Sirve para probar la cadena completa:

```bash
python -m rca_exporter --dry-run --case-id case-0000 --t-inject 2030-01-01T00:10:00Z \
  --pre-seconds 120 --post-seconds 120 --topology-file fixtures/topologia-ejemplo.txt \
  --allow-unknown-window-cleanliness --output-dir runs_synthetic
```

## Parámetros

### Caso

| Parámetro | Default | Descripción |
|---|---|---|
| `--case-id` | (obligatorio) | Identificador anónimo `case-` + 4..32 caracteres `[a-z0-9]`. Es el único identificador de la carpeta. |
| `--t-inject` | (obligatorio) | Hora de inyección, ISO-8601 con zona horaria (`...Z`). |
| `--pre-seconds` | 720 | Duración de la ventana PRE: `[t_inject - PRE, t_inject)`. |
| `--post-seconds` | 720 | Duración de la ventana POST: `[t_inject, t_inject + POST]`. |
| `--candidates` | los 10 de la especificación | Lista separada por comas (se puede repetir). `loadgenerator`, `redis-cart` y `jaeger` se descartan siempre. |
| `--topology-file` | (obligatorio) | Archivo de topología, una arista por línea: `origen -> destino:puerto`. |
| `--other-injections` | — | Horas UTC de **otras** inyecciones de la misma campaña, separadas por comas o repitiendo el parámetro. Solo timestamps: ni servicio ni tipo de fallo. |
| `--other-intervals` | — | Pares UTC `Tinject/Trestaurado`, separados por comas o repitiendo el flag. Restauración desconocida: `Tinject/`. Prioridad sobre `--other-injections`, incluso con lista vacía. |
| `--window-margin-seconds` | 120 | COLA tras restauración en v2; debe ser >= 0. |
| `--assumed-fault-duration-seconds` | 360 | Duración asumida sin restauración; debe ser >= 0. Se añaden dos COLAS en ese caso. |
| `--require-clean-window` | off | Si `ventana_limpia` es false, guarda el manifiesto, explica el motivo en stderr y termina con código 4. |
| `--allow-unknown-window-cleanliness` | off | Permite exportar un caso aislado sin otras horas ni intervalos (ver más abajo). |

### Salida

| Parámetro | Default | Descripción |
|---|---|---|
| `--output-dir` | `runs` | Carpeta donde se crea `case-XXXX/`. |
| `--overwrite` | off | Reemplaza `case-XXXX/` si ya existe. Sin este parámetro, el exportador se niega a sobrescribir. |
| `--dry-run` | off | Usa backends sintéticos, sin red ni clúster. |
| `-v/--verbose` | off | Logs de depuración. |

### Endpoints

| Parámetro | Default |
|---|---|
| `--prometheus-url` | `http://localhost:9090` |
| `--loki-url` | `http://localhost:3100` |
| `--jaeger-url` | `http://localhost:16686` (API de consulta/UI) |
| `--namespace` | `online-boutique` |
| `--kube-context` | `docker-desktop` (`""` = contexto actual) |
| `--kubectl` | `kubectl` |
| `--http-timeout` | 60 s |

### Límites

| Parámetro | Default | Efecto |
|---|---|---|
| `--loki-page-size` | 1000 | Líneas por página (`direction=forward`). |
| `--loki-max-lines-per-service` | 20000 | Tope por servicio. Si se alcanza, se marca `truncated`. |
| `--loki-max-line-bytes` | 8192 | Las líneas más largas se recortan y se marcan con `line_truncated`. |
| `--jaeger-chunk-seconds` | 30 | La ventana se recorre en tramos de esta duración. |
| `--jaeger-limit-per-chunk` | 300 | Máximo de trazas por tramo. Un tramo que llega al límite se marca como truncado. |
| `--jaeger-memory-guard` | 0.7 | Umbral a priori, sin calibrar, en `(0, 1]`. Omite toda consulta HTTP a Jaeger si algún pod supera la proporción. |
| `--prom-step-seconds` | 15 | Resolución de las series de rango. |
| `--prom-rate-window` | `1m` | Ventana de `rate()` para la CPU. |
| `--events-ttl-seconds` | 3600 | TTL asumido de los eventos de Kubernetes. Se usa para avisar si pueden haberse purgado. |

**Cuidado con Jaeger:** si Jaeger usa almacenamiento en memoria con un límite de memoria
bajo, las consultas grandes pueden reiniciarlo y entonces **se pierden todas las trazas
almacenadas**. No suba `--jaeger-limit-per-chunk` sin comprobar antes la memoria
disponible del pod de Jaeger (ver `DECISIONES.md`).

### Protección automática de Jaeger

Justo antes de consultar Jaeger, Prometheus mide por pod de `monitoring` cuyo nombre
sea `jaeger` o empiece por `jaeger-`: el máximo de working set de los últimos **5 minutos**
y la suma de los límites actuales de memoria de sus contenedores. La consulta usa la hora
de exportación, no la ventana histórica del caso. Si `memoria/límite > 0.7` (o el umbral
solicitado), no se llama a Jaeger, incluido el sondeo del API: se registra
`jaeger_memory_guard` con consultas, bytes, proporciones y hora de medida, y las trazas
quedan `available: false` y los servicios `unavailable`.

Si falta una medida válida (series vacías, error, valor no finito o límite no positivo),
se registra `jaeger_memory_unknown` con los datos disponibles y se continúa usando
**30 s / 300 trazas** como límites efectivos. Una proporción conocida que supere el
umbral bloquea igualmente aunque falten otras medidas. `manifest.json.parameters`
conserva lo solicitado; `manifest.json.limits` muestra lo efectivo.

Dos `get pods` en `monitoring`, por el wrapper único, rodean el sondeo y la recolección.
`manifest.json.jaeger_state.before/after` guarda identidad del pod, contadores de
reinicios y último estado de terminación por contenedor. Si cambia alguno, se registra
`jaeger_restarted_during_export` y `traces_agg.json` queda `partial: true`, `reliable: false`.
Si un snapshot no se puede leer, el cambio queda desconocido (`null`) y tampoco se
declara confiabilidad. Los errores de consulta y los tramos truncados también marcan
los agregados como parciales y no confiables. **Ausencia de trazas nunca demuestra
ausencia de actividad.**

### Volumen de logs y señales ausentes

`metrics.json.log_volume[servicio][PRE|POST]` contiene `lines` y `exacto` para cada
consulta Loki completada, incluso cuando `lines` es cero. Se cuentan las entradas
recuperadas tras deduplicar la frontera de paginación, con PRE = `[inicio, t_inject)` y
POST = `[t_inject, fin]`; son las mismas entradas de `logs.jsonl`. Si se omitieron
líneas por el tope, ambas fases llevan `exacto: false` y el conteo es un límite inferior.
Conservadoramente, el recorte de contenido por bytes también pone `exacto: false`, aunque
no reduce el número de entradas. Una consulta fallida no genera un cero inventado:
su servicio se omite de `log_volume` y se registra el error en `missing_signals.json`.

Desde 0.3.1, **cero streams en el rango total** registra
`{source: "loki", signal: "logs", reason: "missing", service: ...}` en
`missing_signals.json` y ambas fases llevan `exacto: false`. Con al menos un
stream en el rango total, una fase sin líneas conserva `lines: 0, exacto: true`
si no hubo truncamiento. Esto no demuestra ausencia de actividad del servicio.
El motivo `no_lines_in_phase` no se genera.

Para recuperar solo logs con etiquetas históricas, use
`LokiCollector.collect_selector(selector, window, service="...")`. Acepta un
selector LogQL arbitrario; `service` solo identifica las filas de salida.
Devuelve `(filas, estadísticas)` con `streams`, `missing`, conteos PRE/POST y
truncamiento. Usa el mismo pipeline que la exportación normal: paginación,
deduplicación, whitelist de campos (sin copiar labels adicionales), saneamiento
de metadatos experimentales explícitos en líneas y recorte UTF-8 por bytes.
El saneamiento no infiere causas ni garantiza anonimato semántico del texto libre.
`log_volume` y `log_missing_signals` convierten esas estadísticas al esquema del export.

## `ventana_limpia`

`manifest.json` incluye `ventana_limpia`, `criterio_version` y
`ventana_limpia_detalle` (también con versión del criterio).

Con `--other-intervals`, se usa **v2-intervalos**: PRE y POST del caso se comparan
con cada falla ajena `[Tinject, Trestaurado + COLA]`. Solo una intersección de
duración positiva es solape: **dos intervalos que se tocan sin cruzarse son limpios**.
Por cada par se guardan `t_inject`, `t_restaurado` (null si desconocido),
restauración efectiva, fin con cola, segundos de solape total y por fase, y `solapa`.
Los pares son de OTROS casos: v2 no descarta un caso ajeno con inyección simultánea.

Si falta la restauración, se asume `Trestaurado_efectivo = Tinject + 360 s`
(configurable), más COLA normal y otra COLA de seguridad: con defaults el fin
efectivo es **Tinject + 600 s = 360 + 120 + 120**. Es una cota conservadora asumida,
no una medición ni garantía frente a fallas más largas. Parámetros y suposición
quedan registrados. Con restauración conocida solo se suma una COLA.

Sin `--other-intervals`, `--other-injections` conserva **v1-instantes**:
`|t_inject - t_o| > PRE + POST`; la igualdad sigue siendo sucia en v1.
Una hora idéntica a la propia se ignora solo en v1. La prioridad de intervalos
es explícita, no se mezclan ambas reglas.

Ejemplo v2 (la segunda restauración es desconocida):

```bash
python -m rca_exporter --dry-run --case-id case-0002 --t-inject 2030-01-01T01:00:00Z \
  --pre-seconds 300 --post-seconds 300 --topology-file fixtures/topologia-ejemplo.txt \
  --other-intervals '2030-01-01T00:00:00Z/2030-01-01T00:06:00Z,2030-01-01T02:00:00Z/' \
  --window-margin-seconds 120 --assumed-fault-duration-seconds 360 --require-clean-window
```

* Sin ambos flags de otras horas/intervalos, la ejecución **falla** (código 3) antes de consultar nada.
* Con `--allow-unknown-window-cleanliness`, que es para un caso aislado y no para una
  campaña, la exportación sigue, pero `ventana_limpia` queda en `false` y
  `ventana_limpia_detalle.estado` en `"no_comprobada"`. Nunca se asume `true`.
* `--other-injections ""` (lista vacía explícita) equivale a decir "no hubo otras
  inyecciones" y da `true`. `--other-intervals ""` hace lo mismo en v2.
* Sin `--require-clean-window`, una ventana solapada o no comprobada se marca false
  y la exportación completada termina con 0. Con ese flag, termina con 4 después de
  escribir atómicamente el caso completo y el manifiesto, también si el estado es
  `no_comprobada` por el permiso de limpieza desconocida.

## Port-forwards

Antes de exportar, el programa comprueba que responden Prometheus (`/-/ready`) y Loki
(`/ready`). Si alguno falla, termina con código 6 y dice cuál falló. Jaeger se comprueba
después de la protección de memoria; si esta bloquea, no se contacta con su API.
Para levantar los port-forwards, primero localice los servicios:

```bash
kubectl --context docker-desktop get svc -A | grep -Ei "prometheus|loki|jaeger"
```

Después, cada uno en su propia terminal (cambie `<ns>` y `<svc>` por lo que muestre el
comando anterior):

```bash
kubectl --context docker-desktop -n <ns> port-forward svc/<svc-prometheus> 9090:9090
kubectl --context docker-desktop -n <ns> port-forward svc/<svc-loki>       3100:3100
kubectl --context docker-desktop -n <ns> port-forward svc/<svc-jaeger>     16686:16686
```

Para comprobar que responden:

```bash
curl -s localhost:9090/-/ready; curl -s localhost:3100/ready; curl -s localhost:16686/api/services
```

Si el pod de destino se reinicia, el port-forward muere y hay que volver a lanzarlo.

## Códigos de salida

| Código | Significado |
|---|---|
| 0 | Caso exportado; sin el flag de exigencia puede estar marcado como sucio. |
| 2 | Parámetros inválidos, topología ilegible, el caso ya existe sin `--overwrite` o error de E/S. |
| 3 | No se puede comprobar `ventana_limpia` (faltan ambas entradas y no hay permiso para desconocida). |
| 4 | `--require-clean-window` y `ventana_limpia: false`; manifiesto escrito. |
| 5 | El API de Jaeger no se comporta como se espera; la llamada de prueba falló. |
| 6 | La verificación previa falló: algún endpoint no responde (antes de 0.3.0 usaba 4). |

Cambio de contrato 0.3.0: el código 4 ya estaba ocupado por preflight; se reserva
ahora para ventana no limpia, y preflight pasa a 6 para distinguir ambos motivos.

## Garantías de diseño

* **Solo lectura.** `rca_exporter/kube.py` es el único envoltorio de kubectl y el único
  módulo que importa `subprocess`. Acepta exclusivamente `get`, `describe` y `logs`, y
  rechaza cualquier otro verbo con `ForbiddenKubectlVerb` antes de lanzar el proceso.
  El cliente HTTP (`http.py`) solo implementa GET.
* **Identidad.**
  * Loki se filtra por la etiqueta `service`.
  * En Prometheus, los pods se identifican con `^<servicio>-[a-z0-9]+-[a-z0-9]+$` sobre
    la etiqueta `pod`.
  * Si un servicio tuvo varios pods en la ventana, se incluyen todos y se marca
    `most_recent`.
* **Trazas.** Solo se guardan agregados (conteo, errores, p50, p90, por fase). Los
  servicios sin instrumentar quedan como `"unavailable"`, nunca como normales.
* **Topología.** La arista `frontend -> shoppingassistantservice` se marca siempre como
  "declarada, no desplegada" y queda fuera del grafo activo.
* **Atomicidad.** Todo se escribe en una carpeta temporal hermana, que solo se renombra a
  `case-XXXX/` al final. Si algo falla, no queda un caso a medias.
* **Separación.** El exportador no lee ni escribe ningún registro de inyecciones ni
  ninguna causa raíz. De otros casos solo recibe horas de inyección y restauración.

## Pruebas

```bash
python -m unittest discover -s tests -t .
```

Las pruebas no requieren clúster. Incluyen:

* el rechazo de verbos no permitidos por el wrapper (sin invocar kubectl);
* una comprobación estática de que ningún otro módulo lanza procesos;
* `ventana_limpia`, la paginación y el truncamiento de Loki, la agregación de trazas, la
  agrupación de eventos y la topología;
* ejecuciones completas en `--dry-run`, con verificación de los hashes del manifiesto.
* protección de memoria, snapshots de reinicios y reemplazos, fallos sintéticos de
  lectura y consultas, ceros medidos y volumen truncado;
* neutralidad estática del código, tests y los tres documentos públicos, con términos
  construidos por partes y detección de asociaciones explícitas servicio/escenario.

Todas las pruebas usan respuestas sintéticas, sin conexiones de red ni kubectl real.
Sus carpetas temporales se crean dentro del proyecto y se eliminan al terminar.
