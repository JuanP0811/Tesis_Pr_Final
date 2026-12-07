# Infraestructura y recolección de los 29 casos reales (cluster Online Boutique)

Documento técnico: qué se montó dentro del clúster, cómo funcionó cada plataforma de
observabilidad y de inyección de fallos, y cómo se delimitaron y recolectaron los 29 casos
reales que alimentan B0/B1/P1. Arranca desde el punto en que se confirmó que el clúster podía
inyectar **todos** los tipos de fallo con normalidad (tras la actualización de WSL); no cubre el
periodo anterior en que delay/loss no funcionaban.

## 1. Punto de partida: WSL actualizado, inyección de red verificada

Tras actualizar WSL, el kernel de la distro `docker-desktop` (Docker Desktop corre Kubernetes
sobre una distro WSL2 propia) pasó a tener los módulos de red que Chaos Mesh necesita para
`NetworkChaos`: `sch_netem` (delay, loss, duplicación, corrupción), junto con `HTB`, `TBF`,
`PRIO`, `INGRESS` y los clasificadores `U32`/`FW`/`BASIC` para filtrar por destino, y `IP_SET`/
`NETFILTER_XT_SET`/`NET_EMATCH_IPSET` para aplicar el efecto solo al tráfico hacia ciertos pods.
Se confirmó leyendo `/proc/config.gz` y `/proc/modules` dentro de esa distro, no solo
asumiéndolo por la versión de WSL.

Con eso confirmado, se instaló Chaos Mesh 2.8.8 por Helm en el namespace `chaos-mesh`
(`chaosDaemon.runtime=docker`, `chaosDaemon.socketPath=/var/run/docker.sock`, dashboard
desactivado), quedando operativos el `chaos-controller-manager` (3 réplicas), el `chaos-daemon`
y el `chaos-dns-server`, con los CRDs `NetworkChaos`, `StressChaos`, `PodChaos`, `IOChaos`, entre
otros, registrados en el clúster.

**Prueba real antes de confiar en él para la campaña** (pod `nettest`, busybox, hacia
`currencyservice`, vía ping):

| Fase | Resultado medido |
|---|---|
| Base | 0,12 ms, 0% de pérdida |
| `NetworkChaos` delay 200 ms | 200,15–200,33 ms en los 5 pings, `AllInjected=True` |
| Tras borrar el delay | 0,09 ms — vuelve a la base |
| `NetworkChaos` loss 50% | 46% de pérdida medida (16 de 30 paquetes), `AllInjected=True` |
| Tras borrar el loss | 10/10 recibidos, 0,07 ms — vuelve a la base |

El efecto se aplica a lo que **sale** del pod objetivo (`direction: to`), y al borrar el recurso
no queda ningún residuo (0 reinicios en los pods de Online Boutique antes/después). Con esto
quedó verificado con mediciones reales, no solo por la versión del kernel, que el clúster podía
inyectar `delay` y `loss` con la misma limpieza que ya tenía para `cpu`/`memory`/`oom`/
`crashloop`.

## 2. Qué se montó dentro del clúster (namespace `monitoring`)

Cuatro piezas, todas instaladas con límites de recursos bajos a propósito (el clúster corre
sobre Docker Desktop, no sobre hardware dedicado):

### 2.1 Prometheus (`kube-prometheus-stack` por Helm)

Solo el componente de métricas: `alertmanager`, `grafana`, `nodeExporter`, `kubeEtcd`,
`kubeScheduler`, `kubeControllerManager` y `kubeProxy` deshabilitados. Retención de 2 días,
scrape cada 15 s, límite de memoria 1500Mi. Expuesto por `kubectl port-forward` a
`localhost:9090`. Es la fuente de `cpu_usage_cores`, `memory_working_set_bytes` y, para las
reglas K1-K5, `kube_pod_container_status_restarts_total` y eventos de reinicio por pod.

### 2.2 Loki + Grafana Alloy (logs)

