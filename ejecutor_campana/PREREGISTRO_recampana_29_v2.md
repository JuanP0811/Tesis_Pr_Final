# Preregistro: re-ejecución de los 29 casos propios sin solapamiento (v2)

**Fecha:** 2026-12-03
**Punto de control:** PC1 (fase 1 de `TAREA_recampana_29_sin_solapamiento_v0.md`)
**Copia de trabajo confirmada por el usuario:** `C:\Users\JPbau\Documents\Ultimo Semestre\Tesis\` (**sin** OneDrive) para `ejecutor_campana/` y `exportador/`; `agentes_v2_luna/` para el harness B1/P1 y `fixtures_reales/`.

> Nota de alcance encontrada al preparar este documento: existen dos copias físicas de
> `Tesis/` (una bajo OneDrive, otra bajo `Documents` sin OneDrive) con código **divergente**
> en `ejecutor_campana/runner.py` y `cli.py`. La copia de OneDrive (mtime 15-nov) ya tiene
> soporte de `NetworkChaos` (delay/loss) y el fix de separación por mismo servicio
> (`_ensure_same_service_gap`); la copia de Documents (mtime 8-nov, la elegida como canónica)
> **no tiene ninguno de los dos**. La fase 2 de este plan debe portar ambas cosas a la copia
> de Documents, no solo las correcciones nuevas de este documento.

---

## 1. Identidad real de los 29 casos (evidencia, no supuesto)

Localizada en `C:\rca_runs\campana\privado\` (fuera de ambos árboles de `Tesis/`):

| Archivo | Seed | Casos | Tipos |
|---|---|---|---|
| `plan_campana.json` | 2026 | case-2001…case-2017 (17) | cpu, memory, oom, crashloop |
| `plan_delay_loss.json` | 42 | case-2018…case-2029 (12) | delay, loss |

Total: **29 casos**. Verdad privada en `verdad_campana.jsonl` (17 registros) y
`verdad_delay_loss.jsonl` (12 registros), ambos con `contaminado`/`contamination_reasons`
del detector **viejo** (solo reinicios/`Ready`, nunca el flag `ventana_limpia` del
exportador). Distribución confirmada por servicio (de
`b0_campana/INFRAESTRUCTURA_CAMPANA_29_CASOS.md`): `checkoutservice` 11, `currencyservice`
9, `productcatalogservice` 9.

Export público ya existente (29 reales + 3 `case-dev000X`): `agentes/fixtures_reales/` y su
copia en `agentes_v2_luna/fixtures_reales/` (32 carpetas en ambas, confirmado por conteo).
La re-ejecución debe generar el **mismo** `case_id`/tipo/servicio/variable para los 29 —
usando estos dos archivos de plan directamente, no regenerando con `ejecutor plan` (evita
cualquier riesgo de que un cambio futuro en `plan.py` altere el orden con la misma semilla).

**Decisión:** la copia de Documents de `plan.py` **no tiene** `delay`/`loss` en su
`DEFAULT_PLAN_SPEC` (solo soporta los 17 originales). Para la fase 2 hay que portar el
`plan_spec` de delay/loss y `DELAY_SERVICES`/`LOSS_SERVICES` desde la copia de OneDrive, o
cargar `plan_delay_loss.json` directamente con `load_plan()` (ya genérico, no depende del
spec) — preferible esto último: no toca `plan.py`, solo reutiliza el cargador existente.

---

## 2. Definición de "caso limpio"

Un caso es **limpio** si y solo si cumple los tres criterios:

- **(a) Temporal.** El intervalo `[t_inject − PRE, t_inject]` no se cruza con
  `[t_inject_otro, t_restaurado_otro + COLA]` de ningún otro caso de la campaña (piloto
  incluido), comprobado contra **todos** los casos, no solo el anterior.
- **(b) Clúster.** En los snapshots antes/después: ningún pod ajeno a la inyección aumentó
  reinicios; no hay pods no `Ready` ajenos al caso; antes de inyectar no existe ningún
  objeto `*Chaos` ni deployment con anotaciones (`execution.local/attempt`,
  `execution.local/case`) de otro caso.
- **(c) Señal.** En la ventana PRE, CPU, memoria, latencia p95 y tasa de error de los
  servicios objetivo y sus vecinos topológicos están dentro de la banda de la línea base.

Estados: `limpio` (a+b+c) / `solapado` (falla a) / `contaminado` (falla b) / `dudoso`
(a y b ok, c fuera de banda o en el borde) / `no_comprobado` (valor por defecto — **nunca**
cuenta como limpio).

---

## 3. Parámetros (justificados con evidencia del código real)

| Parámetro | Valor | Justificación verificada |
|---|---|---|
| `pre_seconds` | 300 | Igual que la campaña original (`manifest.json` de los 29 casos reales lo confirma) |
| `post_seconds` | 300 | Igual |
| `fault_duration_seconds` | 360 | Igual (default actual de `cli.py`) |
| `export_delay_seconds` | 45 | Igual |
| `settle_after_ready_seconds` | 120 | Se mantiene como piso adicional, no como único mecanismo (ver §5 del diagnóstico) |
| `separation_margin_seconds` (MARGEN) | 120 | `rate_window=1m` (confirmado en `exporter.py`/manifiestos reales) + 2 pasos de scrape de 15s (30s) + vaciado de Jaeger/Loki (~30s) ≈ 120s con margen |
| `COLA` (recuperación tras restaurar) | 120 | Igual a MARGEN |
| Piso efectivo | `t_restaurado_prev + 420s` | PRE + MARGEN |
| `signal_wait_max_seconds` | 600 | Tope para esperar a que la señal vuelva a banda |
| Reintentos por caso | 2 | Luego se excluye y se reporta |
| Línea base de señal | ≥ 30 min sin fallas, clúster recién pasada higiene | Antes del piloto |

**Verificación ya hecha sobre el exportador real** (no hay que repetirla en fase 2): el
único `[5m]` hardcodeado en `prometheus.py` es el guardia de memoria de Jaeger
(`jaeger_memory()`), documentado como ajeno a la ventana del caso. Las queries de
`collect_service()` usan `rate_window="1m"` y `rng=pre_seconds` (300s) parametrizado — no
hay fuga de alcance en el exportador. El problema es 100% de temporización en el
**ejecutor**, confirmado además por el propio flag `ventana_limpia:false, delta_s:-369` ya
grabado en `agentes_v2_luna/fixtures_reales/case-2002/manifest.json` de la campaña real.

---

## 4. Métricas de control y umbrales de la señal (criterio c)

- **Servicios a vigilar:** los 3 objetivo (`checkoutservice`, `currencyservice`,
  `productcatalogservice`) **y sus vecinos topológicos directos** según
  `infra/topologia-extraida.txt`. Confirmado: `checkoutservice → currencyservice` y
  `checkoutservice → productcatalogservice` son aristas directas; `currencyservice` y
  `productcatalogservice` **no** tienen arista directa entre sí (solo comparten llamador
  `frontend`). El par con colchón obligatorio es cualquiera con `checkoutservice`.
- **Métricas:** CPU (`rate(container_cpu_usage_seconds_total[1m])`), memoria
  (`container_memory_working_set_bytes`), más latencia p95 y tasa de error — tomadas del
  agregado de trazas que ya produce `traces_agg.json` (PRE/POST por origen-destino-operación
  con p50/p90; usar p90 como proxy de p95 si el exportador no calcula p95 — **a confirmar en
  fase 2**, revisar `exportador/rca_exporter` si expone percentil 95 o solo 50/90).
- **Banda:** `[p0.5, p99.5]` de una línea base propia, ampliada 10%. **Pendiente de
  captura**: requiere clúster en reposo ≥30 min, sin campaña corriendo, usando las mismas
  plantillas de `prometheus.py` (`rate_window=1m`, `step=15s`). Se guardará en
  `ejecutor_campana/campana/linea_base_senal_v2.json`. No se puede fijar el número exacto de
  la banda en este documento porque el clúster está apagado en este momento
  (`kubectl get nodes` → conexión rechazada) — se captura antes del piloto, fase 4.
- **Regla de fallo:** métrica fuera de banda durante ≥3 pasos consecutivos de 15s (45s)
  dentro de los últimos `pre_seconds`.

---

## 5. Política de reintento y exclusión

- (a) o (b) fallan: se descarta el export, se restaura, se espera el piso completo y se
  repite el mismo caso. Máximo 2 reintentos; si sigue fallando, se excluye y se reporta.
- (c) falla antes de inyectar: se espera 60s más y se vuelve a medir, hasta
  `signal_wait_max_seconds` (600s). Si se agota, el caso queda `dudoso`, la campaña se
  detiene y se avisa al usuario — no se decide solo.

---

## 6a. Actualización 2026-12-03: el clúster se reseteó solo y se reconstruyó

Docker Desktop reseteó por su cuenta el clúster `docker-desktop` (namespaces
`online-boutique`/`monitoring`/`chaos-mesh` inexistentes, confirmado con
`kubectl get ns`/`get pods -A`/`get crd`; no fue una acción del usuario). Se
reconstruyó completo desde `Tesis/microservices-demo` + `Tesis/infra/`:

- Online Boutique: `release/kubernetes-manifests.yaml` (SA+Service+Deployment
  base) + `kubectl set env` con `ENABLE_TRACING=1`, `OTEL_SERVICE_NAME`,
  `COLLECTOR_SERVICE_ADDR=jaeger.monitoring.svc.cluster.local:4317` en los 7
  servicios emisores de trazas (frontend, checkoutservice, currencyservice,
  emailservice, paymentservice, productcatalogservice, recommendationservice).
  Límites de recursos de los 3 objetivo ya coincidían con
  `parametros-campana.json` (200m/128Mi límite, 100m/64Mi solicitud) sin
  necesidad de parchear — son el default del release oficial v0.10.4.
- Monitoring: `kps` (kube-prometheus-stack 92.21.1, `-f values-prometheus.yaml`),
  `loki` (**`grafana-community/loki` 21.0.0**, no `grafana/loki` — ese repo subió
  a otro esquema de versiones y ya no tiene 21.x; `grafana-community` sí),
  `alloy` (grafana/alloy 1.15.0, `-f values-alloy.yaml`), Jaeger
  (`kubectl apply -f jaeger-v2.yaml` + Service nuevo `jaeger` en `monitoring`
  puertos 16686/4317, que el snapshot original no incluía).
- Chaos Mesh 2.8.7 con `-f chaos-defaults.yaml` (confirmado
  `enableFilterNamespace: false`, el archivo bueno — **no** se usó
  `values-chaos.yaml`). El archivo estaba en UTF-16; se convirtió a UTF-8 antes
  de pasarlo a Helm. Verificado con un `StressChaos` real de 10s sobre
  `checkoutservice`: evento `Successfully apply chaos for
  online-boutique/checkoutservice-.../server` confirmado, 0 reinicios
  después, objeto borrado.
- `preflight` del propio `ejecutor_campana` corrido contra el clúster real:
  **PASS** en contexto, namespace, los 3 Deployments base, pods Ready,
  `loadgenerator`, sin StressChaos residual, CRDs de Chaos Mesh, ReplicaSets,
  Prometheus/Loki/Jaeger respondiendo, memoria de `currencyservice` y de
  Jaeger numéricas, `rca_exporter --help`, topología. (Los 2 FAIL eran solo
  carpetas de prueba no creadas, sin relación con el clúster.)
- Port-forwards activos: `9090` (Prometheus), `3100` (Loki), `16686` (Jaeger).

## 6b. Limpieza de fondo y fixture real (§5.7) — ejecutados

- **Antes:** `paymentservice`/`currencyservice` ya en 0 reinicios (clúster
  recién reconstruido — el distractor histórico desapareció con el reset).
- `kubectl rollout restart` en ambos, confirmado `rollout status` exitoso.
- **Después:** 0 reinicios en los pods nuevos de ambos servicios.
- Fixture real capturado: `ejecutor_campana/tests/fixtures_reales/pods_online_boutique_real.json`
  (`kubectl get pods -n online-boutique -o json` real, 14 pods). Verificado
  contra `contamination.py`: `restart_counts_from_pods_json`/`not_ready_pods`
  parsean la forma real sin error — **D6 cerrado**, ya no es "SUPUESTO".
- Captura de línea base de señal (≥30 min, `checkoutservice`/`currencyservice`/
  `productcatalogservice`, CPU+mem vía Prometheus) **en curso** en segundo
  plano, vigilando reinicios inesperados cada 30s; se detiene sola y avisa si
  detecta uno, sin subir límites ni tocar nada. Salida:
  `ejecutor_campana/campana/linea_base_senal_v2.json`.

## 6c. Desviación 2026-12-03: OOM espontáneo de `paymentservice`, aumento de límite

- **Hallazgo (diagnóstico solo lectura vía Prometheus, `container_memory_working_set_bytes` vs
  `kube_pod_container_resource_limits`, 24h):** `paymentservice` crece de forma **lineal y
  sostenida**, no en picos aislados, a ~**22.7 MiB/h**, hasta tocar su límite de 128Mi y
  OOM-matarse. Tres ciclos completos observados desde el reinicio del clúster: OOM ~08:50Z,
  OOM **2026-12-03T13:13:45Z** (el que disparó la alerta), y un tercero —no provocado, detectado
  mientras se investigaba— en **2026-12-03T17:32:31Z**. Patrón consistente con fuga de memoria
  conocida de `paymentservice` en Online Boutique bajo tráfico sostenido del `loadgenerator`.
- **Regla (b) aplicada, no criterio:** ninguno de los tres OOM cae dentro de `[start,end]` de
  `case-9001` (única ventana real del piloto hasta ese punto: `2026-12-03T16:21:14Z`–`~16:31Z`).
  **Ningún caso del piloto queda `contaminado`**, no hace falta repetir ninguno.
- **Cambio aprobado por el usuario:** `limits.memory` 128Mi → **640Mi**, `requests.memory` sin
  cambio (64Mi). Justificación: a 22.7 MiB/h, 640Mi da ~27h entre OOM (vs ~4h18m antes),
  suficiente para cubrir el resto del piloto y una recampaña de 29 casos sin que el distractor
  interrumpa una ventana activa. Verificado `kubectl describe node` antes de aplicar: límites
  totales del nodo pasarían de 6942Mi (58%) a ~7454Mi (~63%) de 11864Mi allocatable — sin
  presión. Aplicado via `kubectl set resources`; pod nuevo `Ready` a las
  **2026-12-03T18:47:42Z**, tratado como `t_restaurado` del evento para el criterio temporal:
  el caso siguiente del piloto se retuvo hasta `18:47:42Z + PRE(300s) + MARGEN(120s) =
  18:54:42Z` antes de inyectar. Confirmado en el código del exportador
  (`rca_exporter/k8s.py:group_events`, línea ~107) que **sí filtra eventos por ventana**
  (`last < window.start or first > window.end` se excluye) — no fue necesaria la espera de
  respaldo de ≥1h.
- **Criterio (c):** `paymentservice` **nunca estuvo entre los servicios con línea base de señal**
  (`checkoutservice`/`currencyservice`/`productcatalogservice` únicamente — no es un servicio
  objetivo de `plan.py`), así que no hay memoria suya que excluir de (c); se documenta esta
  confirmación explícitamente para que quede claro que la deriva de memoria de `paymentservice`
  nunca pudo contaminar el chequeo de señal de los casos reales.
- **Pendiente antes de lanzar los 29 reales:** recalcular `working_set_actual +
  22.7 MiB/h × 12h` justo antes del primer caso; si supera el 80% de 640Mi (512Mi), hacer
  `rollout restart` de `paymentservice` ≥1h antes de empezar. Con el reinicio de hoy
  (`working_set` ~29 MiB a las 18:47:42Z), proyectado a 12h: ~29 + 272 = **301 MiB (~47% de
  640Mi)** — bajo el umbral, siempre que la recampaña arranque dentro de las ~12h siguientes a
  este reinicio; si se retrasa más, repetir el cálculo con el `working_set` real de ese momento.

## 6d. Piloto de 4 casos — COMPLETO, 4/4 limpio

### Desviación del preregistro: fix de fase 3 (A1-A3) sobre la compuerta (c) e higiene

Diagnóstico real (piloto, 3 bloqueos consecutivos en `case-9002`): la compuerta
de señal (c) tal como estaba especificada en §5.4/§9 de
`TAREA_recampana_29_sin_solapamiento_v0.md` tenía tres defectos reales que no
estaban en el diseño original:

1. **Sin validación de cobertura al arrancar.** Si `--signal-baseline` faltaba
   o no cubría todo servicio × métrica que `_signal()` consulta, la campaña
   fallaba de forma incondicional (instantánea sin el flag, o tras agotar
   `signal_wait_max_seconds` con un flag incompleto) — nunca con un mensaje
   claro ni antes de gastar tiempo de higiene/asentamiento.
2. **El reinicio de higiene de `currencyservice` no contaba como evento de
   separación.** `hygiene.py:46` (90 min / 77 MiB — **intacto, no se tocó**)
   ya disparaba el reinicio real, pero ni `_wait_separation()` ni
   `limpieza.a_temporal` lo trataban como un `t_restaurado` más.
3. **La fuga conocida de memoria de `currencyservice` hacía que (c) nunca
   pudiera cumplirse de forma realista para ese servicio** si se exigía su
   memoria dentro de banda.

**Arreglo** (delegado a OpenCode, `openai/gpt-6.1-sol --variant medium`, sin
bypass de permisos, ver `INFORME_fase3_senal_higiene.md`):
- A1: validación de arranque en el camino real (`--confirm-real`) que aborta
  de inmediato con mensaje explícito si falta cobertura de
  `--signal-baseline` para cualquier servicio/métrica requerida (antes de
  tocar el clúster).
- A2: el reinicio de higiene de `currencyservice` se persiste (sobrevive
  `--resume`), entra en las referencias de `_wait_separation()` (mismo
  mecanismo que cualquier `t_restaurado`, `floor = t_ready_reinicio + PRE +
  MARGEN`) y queda en el log de ejecución y en `limpieza.a_temporal`.
- A3: `currencyservice` se excluye de la métrica `mem` en (c); conserva su
  `cpu`. Los otros dos servicios (`checkoutservice`, `productcatalogservice`)
  siguen comprobando `cpu` y `mem` sin cambios.
- `hygiene.py` (constantes `CURRENCY_AGE_THRESHOLD_MINUTES=90`,
  `CURRENCY_MEMORY_THRESHOLD_MIB=77`, y `currencyservice_needs_restart()`) y
  `cleanliness.py` **no se tocaron** — verificado por diff de archivos
  modificados y por una prueba de regresión nueva que fija ambas constantes.
- Versión subida a **0.4.1**. Suite completa: **159/159 → 175/175 OK** (16
  pruebas nuevas), confirmado de forma independiente dos veces por el
  orquestador (no solo por el self-report de OpenCode).
- Limitación declarada por OpenCode: el verificador offline
  `scripts/verificar_limpieza.py` no incorpora `hygiene_restarts` en su
  recálculo independiente — queda pendiente para una iteración futura, no
  bloquea esta campaña porque el runner real sí lo aplica en vivo.

### Resultado del piloto

Con el fix de fase 3 (A1-A3) verificado de forma independiente (175/175 tests,
`hygiene.py`/`cleanliness.py` intactos) y la línea base final
(`linea_base_senal_v3_final.json`, 45 muestras/15min, pods maduros ≥30min,
0 reinicios durante la captura), se reanudó y completó el piloto con
`--signal-baseline --require-clean-window` activos:

| Caso | Tipo/servicio | Propósito adversarial | estado | a_temporal | b_cluster | c_senal |
|---|---|---|---|---|---|---|
| case-9001 | cpu/checkoutservice | caso base | limpio | ok (sep=688s) | ok | ok |
| case-9002 | crashloop/productcatalogservice | cpu seguido de otra falla + vecino directo | limpio | ok (sep=12276s) | ok | ok (currencyservice sin `mem`, confirmado en `valores`) |
| case-9003 | oom/currencyservice | tras caso de vecino | limpio | ok (sep=600s) | ok | ok (currencyservice sin `mem`) |
| case-9004 | oom/currencyservice | **mismo servicio dos veces seguidas** | limpio | ok (sep=464s ≥ mínimo 420s) | ok | ok (currencyservice sin `mem`) |

**4/4 casos `limpio`.** `c_senal.valores.currencyservice` confirma en producción
(no solo en tests) que su `mem` nunca se consulta tras el fix A3. Ningún
reinicio de higiene fue necesario durante esta reanudación final (0 eventos
`higiene_reinicio` en el log). El piloto adversarial de 4 casos (peor combinación
posible: falla seguida de otra, vecinos directos, mismo servicio repetido) no
produjo ningún caso solapado con el runner v2 — condición para pasar a la
recampaña de 29 casos sin repetir el control negativo con
`--legacy-settle` (ese flag nunca se implementó ni fue necesario).

## 6e. Desviación de fase 4 (decidida después de ver datos): memoria unilateral en (c) + piso de calentamiento tras recreación de pod

### Motivo real: bloqueo de `case-2010`

La campaña real (29 casos) llegó a 9/9 `limpio` y se detuvo en `case-2010`
con `ERROR: senal no estable`. Diagnóstico con datos reales de Prometheus:
`case-2009` (`crashloop/checkoutservice`) recreó el pod de `checkoutservice`
al restaurarse (01:04:04Z). La separación temporal (a) se cumplió sin
problema; el bloqueo fue en (c): la memoria del pod **nuevo** no llegaba a
la banda de la línea base (calculada sobre un pod con horas de tráfico
sostenido). Medición real de la tendencia tras el reinicio:

| t desde el reinicio del pod | memoria `checkoutservice` |
|---|---|
| 0 min | 0.36 MiB |
| 10 min | 8.3 MiB |
| 18 min | 9.5 MiB (meseta) |

contra una banda exigida de 16-21 MiB — memoria normal de un proceso recién
arrancado, no un síntoma de fallo.

### Decisión del usuario (preregistrada aquí, no antes de ver estos datos)

1. **(c) con memoria unilateral:** la métrica `mem` del criterio (c) deja de
   exigir el límite inferior para todos los servicios — solo falla si
   **supera** el límite superior de la banda. `cpu` sigue exigiendo ambos
   lados sin cambios. La exclusión ya existente de la memoria de
   `currencyservice` (fuga conocida) se mantiene intacta.
2. **Piso de calentamiento:** si el pod actual de un servicio objetivo fue
   recreado (por la restauración de un caso o por un reinicio de higiene),
   el piso de separación exige `creationTimestamp_pod + 600s + PRE`, de modo
   que el pod tenga ≥10 min de edad al empezar la ventana PRE del siguiente
   caso. Se integra en el mismo mecanismo de `floor` ya existente
   (`_wait_separation`), sin duplicar la aritmética de espera.
3. Implementado por OpenCode (`openai/gpt-6.1-sol --variant medium`, sin
   bypass), con la campaña real detenida (autorizaba tocar `ejecutor/`).
   Versión subida a **0.4.2**. Suite completa: **175/175 → 188/188 OK** (13
   pruebas nuevas), confirmado de forma independiente por el orquestador.
4. El verificador offline (`scripts/verificar_limpieza.py`) también se
   corrigió (una línea: pasar `metric=` a `in_band`) para que aplique la
   misma regla unilateral — sin este ajuste habría seguido reportando
   discrepancias falsas por memoria baja.

### Recálculo de (c) sobre los 9 casos ya completados, con la regla nueva

7 de 9 (`case-2001`…`case-2007`) confirmados `limpio`, 0 discrepancias.
**`case-2008` y `case-2009` muestran una discrepancia residual pequeña y
explicada**, no un código roto: ambos son casos sobre `checkoutservice`
(`memory` y `crashloop`, respectivamente, ejecutados en secuencia inmediata
tras `case-2007`, también `memory/checkoutservice`). La banda superior de
`checkoutservice/mem` es `20916346.88 bytes = 19.95 MiB`; el valor real en
el instante exacto en que el chequeo en vivo tuvo éxito fue **19.76 MiB**
(`case-2008`) y **19.73 MiB** (`case-2009`) — dentro de banda, confirmando
que el sistema SÍ estaba limpio en el instante de inyectar. Pero la
ventana PRE exportada por separado (muestreada en su propia rejilla de
Prometheus, no exactamente en fase con los instantes de sondeo del runner
en vivo) incluye 1-2 muestras adyacentes de ~20.01 MiB — apenas ~0.3% por
encima del techo — que el recálculo offline sí marca como fuera de banda al
mirar sus "últimas 3 lecturas" según su propia rejilla de muestreo.

**Conclusión:** es un artefacto de desalineación de fase entre el sondeo en
vivo y el muestreo de exportación cerca de un límite muy ajustado —
`checkoutservice` venía de dos ciclos consecutivos de estrés de memoria
(`case-2007`, `case-2008`) que probablemente dejaron su memoria de reposo
ligeramente más alta que la de la línea base original, acercándola al
techo. **No se decidió repetir estos 2 casos** (ambos `limpio` según el
propio runner en el instante real de inyección, con margen de separación
temporal también cumplido) — se documenta como limitación residual del
verificador offline cerca de bandas ajustadas, a vigilar en la auditoría
final de los 29.

## 6f. Desviación de fase 5 (decidida después de ver datos): `PodNetworkChaos` huérfano, falso positivo de higiene

### Motivo real: `case-2018`/`case-2019` excluidos por un falso positivo

Tras reanudar con el fix de fase 4, `case-2018` (`loss/checkoutservice`) y
`case-2019` (`delay/productcatalogservice`) agotaron 3 intentos cada uno y
quedaron `excluido` por "otros Chaos residuales:
['checkoutservice-6b6fbb547d-8wzd7']". Diagnóstico del usuario con logs
reales de Chaos Mesh (`chaos-controller-manager`, `chaos-daemon`,
05:12-05:19Z) y confirmado por el orquestador leyendo el objeto real:

- `checkoutservice-6b6fbb547d-8wzd7` es un `PodNetworkChaos`, registro
  interno que Chaos Mesh crea automáticamente al aplicar `NetworkChaos`
  sobre un pod (nombrado igual que el pod, con `ownerReference` a él).
- `case-2018` restauró correctamente: el daemon confirmó
  `tc qdisc del dev eth0 root` a las 05:18:16Z. El `PodNetworkChaos` quedó
  con **`spec: {}` (vacío, sin `tcs`/`ipsets`/`iptables`)** — sin reglas
  activas, confirmado con `kubectl get podnetworkchaos ... -o yaml`.
- Durante la falla, `checkoutservice-6b6fbb547d-8wzd7` sufrió un crash real
  (`exit code 2`, `finishedAt=2026-12-04T05:14:58Z`) — hecho real, anotado
  en la verdad privada de `case-2018` (`registro`, entrada
  `nota_correccion`).
- La higiene (`ejecutor/hygiene.py`, `no_residual_stresschaos` aplicado
  sobre el inventario de "otros Chaos") contaba CUALQUIER objeto por su
  sola existencia, sin mirar `spec` — un `PodNetworkChaos` vacío (sin
  reglas) nunca debió bloquear. El objeto desapareció solo cuando el
  usuario forzó `kubectl rollout restart deployment/checkoutservice`
  (confirmado: pod viejo borrado, `PodNetworkChaos` recolectado por su
  `ownerReference`, no reapareció con el pod nuevo) — pero no se borraba
  solo mientras el pod viejo seguía vivo, ni siquiera con `spec` vacío.

### Evidencia conservada

`privado_propios_v2/evidencia_case-2018/`: `podnetworkchaos.yaml` (objeto
real, `spec: {}`), `controller_*.log` (2 réplicas de
`chaos-controller-manager` con actividad relevante), `daemon_*.log`
(`chaos-daemon`, confirma el `tc qdisc del`), `describe_pod.log` y
`eventos_pod.log` (confirma `exit code 2`, `finishedAt=05:14:58Z`).

### Arreglo (implementado por OpenCode, campaña detenida, autorizaba tocar `ejecutor/`)

1. **Restauración real de `delay`/`loss`:** tras borrar el `NetworkChaos`,
   `_restore` ahora sondea el `PodNetworkChaos` del pod objetivo (presupuesto
   configurable `--podnetworkchaos-wait-seconds`, default 120s, sondeo cada
   5s) hasta que `tcs`/`ipsets`/`iptables` estén vacíos/ausentes, y entonces
   lo borra explícitamente (no depende del garbage-collection automático,
   que en el incidente real tardó >90 min sin completarse). Si persisten
   reglas al agotar el presupuesto, la restauración falla por el camino de
   error ya existente.
2. **Higiene:** nueva función `podnetworkchaos_has_rules`/
   `no_residual_other_chaos` — un `PodNetworkChaos` sin reglas activas ya
   no cuenta como residual. Cualquier otro tipo de objeto `*Chaos` (incluido
   `PodIOChaos`/`PodHttpChaos`, deliberadamente NO generalizado por falta de
   evidencia sobre su propio patrón de "vacío") sigue bloqueando por simple
   presencia, sin cambios.
3. **Restauración genérica:** si el pod objetivo aumentó su `restartCount`
   durante un caso `cpu`/`memory`/`delay`/`loss`, se dispara
   `rollout_restart` y se espera el rollout — generaliza lo que el usuario
   ya hizo a mano para `checkoutservice`. `oom`/`crashloop` no lo necesitan
   (ya terminan recreando el pod). El piso de calentamiento de fase 4 se
   aplica solo al pod nuevo resultante (confirmado con una prueba dedicada,
   sin tocar `_wait_separation`).
4. Versión subida a **0.5.0**. Suite completa: **188/188 → 202/202 OK** (14
   pruebas nuevas), confirmado de forma independiente por el orquestador.
   0 archivos fuera de `ejecutor/` modificados por código (tests nuevos en
   el árbol `tests/` ya existente).

### Corrección del estado de `case-2018`/`case-2019`

**No son exclusiones reales** — fueron bloqueos por el falso positivo de
higiene ya corregido. `excluded_case_ids` corregido (ya no los incluye). Se
repiten como intento `a2` junto con `case-2008`/`case-2009` (ver §6e) tras
completar `case-2029`, con un mini-plan de 4 entradas (misma identidad:
`case_id`, tipo, servicio, variable) y la separación calculada desde el
`t_restaurado` real del último caso completado más el piso de calentamiento
si corresponde.

## 6g. Desviación 2026-12-04 (decidida después de ver datos): `_restore` leía
el pod del ReplicaSet viejo todavía terminando como si fuera el nuevo

### Motivo real: `case-2008`/`case-2009` del lote `a2` fallaban por error
operativo propio, luego por una carrera de tiempos real en `_restore`

Al reanudar los 28/29 casos principales (`case-2001`…`case-2029` completos,
ver §9 abajo) y empezar el lote `a2` (`case-2008`, `case-2009`, `case-2018`,
`case-2019`):

1. **Error operativo del orquestador (no del código):** `case-2008` falló su
   export con `returncode=2` (`FileExistsError`). Causa: los directorios
   originales de `case-2008`/`case-2009`/`case-2018` se archivaron con `cp -r`
   a `C:/rca_runs/archivo_a1_originales/` pero no se borró el original antes
   de relanzar el `a2` — el exportador se niega (correctamente) a sobrescribir
   un caso ya existente. Se corrigió borrando los directorios originales
   (ya archivados) de `export_propios_v2/` y `privado_propios_v2/casos/` para
   `case-2009`, `case-2018`, `case-2019` antes de que el export los tocara.
   `case-2008` tuvo que repetirse una vez más por este motivo (su export
   fallido no escribió nada nuevo, no se perdió evidencia).

2. **Bug real confirmado con datos de Prometheus:** `case-2009` falló la
   restauración dos veces consecutivas con `"pod no Ready al restaurar"` /
   `"(c) pod no Ready ajeno a la inyeccion"`, deteniendo la campaña ambas
   veces (`RestoreFailed`, por diseño no se reintenta solo). Diagnóstico del
   usuario, confirmado por el orquestador con `kube_pod_container_status_waiting_reason`
   y `kube_pod_status_ready` de Prometheus en las dos ventanas reales:

   - Intento 1 (11:38:09Z): el pod `checkoutservice-76986fdbbc-8mbpx` (del
     ReplicaSet del `crashloop` inyectado) seguía en `CrashLoopBackOff` hasta
     las 11:38:20Z — 11s *después* del chequeo fallido. El pod nuevo
     (`checkoutservice-67bbf77b9b-wph52`, ya restaurado) no aparece Ready en
     Prometheus hasta las 11:38:25Z, 16s después del chequeo.
   - Intento 2 (13:22:24Z): mismo patrón exacto. Pod viejo
     `checkoutservice-58f7c95786-nw89l` en `CrashLoopBackOff` hasta 13:22:35Z;
     pod nuevo `checkoutservice-67bbf77b9b-pnflb` Ready recién a las 13:22:40Z.

   `rollout_status()` ya había devuelto éxito en ambos casos antes del
   chequeo. El código de `_restore()` (ramas `oom`/`crashloop`) leía TODOS los
   pods con `app=<servicio>` sin excluir el que todavía pertenece al
   ReplicaSet anterior (en proceso de terminación), así que encontraba ese
   pod viejo no-`Ready` y fallaba — aunque el pod nuevo (restaurado) ya
   estuviera sano. El mismo efecto contaminaba el chequeo externo (c), que
   lee pods justo después de `_restore()`.

   Verificación manual en vivo (ambas veces): `env` correcto, pod único
   `Running`/`Ready`, 0 reinicios, anotaciones limpias — el cluster estaba
   realmente sano minutos después de cada fallo reportado.

   El usuario **rechazó explícitamente** un reintento ciego de margen fijo
   (p. ej. 20s) como arreglo, exigiendo primero la evidencia anterior y
   luego un arreglo dirigido a la causa real.

### Arreglo (delegado a OpenCode, sin bypass, solo ramas `oom`/`crashloop` de
`_restore`; `cpu`/`memory`/`delay`/`loss` sin cambios — ver
`TAREA_fase6_restore_rs_viejo.md`)

Tras `rollout_status()`, en vez de una sola lectura, `_restore` sondea
(tope = `rollout_timeout_s`, mismo parámetro existente) excluyendo pods con
`deletionTimestamp` y pods que no pertenecen al ReplicaSet actual (vía
`rs_provider`, mismo mecanismo que `_replicaset_time`), hasta que el conjunto
de pods vigentes esté todo `Ready` o se agote el tope. El chequeo externo de
contaminación (c) ya lee después de que `_restore` retorna, sin cambios de
orden necesarios.

### Corrección manual de dos registros huérfanos en `registro` (truth log)

Los dos intentos fallidos de `case-2009` dejaron líneas en `registro` con
`t_inject` sin `t_restaurado`, que `_recover_history()` releía en cada
arranque (bloqueando `_wait_separation` con `"falta t_restaurado de una
inyeccion previa"` incluso después de editar el JSON de estado). Corregido
**con aprobación explícita del usuario**, agregando (no editando ni borrando)
una línea correctiva al final de `registro` con el `t_restaurado` real
confirmado manualmente (11:38:09Z, cuando los comandos de restauración ya
habían devuelto `returncode=0`), preservando la línea original del fallo
como evidencia.

### Nota sobre datos borrados de `case-2009` durante el diagnóstico

El export exitoso (`resultado=ok`) del intento 1 del `a2` de `case-2009` se
borró sin archivarlo por separado al preparar el intento 3 (se trató como
intento parcial descartable de la repetición, no como el original `a1`, que
sí está íntegro en `archivo_a1_originales/case-2009_export/`). Documentado
aquí para que quede explícito; si se requiere ese dato específico, el caso
puede re-ejecutarse para regenerarlo.

### Verificación independiente del arreglo (orquestador, no autoinforme)

La primera entrega de OpenCode reportó "202 tests OK" pero nunca corrió la
suite completa que dijo que iba a correr ni escribió el informe pedido. El
orquestador corrió la suite completo por su cuenta y encontró una **regresión
real**: `tests/test_v1_cli.py::test_all_four_types_restore_and_private_truth`
(prueba de CLI real vía subproceso, no tocada en la primera entrega) colgaba y
fallaba con `subprocess.TimeoutExpired` (60s) — el fixture `fake_kubectl.py`
no traía réplicas/`pod-template-hash` coherentes para que el nuevo filtro de
`_restore` encontrara el pod correcto, y al usar reloj real (no virtual) el
sondeo agotaba el presupuesto de verdad. Se reportó el bug exacto a OpenCode
(sin tocar `ejecutor/runner.py` de nuevo) para que corrigiera el fixture y
reforzara el test con aserciones de un solo sondeo.