Loki (Helm) en modo `singleBinary` (1 réplica), almacenamiento en filesystem,
`replication_factor: 1`, sin caché de chunks/resultados, sin gateway — configuración mínima
para un solo nodo. Expuesto a `localhost:3100`.

La recolección de logs la hace **Grafana Alloy** (no Promtail), configurado explícitamente para
descubrir solo pods del namespace `online-boutique` (`discovery.kubernetes` con
`namespaces.names = ["online-boutique"]`), reetiquetar `namespace`/`pod`/`container`, y
reenviarlos a `loki.write` en `http://loki.monitoring.svc.cluster.local:3100`. El RBAC de Alloy
está acotado a `get/list/watch` sobre `pods`/`pods/log` en ese único namespace.

### 2.3 Jaeger (trazas, Deployment manual, no Helm)

A diferencia de Prometheus/Loki, Jaeger se desplegó como un `Deployment` propio con un
`ConfigMap` de configuración del colector OTel (`cr.jaegertracing.io/jaegertracing/jaeger:2.11.0`,
modo `all-in-one` vía el pipeline `otlp → jaeger_storage_exporter`). El almacenamiento es
**en memoria** (`memstore`, `max_traces: 30000`) — deliberadamente sin backend persistente — con
un límite de memoria del pod de 1536Mi. Expuesto a `localhost:16686` (API de consulta) y
`:4317` (OTLP gRPC, el que usan los servicios de Online Boutique vía
`COLLECTOR_SERVICE_ADDR=jaeger.monitoring.svc.cluster.local:4317`).

Esta elección de almacenamiento en memoria con límite bajo es la razón por la que el exportador
(sección 3) tiene que tratar a Jaeger con cuidado: una consulta demasiado grande puede hacer que
el pod llegue al límite de memoria, se reinicie, y pierda **todas** las trazas acumuladas.

### 2.4 Chaos Mesh (inyección de fallos)

Cubierto en la sección 1. `chaos-mesh` namespace separado de `monitoring`; CRDs disponibles en
todo el clúster, pero las inyecciones siempre se aplican con `selector.namespaces: [online-boutique]`
y `labelSelectors.app: <servicio>`, nunca a nivel de clúster completo.

## 3. Cómo se recolectó la evidencia de cada caso: `rca_exporter`

El exportador (`exportador/rca_exporter`) es el único programa que lee de estas plataformas para
construir un caso. Reglas de diseño fijas:

- **Solo lectura.** Un único wrapper de `kubectl` (`kube.py`) acepta exclusivamente `get`,
  `describe`, `logs`; cualquier otro verbo lanza una excepción antes de ejecutar nada. El cliente
  HTTP solo implementa `GET`.
- **Ventana fija por caso**: dado `--t-inject` (hora de la inyección) y duraciones `--pre-seconds`/
  `--post-seconds` (720 s por defecto cada una), construye las ventanas PRE `[t_inject-PRE,
  t_inject)` y POST `[t_inject, t_inject+POST]`, y consulta las tres plataformas para esa ventana
  exacta.
- **`ventana_limpia`**: antes de aceptar un caso de campaña, exige `--other-injections` (las horas
  de las demás inyecciones de la misma corrida) y falla con código 3 si no se le dan — así nunca
  se exporta un caso cuya ventana se solapa con otra inyección sin que quede declarado.
- **Protección de memoria de Jaeger**: antes de consultar Jaeger, mide con Prometheus el
  `working_set/límite` de los pods `jaeger*` en `monitoring` (últimos 5 min). Si supera 0,7 (el
  umbral por defecto), **no consulta Jaeger en absoluto** para ese caso y lo registra como
  `jaeger_memory_guard` en `missing_signals.json` en vez de arriesgar el pod. Las consultas reales
  se hacen además en tramos acotados (`--jaeger-chunk-seconds 30`, `--jaeger-limit-per-chunk 300`)
  para no pedir de golpe más de lo que el almacenamiento en memoria puede entregar.
- **Snapshot de Jaeger antes/después**: si el pod de Jaeger se reinició durante la exportación
  (detectado por contador de reinicios), las trazas de ese caso quedan marcadas `partial: true`,
  `reliable: false` en vez de presentarse como completas.