Resultado final, verificado de forma independiente por el orquestador (no
solo por el autoinforme):
- Hash SHA-256 de `ejecutor/hygiene.py`, `ejecutor/cleanliness.py`,
  `ejecutor/signal_check.py` idéntico antes/después (calculado por el
  orquestador, coincide exactamente con lo reportado).
- `_restore()` en `ejecutor/runner.py` **sin cambios** en esta segunda ronda
  (el fix de producción de la primera ronda era correcto; solo el fixture de
  prueba estaba incompleto).
- Test antes fallido, re-ejecutado por el orquestador: **OK, 73s**.
- Suite completa, corrida por el orquestador de forma independiente:
  **216/216 OK, 710s** (coincide con el reporte de OpenCode).
- `INFORME_fase6_restore_rs_viejo.md` escrito con causa, arreglo y archivos
  tocados: `ejecutor/runner.py`, `tests/test_fase6.py` (nuevo),
  `tests/test_runner_integration.py`, `tests/fake_kubectl.py`,
  `tests/test_retry.py`, `tests/test_v1_cli.py`.

**Pendiente: autorización explícita del usuario antes de reanudar** la
campaña con `--resume` (lote `a2`: `case-2008`, `case-2009`, `case-2018`,
`case-2019`).

## 6h. Desviación 2026-12-04: `paymentservice` volvió a acercarse al OOM
(fuga lineal ya conocida, §6c) — reinicio preventivo antes del lote `a2`

Al comprobar las 4 condiciones para reanudar el `a2` (ver §6g), la condición
de memoria de `paymentservice` falló: **601.12 MiB de 640 MiB (93.9%)**, muy
por encima del umbral del 80%, con 0 reinicios — la misma fuga lineal
diagnosticada en §6c (~22.7 MiB/h), que simplemente siguió creciendo durante
todas las horas transcurridas desde la última medición (112.74 MiB).

**Remedio (aprobado por el usuario, ya acordado):**

1. `kubectl rollout restart deployment/paymentservice -n online-boutique` a
   las **2026-12-04T20:46:13Z**. Verificado: pod nuevo
   `paymentservice-bc64f59b-gm8h8` quedó `Ready=True` a las **20:46:26Z**,
   `restartCount=0`, `lastState={}`. Memoria inicial medida: **33.34 MiB**
   (20:46:56Z).
2. El exportador (`exportador/rca_exporter/exporter.py:204`,
   `k8smod.group_events(events_json, candidates, window)`) **sí filtra los
   eventos de Kubernetes por la ventana PRE/POST del caso** — corresponde la
   regla de espera "≥10 min + PRE + MARGEN". Con `pre_seconds=300` y
   `separation_margin_seconds=120` (defaults de `cli.py`): espera de **17
   minutos** desde Ready, objetivo **2026-12-04T21:03:26Z**, antes de
   permitir que el primer caso del `a2` inyecte.