Cada caso queda como una carpeta `case-XXXX/` con exactamente estos archivos:

| Archivo | Fuente | Contenido |
|---|---|---|
| `metrics.json` | Prometheus + volumen de logs de Loki | Series `cpu_usage_cores`/`memory_working_set_bytes` por servicio y fase, más conteo de líneas de log por fase (incluye ceros) |
| `logs.jsonl` | Loki | Una línea JSON por entrada de log, filtrada por la etiqueta `service` |
| `traces_agg.json` | Jaeger | Agregados PRE/POST por `(origen, destino, operación)`: conteo, errores, p50/p90 — nunca spans crudos |
| `k8s_state.json` | kubectl (`get`/`describe`) | Snapshot de pods + eventos agrupados por (objeto, motivo) |
| `ip_to_service.json` | kubectl (`get svc`) | IP de clúster → servicio |
| `missing_signals.json` | — | Qué señales faltaron y por qué (nunca se omite ni se rellena con un cero inventado) |
| `manifest.json` | — | sha256 y tamaño de cada archivo, versiones, horas, parámetros efectivos, truncamientos, `ventana_limpia` |

Todo se escribe primero en una carpeta temporal hermana y solo se renombra a `case-XXXX/` al
final — si algo falla a mitad de camino, no queda un caso a medio exportar.

## 4. Cómo se automatizó la inyección: `ejecutor_campana`

Para `cpu`, `memory`, `oom` y `crashloop` sobre los tres servicios objetivo
(`checkoutservice`, `currencyservice`, `productcatalogservice`) existe un programa dedicado,
`ejecutor_campana`, con cuatro subcomandos:

- **`preflight`**: comprobación de solo lectura antes de tocar nada — contexto `docker-desktop`
  activo, namespace `online-boutique`, los tres Deployments en su estado base (límites, env,
  estrategia), pods `Running`/`Ready`, sin `StressChaos` residual, Prometheus/Loki/Jaeger
  respondiendo, `rca_exporter --help` disponible, topología legible.
- **`plan`**: genera el plan de casos con una semilla fija (reproducible: mismo seed → mismo
  orden y misma elección de variable de entorno para `crashloop`).
- **`run --confirm-real`**: por cada caso del plan — deja el sistema limpio (regla de higiene:
  pods `Ready`, sin caos residual, regla específica de `currencyservice` por edad y memoria),
  inyecta el fallo (`StressChaos` para cpu/memory, patch de `requests.memory`+`limits.memory`
  para `oom`, `kubectl set env` quitando una variable obligatoria para `crashloop`), espera la
  ventana POST, llama a `rca_exporter`, restaura, y registra la verdad (servicio, tipo,
  `t_inject`) en un archivo **privado** aparte del caso exportado — nunca en la carpeta pública
  del caso ni en la consola.
- **`restore --confirm-real`**: limpieza manual asistida si algo quedó a medias.

Sin `--confirm-real`, cualquier comando imprime lo que haría y termina con código 2 sin tocar el
clúster — así se puede ensayar la secuencia completa (`--dev-run`) antes de una corrida real.
Garantía explícita de restauración: el `finally` del runner repone el estado base incluso ante
una excepción o una interrupción manual (`KeyboardInterrupt`) a mitad de un caso.

**Delay y loss** (los dos tipos de fallo de red) se incorporaron después, una vez verificado el
punto 1, como una extensión del mismo patrón de receta (manifiesto `NetworkChaos` con
`action: delay`/`action: loss` sobre el servicio objetivo, igual selector y misma lógica de
limpieza/restauración que `StressChaos`), registrando su propia verdad en un archivo privado
separado (`verdad_delay_loss.jsonl`) del resto de la campaña (`verdad_campana.jsonl`), y pasando
por el mismo `rca_exporter` al cierre de cada caso.

## 5. Cómo se delimitaron los 29 casos