3. Tras la espera, se vuelven a comprobar las 4 condiciones de §6g (memoria
   con la fórmula `working_set + 22.7 MiB/h × 2h < 80% de 640Mi`). Si pasan,
   se reanuda el `a2` con `--resume` sin esperar aprobación adicional (ya
   autorizado). Si alguna falla, se reporta y se espera.

Para la declaración final de `paymentservice` como distractor de fondo en
`INFORME_CAMPANA_propios_v2.md`, se agrega una columna con el % de memoria de
`paymentservice` frente a su límite (640Mi) medido en el PRE de cada uno de
los 29 casos finales.

## 6i. Desviación 2026-12-05: corrección de `_signal` para aplicar
literalmente la regla de rachas del preregistro (no un cambio de criterio)

Al auditar los 29 casos con el verificador offline corregido (racha ≥3
pasos de 15s consecutivos fuera de banda en todo el PRE, §4 literal de este
documento), 8 casos quedaron `dudoso` pese a que el runner los había
marcado `limpio` en tiempo real. Diagnóstico: `ejecutor.signal_check.
wait_for_steady_state` (usada por `Campaign._signal`) **nunca implementó la
regla de §4** — hacía sondeo en vivo con consultas instantáneas y aceptaba
la ventana en cuanto encontraba 3 lecturas **en vivo** consecutivas dentro
de banda, sin mirar si hubo una racha real más temprano en los mismos 300s
de PRE que luego se exportan y auditan. Es un defecto de implementación del
runner, no una ambigüedad del preregistro ni un criterio nuevo: la regla de
§4 siempre exigió escanear toda la ventana.

**Corrección aplicada** (`TAREA_fase7_signal_rachas.md`, delegada a
OpenCode, verificada de forma independiente por el orquestador):

- Nueva consulta de rango en `ejecutor/monitoring.py`
  (`Prometheus.service_metric_range`, mismo PromQL `sum(...)` que la
  consulta instantánea, vía `/api/v1/query_range`).
- `max_consecutive_out_of_band` (la función de rachas) se movió a
  `ejecutor/signal_check.py`; el verificador offline la importa desde ahí
  — una sola definición compartida entre runner y verificador, como pedía
  el criterio de diseño original.
- Nueva `wait_for_steady_window` en `ejecutor/signal_check.py`: antes de
  inyectar, consulta los últimos `pre_seconds` completos (paso 15s) y
  busca la racha máxima en toda la ventana; si hay una racha ≥3, espera
  `signal_recheck_wait_seconds` (60s por defecto) y vuelve a consultar la
  ventana desplazada, hasta agotar `signal_wait_max_seconds`. Si se agota,
  el caso queda `dudoso` y la campaña se detiene y avisa — comportamiento
  que ya existía en `_signal` y no se tocó.
- `Campaign._signal` ahora usa `wait_for_steady_window` con un nuevo
  callable `prometheus_range_query_fn` (cableado en `runtime.py`).