El universo de inyección quedó acotado a propósito a **3 de los 10 microservicios** de Online
Boutique (`checkoutservice`, `currencyservice`, `productcatalogservice`) — los únicos con
Deployments cuyo estado base (límites de recursos, variables de entorno obligatorias, estrategia
de despliegue) se documentó y congeló antes de empezar a inyectar — cruzados con **6 familias de
fallo**: `cpu`, `memory`, `oom`, `crashloop`, `delay`, `loss`. No todas las combinaciones están
igual de pobladas porque algunas no son válidas o no se repitieron:

- `oom` solo se aplicó a `currencyservice` (es el único de los tres sin su propio mecanismo de
  `panic`/`log.Fatalf` por variable de entorno faltante, lo que lo hace candidato más limpio para
  forzar `OOMKilled` bajando el límite de memoria a 24Mi).
- `crashloop` se concentró mayormente en `checkoutservice` (tiene más variables de entorno
  obligatorias que se pueden retirar una a una).
- `memory` (vía `StressChaos`) es válido para `checkoutservice` y `productcatalogservice`, no
  para `currencyservice` (reservado para `oom`).

Resultado final: **29 casos reales**, `checkoutservice` (11), `currencyservice` (9),
`productcatalogservice` (9); los otros 7 microservicios de Online Boutique (`frontend`,
`cartservice`, `adservice`, `emailservice`, `paymentservice`, `shippingservice`,
`recommendationservice`) nunca recibieron inyección directa — solo aparecen en los
diagnósticos como candidatos o como parte de la propagación observada.

Cada caso quedó con su `t_inject` real, su servicio y su tipo de fallo verdadero guardados
**únicamente** en el registro privado (`verdad_campana.jsonl`/`verdad_delay_loss.jsonl`), nunca
dentro de la carpeta pública del caso ni en ningún archivo que toquen los agentes/el baseline —
la separación entre "lo que vio el exportador" y "lo que realmente se inyectó" es deliberada,
para que la evaluación posterior (B0/B1/P1) sea ciega.

## 6. Verificación de que la evidencia recolectada era real, no ruido

Antes de usar los 29 casos para cerrar el baseline, se auditaron contra su propia verdad privada:
para cada caso se comprobó que la señal esperada según el tipo de fallo apareciera realmente en
los datos exportados (p. ej. `cpu`/`memory`: aumento >30% en la fase POST en `metrics.json`;
`oom`/`crashloop`: reinicios o razón de terminación en `k8s_state.json`; `delay`: p90 de latencia
sube >30% en `traces_agg.json`; `loss`: sube la tasa de errores o la latencia en las mismas
trazas). Los pocos casos marcados inicialmente como "sospechosos" se investigaron caso por caso
comparando contra casos gemelos (mismo servicio/tipo) antes de aceptarlos — no se descartó ni se
corrigió nada a ciegas.

## 7. Dónde queda todo

- **Infraestructura** (manifiestos de Helm/K8s usados): `infra/values-prometheus.yaml`,
  `infra/values-loki.yaml`, `infra/values-alloy.yaml`, `infra/jaeger-v2.yaml`,
  `infra/values-chaos.yaml` (nota: con `-f values-chaos.yaml` aplicado, Chaos Mesh queda con
  `enableFilterNamespace: true` sin `online-boutique` en la allowlist, lo que rompe la selección
  de pods — Chaos Mesh se reinstaló sin ese archivo de valores).
- **Parámetros de la campaña** (límites/env base de los 3 Deployments, consultas de Prometheus
  verificadas): `ejecutor_campana/campana/parametros-campana.json`.
- **Ejecutor**: `ejecutor_campana/` (código, pruebas, `README.md`, histórico en `INFORME_V1.md`).
- **Exportador**: `exportador/rca_exporter/` (código, `README.md`, `DECISIONES.md`).
- **Los 29 casos ya exportados** (6 archivos por caso, formato de la sección 3):
  `agentes/fixtures_reales/case-20XX/`.
- **Verdad privada** (nunca expuesta a los agentes ni al baseline):
  `C:/rca_runs/campana/privado/verdad_campana.jsonl` y `verdad_delay_loss.jsonl`.