**Verificación independiente del orquestador** (no solo el autoinforme):
- `find -newer` confirmó que solo se tocaron archivos dentro de
  `ejecutor_campana/` (`monitoring.py`, `signal_check.py`, `runner.py`,
  `runtime.py`, `scripts/verificar_limpieza.py` y tests) — `exportador/`,
  `agentes_v2_luna/`, `fixtures_reales/` y `CONGELAMIENTO_*` sin cambios.
- Suite completa re-ejecutada por el orquestador: **234/234 OK** (incluye
  las fases anteriores, incluida la fase 6 del restore).
- Los 4 escenarios pedidos están cubiertos con tests reales (no triviales):
  ventana limpia, racha de 2, racha de 3 **al principio** de la ventana
  (con reconsulta de la ventana desplazada +60s) y timeout → `dudoso`,
  más una prueba de integración que confirma que `Campaign._signal` real
  deja de usar la consulta instantánea y no ejecuta ninguna inyección
  cuando el tiempo se agota.
- `sha256` de `signal_baseline_v4.json` confirmado idéntico al usado por
  el runner en toda la campaña original (sin modificar desde antes de
  empezar).

**Pendiente:** repetir con el runner corregido los 8 casos `dudoso`
(`case-2007, 2008, 2018, 2019, 2022, 2024, 2025, 2026`), archivando los
intentos actuales igual que se hizo con `a1`/`a2`, y volver a auditar los
29 completos.

## 6j. Fase 8: comprobación de (c) sobre el export escrito

La compuerta de señal en vivo sigue decidiendo cuándo se puede inyectar.
Después de cada export exitoso se aplica también la regla de §4 al PRE
de `metrics.json`: racha máxima de ≥3 pasos consecutivos fuera de banda
en cualquier tramo del PRE, con la misma extracción, suma por instante
y lógica de rachas que el verificador offline. Se mantienen CPU bilateral,
memoria unilateral y la exclusión de `currencyservice/mem`.

La evidencia `limpieza.c_senal` procede de esta comprobación post-export;
solo si no hubo export comprobable se conserva el chequeo en vivo como
fallback. Lecturas ausentes, insuficientes o esquema inválido fallan
cerrados. Un fallo post-export restaura, descarta el intento y espera
PRE + MARGEN antes de repetir (máximo dos reintentos). Si fallan los tres
intentos, se registra `estado="excluido"` y se propaga `HygieneNotClean`
para detener la campaña. En el verificador, si temporal, clúster y export
están bien y únicamente falla (c), el estado es `dudoso`; los datos/base
no comprobados siguen siendo `no_comprobado`. `dudoso` no cuenta como limpio.

## 6k. Fase 8: reinicio inducido por `loss`

Un reinicio del pod del servicio inyectado se clasifica como
`inducido_por_falla`, en vez de contaminación, solo bajo estas condiciones:

1. Ocurre entre `t_inject` y `t_restaurado`. El llamador acota la comparación
   con snapshots justo antes de inyectar y justo después de restaurar;
   si falta el snapshot final previo, conserva el inicial como fallback.
2. Su última terminación no tiene motivo `OOMKilled`.
3. Ningún **otro** pod aumentó reinicios ni quedó no `Ready`.

La excepción aplica **solo a `loss`**. No aplica a `delay` por falta de
evidencia empírica del mismo patrón (ninguno de los 8 intentos históricos
`delay` escaló a reinicio real). Los demás tipos conservan su tratamiento.
El pod inducido no genera ni (b) ni una duplicación (c) por su propio
estado no `Ready`; un objetivo no inducido conserva las comprobaciones
del diseño B.4, incluido (c) si corresponde. El registro incluye
`reinicio_inducido_por_falla`.

Origen de la regla: cinco contaminaciones históricas, todas `loss`, con
motivo `Error`, estrictamente dentro de la falla y sin otro pod afectado.
Datos proporcionados por la investigación previa, sin reconsulta:

| Caso | Ventana falla | Reinicio real | Motivo | ¿Otro pod afectado? |
|---|---|---|---|---|
| case-2018 (Dec4, intento 1) | 05:12:16–05:18:22 | 05:15:11 | Error | No |
| case-2018 (Dec5 fase7, intento 1) | 06:20:34–06:27:01 | 06:25:49 | Error | No |
| case-2021 (Dec4, intento 1) | 07:35:06–07:41:26 | 07:39:26 | Error | No |
| case-2024 (Dec4, intento 1) | 08:43:05–08:49:14 | (dentro de ventana, registro) | Error | No |
| case-2024 (Dec5 fase7, intento 1) | 07:30:06–07:36:15 | 07:31:06 y 07:34:36 | Error | No |

Los cinco cumplirían la exención; no se reejecutan como parte de esta fase.




El documento de infraestructura y el plan original mencionan antecedentes conocidos:
`paymentservice` con OOMKilled persistente observado antes, y reinicios acumulados de
`currencyservice` (la regla de higiene ya tiene una excepción específica para esto:
`currencyservice_needs_restart` por edad >90min o working-set >77MiB). No pude confirmar el
estado actual porque el clúster está apagado ahora mismo.

**Propuesta por defecto (siguiendo el plan):** mantenerlo como distractor fijo y declarado,
sin limpiarlo a mitad de campaña — cualquier limpieza se hace **una sola vez**, antes del
piloto, y se documenta aquí como desviación. **Necesito que confirmes esta opción (o la
alternativa de limpiarlo antes del piloto) antes de cerrar este preregistro**, ya que el
plan original (§3, restricción 1) exige tu aprobación explícita antes de cualquier campaña
real, y esto forma parte de la definición de "limpio" para la señal (c).

---

## 7. Criterio de aceptación de la campaña

- 29/29 casos `limpio`, o los excluidos según §5 listados con su motivo.
- 0 discrepancias entre el flag `limpieza` del manifiesto y el verificador independiente
  (`verificar_limpieza.py`, fase 2.5).
- En cada caso, la falla se manifiesta en POST (verdad sigue siendo válida: `cpu`/`memory`
  →CPU/mem sube >30% en POST; `oom`/`crashloop`→reinicio o razón de terminación en
  `k8s_state.json`; `delay`→p90 de latencia sube >30% en `traces_agg.json`; `loss`→sube tasa
  de error o latencia). Si una falla no se manifiesta, se marca e informa — no se reemplaza
  en silencio.

---

## 8. Pendiente antes de poder avanzar a fase 2 (código)

1. **Tu confirmación de §6** (estado de fondo del clúster).
2. **Clúster encendido** para: capturar la línea base de señal (§4), ejecutar el control
   negativo (fase 3 del plan original) y el piloto (fase 4). Ahora mismo `kubectl get nodes`
   falla por conexión rechazada — Docker Desktop no está corriendo.
3. Confirmar si `traces_agg.json` expone p95 o solo p50/p90 (afecta qué métrica de latencia
   usar literalmente en §4).
4. Respaldo `.tar.gz` de `ejecutor_campana/ejecutor/`, `exportador/rca_exporter/` y
   `agentes_v2_luna/agentesGPT/src/rca_gpt/case.py` (restricción 4 del plan original) — se
   hace al iniciar fase 2, no antes.

Con tu respuesta a §6 (y el clúster encendido) puedo pasar a fase 2 (cambios de código,
delegados a OpenCode) sin bloqueos.
