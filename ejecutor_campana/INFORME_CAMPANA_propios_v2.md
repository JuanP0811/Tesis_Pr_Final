# Informe de campaña — recampaña de 29 casos (`propios_v2`)

**FINAL.** Criterio de aceptación de §10.2 de la TAREA cumplido: **29/29
`limpio`, 0 discrepancias**, con la regla de (c) ya corregida y alineada al
preregistro, incluidas sus dos correcciones posteriores (§6j, §6k, ver más
abajo). Este informe deja de estar en BORRADOR.

## 1. Resumen ejecutivo

- 29/29 casos (`case-2001`…`case-2029`, incluyendo el lote de repetición `a2`:
  `case-2008`, `case-2009`, `case-2018`, `case-2019`) completados y marcados
  `limpio` por el runner. 0 casos excluidos de la campaña final.
- (a) separación temporal: **29/29 correctos, 0 discrepancias** con el runner,
  verificado de forma independiente con la fórmula de referencia corregida
  (§4). Solapamiento con cualquier otra inyección conocida: **0 en los 29**,
  con el historial completo de 49 eventos de perturbación (§4, §8).
- (c) señal: tras tres correcciones sucesivas de implementación (§5, §6i,
  §6j — nunca un cambio de criterio), **29/29 `limpio`, 0 `dudoso`**. El
  camino completo:
  1. El verificador original solo miraba los últimos 3 puntos de PRE; al
     corregirlo para escanear toda la ventana por rachas ≥3 (regla literal
     del preregistro), aparecieron **8 casos `dudoso` reales**
     (`case-2007, 2008, 2018, 2019, 2022, 2024, 2025, 2026`).
  2. El chequeo en vivo del runner (`_signal`) tampoco implementaba esa
     regla (aceptaba con 3 lecturas en vivo seguidas, sin mirar toda la
     ventana): corregido en fase 7 (§6i) para que consulte un rango de
     `pre_seconds` y comparta la misma función de rachas que el
     verificador.
  3. Se repitieron los 8 `dudoso` con el runner corregido. 6/8 quedaron
     `limpio` de inmediato; 2 (`case-2022`, `case-2026`) **volvieron a
     mostrar discrepancia** por una causa distinta: la ventana consultada
     en vivo y la ventana exportada están ancladas en instantes distintos
     (5 s de diferencia), lo que desplaza la rejilla de muestreo de 15 s y
     puede ocultar o revelar una racha de ruido de alta frecuencia que no
     tiene relación con ninguna falla. Diagnosticado contra Prometheus en
     vivo (no hipotético): 100% explicado por el desplazamiento de rejilla,
     0% por datos de `rate[1m]` incompletos.
  4. Corrección definitiva (fase 8, §6j): el chequeo de señal que decide
     `limpieza.c_senal` ahora se hace **sobre el `metrics.json` ya
     exportado** (comparte la misma función de rachas), no sobre la
     consulta en vivo previa a inyectar — elimina el desajuste de rejilla
     de raíz. Se repitieron `case-2022`/`case-2026` con esta corrección:
     **ambos `limpio`**.
- Durante la repetición de `case-2018`/`case-2024` (fase 7) se encontró que
  su primer intento salía contaminado por "(b) pod inyectado se reinició
  inesperadamente" — investigado a fondo (§6k) antes de tocar la regla:
  es un efecto real y reproducible de las fallas `loss` (25% de pérdida de
  paquetes rompe el *liveness probe* del propio servicio, con el texto
  literal `Liveness/Readiness probe failed: timeout: failed to connect...`
  en los eventos de Kubernetes). Se corrigió la regla (b) para reclasificar
  ese reinicio como `inducido_por_falla` cuando se cumplen tres condiciones
  verificables, nunca para `delay` (sin evidencia empírica del mismo
  patrón). El reintento automático ya existente volvió a inyectar y ambos
  casos terminaron `limpio` sin necesidad de relajar nada.
- Auditoría de contaminación independiente (§8): sin evidencia de
  contaminación cruzada, residual ni de fondo en ninguno de los 29 casos.
- (b) manifestación de la falla en POST: confirmada en los **29/29** casos
  (§11), incluidos los dos re-ejecutados en fase 9.
- 0 objetos Chaos residuales en el clúster al cierre de la campaña.
- Lapso de calendario total, incluidas las tres rondas de repetición
  (fase 7, fase 8→9): `2026-12-03T22:45:25Z` → `2026-12-05T08:37:10Z`
  (~1 día 10 h), con varias pausas para corrección de código y revisión del
  usuario entre rondas — no es tiempo de ejecución continua desatendida.

---

## 2. Tabla de los 29 casos (estado final)

Fuente: `estado` del runner (`limpieza.json` por caso); separación según la
fórmula corregida (§4); (c) según la regla preregistrada con las
correcciones de §5/§6i/§6j; solapamiento viejo según
`AUDITORIA_PRECONGELAMIENTO.md:54-58` (§10); manifestación en POST según §11.

| Caso | Estado final | Separación s | Ronda | Solape viejo | Solape nuevo | Manifiesta en POST |
|---|---|---:|---|---|---:|---|
| case-2001 | limpio | 463.0 | original | 0 s | 0 | Sí |
| case-2002 | limpio | 467.1 | original | 293–300 s | 0 | Sí |
| case-2003 | limpio | 459.0 | original | 167–180 s | 0 | Sí |
| case-2004 | limpio | 545.4 | original | 293–300 s | 0 | Sí |
| case-2005 | limpio | 786.0 | original | 167–180 s | 0 | Sí |
| case-2006 | limpio | 467.0 | original | 293–300 s | 0 | Sí |
| case-2007 | limpio | 897.0 | fase 7 | 0 s | 0 | Sí |
| case-2008 (a2) | limpio | 431.4 | fase 7 | 0 s | 0 | Sí |
| case-2009 (a2) | limpio | 930.0 | original | 0 s | 0 | Sí |
| case-2010 | limpio | 946.0 | original | 167–180 s | 0 | Sí |
| case-2011 | limpio | 461.1 | original | 293–300 s | 0 | Sí |
| case-2012 | limpio | 1030.0 | original | 167–180 s | 0 | Sí |
| case-2013 | limpio | 464.8 | original | 293–300 s | 0 | Sí |
| case-2014 | limpio | 941.0 | original | 167–180 s | 0 | Sí |
| case-2015 | limpio | 930.0 | original | 167–180 s | 0 | Sí |
| case-2016 | limpio | 539.9 | original | 293–300 s | 0 | Sí |
| case-2017 | limpio | 928.0 | original | 167–180 s | 0 | Sí |
| case-2018 (a2) | limpio | 905.5 | fase 7 (2º intento, §6k) | 0 s | 0 | Sí |
| case-2019 (a2) | limpio | 428.8 | fase 7 | 293–300 s | 0 | Sí |
| case-2020 | limpio | 4114.0 | original | 0 s | 0 | Sí |
| case-2021 | limpio | 1108.3 | original (§6k aplica a su intento descartado) | 0 s | 0 | Sí |
| case-2022 | limpio | 899.0 | **fase 9** (tras §6j) | 293–300 s | 0 | Sí |
| case-2023 | limpio | 488.8 | original | 0 s | 0 | Sí |
| case-2024 | limpio | 906.3 | fase 7 (2º intento, §6k) | 293–300 s | 0 | Sí |
| case-2025 | limpio | 849.1 | fase 7 | 167–180 s | 0 | Sí |
| case-2026 | limpio | 431.2 | **fase 9** (tras §6j) | 293–300 s | 0 | Sí |
| case-2027 | limpio | 474.2 | original | 0 s | 0 | Sí |
| case-2028 | limpio | 1028.4 | original | 293–300 s | 0 | Sí |
| case-2029 | limpio | 503.4 | original | 293–300 s | 0 | Sí |

**(a) separación y solapamiento: 29/29 correctos, 0 discrepancias.**
**(c) señal con la regla preregistrada y las correcciones de §6i/§6j: 29/29
`limpio`, 0 `dudoso`, 0 discrepancias.**
**(b) manifestación en POST: 29/29 Sí.**

---

## 3. Duración real

- Primer evento registrado: `2026-12-03T22:45:25Z` (higiene de `case-2001`).
- Último evento registrado: `2026-12-05T08:37:10Z` (restauración de
  `case-2026`, última repetición de la fase 9).
- Lapso de calendario: no continuo, repartido en varias sesiones (campaña
  original, lote `a2`, fase 7, fase 8→9). Incluye pausas nocturnas, la pausa
  para el remedio de memoria de `paymentservice` antes del lote `a2` (§6h),
  y las pausas de corrección de código y revisión del usuario entre cada
  ronda de repetición (§6i, §6j, §6k).
- Duración efectiva de inyección+exportación por caso (asentamiento 120 s +
  espera POST 345 s + export + restauración): consistente con los ~15–17 min
  estimados en el preregistro para la ejecución *activa* de cada caso.

---

## 4. Corrección aplicada a `verificar_limpieza.py` — (a) separación temporal

**Causa encontrada:** `ejecutor.runner._wait_separation` usa como referencia de
separación el **máximo de TODOS los `t_restaurado` conocidos (de cualquier
caso) y de TODOS los reinicios defensivos de higiene de `currencyservice`**
(`fase=higiene_reinicio` en `registro.ejecucion.log`) — no "la restauración del
caso vecino más cercano". `verificar_limpieza.py` solo consideraba
restauraciones de casos reales, por lo que subestimaba la cercanía del evento
perturbador más reciente y calculaba una separación mayor (más optimista) que
la real.

Confirmado con los 4 casos señalados, buscando el evento exacto detrás de cada
`t_ref` del runner:

| Caso | `t_inject` | `t_ref` (runner) | Evento identificado | Separación runner | Separación verificador (antes → después del fix) |
|---|---|---|---|---:|---|
| case-2010 | 2026-12-04T02:46:03Z | 2026-12-04T02:30:17Z | `higiene_reinicio` de `currencyservice` dentro del propio case-2010 | 946.0 s | 6119.0 → **946.0 s** |
| case-2009 (a2) | 2026-12-04T21:19:19Z | 2026-12-04T21:03:49Z | `higiene_reinicio` de `currencyservice` dentro del propio case-2009 | 930.0 s | (no evaluado antes del fix) → **930.0 s** |
| case-2015 | 2026-12-04T04:21:06Z | 2026-12-04T04:05:36Z | `higiene_reinicio` de `currencyservice` dentro del propio case-2015 | 930.0 s | → **930.0 s** |
| case-2020 | 2026-12-04T07:21:19Z | 2026-12-04T06:12:45Z | `higiene_reinicio` de `currencyservice` registrado durante el procesamiento de `case-2019` | 4114.0 s | → **4114.0 s** |

**Fix aplicado:** `scripts/verificar_limpieza.py` acepta ahora `--execution-log
registro.ejecucion.log`, que inyecta los eventos `higiene_reinicio` de toda
la campaña como referencias adicionales de separación (sin inventar "casos" a
verificar a partir de ellos). Con el fix, la separación calculada por el
verificador coincide **exactamente** con la del runner en los 4 casos
señalados (930.0, 946.0, 930.0, 4114.0 s) — la discrepancia `separacion_s`
desaparece de los 29 casos, y se mantiene así tras las tres rondas de
repetición (fase 7, 8, 9).

### Recálculo global con todas las inyecciones conocidas (estado final, 49 eventos)

Se amplió el recálculo de solapamiento para incluir, además de los 29 casos
finales: los `a1` archivados de `case-2008`, `case-2009`, `case-2018`, los
reintentos parciales del lote `a2`, los reinicios de higiene de
`currencyservice`, el `rollout restart` de `paymentservice`, **y los
intentos descartados de las fases 7, 8 y 9** (incluidos los dos intentos
`inducido_por_falla` de `case-2018`/`case-2024`, §6k, y los dos intentos de
`case-2022`/`case-2026` repetidos en fase 9).

**Total: 49 eventos de perturbación considerados (registro fusionado con
la misma lógica de deduplicación que `Runner._recover_history`). 0 pares
con solapamiento de duración positiva** contra la ventana PRE/POST de
cualquiera de los 29 casos finales.

### Verificación específica: PRE del lote `a2` vs. rollout de `paymentservice`

Regla aplicada (misma que usa el runner para el calentamiento de pods
objetivo, 600 s + PRE + MARGEN = 1020 s), medida desde `paymentservice` Ready
(`2026-12-04T20:46:26Z`):

| Caso | Inicio de PRE | Margen desde el rollout | ¿Cumple ≥ 1020 s? |
|---|---|---:|---|
| case-2008 | 2026-12-04T22:09:38Z | 4992 s | Sí |
| case-2009 | 2026-12-04T21:14:19Z | 1673 s | Sí |
| case-2018 | 2026-12-04T21:37:26Z | 3060 s | Sí |
| case-2019 | 2026-12-04T21:52:06Z | 3940 s | Sí |

Los 4 casos del `a2` cumplen el margen con holgura (mínimo observado: 1673 s,
653 s por encima del mínimo exigido).

---

## 5. Corrección aplicada a (c) señal — primera ronda (verificador)

**Esto es una corrección del verificador para alinearlo con el preregistro,
no un cambio de criterio.** La regla preregistrada, literal
(`PREREGISTRO_recampana_29_v2.md:112`, TAREA §5.4 y §13): *"métrica fuera de
banda durante ≥3 pasos consecutivos de 15s (45s) dentro de los últimos
`pre_seconds`"* — es decir, falla solo si hay una **racha** de ≥3 puntos
consecutivos fuera de banda en **cualquier** tramo del PRE, no solo si el
último punto (o los últimos 3) están fuera.

El verificador anterior comprobaba únicamente si **alguno de los últimos 3
puntos** estaba fuera de banda, sin escanear el resto de la ventana. Esto
producía falsos positivos (1 punto aislado al final) y falsos negativos
(rachas reales de ≥3 puntos antes del final del PRE). **Fix aplicado:**
`max_consecutive_out_of_band()`, que escanea toda la serie PRE y busca la
racha más larga.

### Resultado de esta primera corrección: 8 `dudoso` reales

| Caso | Servicio/métrica con racha ≥3 | Lado | Magnitud (% del ancho de banda) | Racha máxima (puntos de 15s) |
|---|---|---|---:|---:|
| case-2007 | currencyservice/cpu | inferior | 5.2% | 5 |
| case-2007 | productcatalogservice/cpu | inferior | 4.1% | 3 |
| case-2008 | productcatalogservice/cpu | inferior | 8.9% | 4 |
| case-2018 | productcatalogservice/mem | superior | 40.7% | 3 |
| case-2019 | currencyservice/cpu | inferior | 1.5% | 3 |
| case-2019 | productcatalogservice/cpu | inferior | 12.6% | 3 |
| case-2022 | currencyservice/cpu | inferior | 8.4% | 4 |
| case-2024 | productcatalogservice/cpu | inferior | 15.1% | 3 |
| case-2025 | currencyservice/cpu | inferior | 6.3% | 3 |
| case-2026 | currencyservice/cpu | inferior | 2.5% | 3 |
| case-2026 | productcatalogservice/cpu | inferior | 7.2% | 3 |

En ninguno de los 8 casos la diferencia entre la primera y la segunda mitad
de PRE superó 1.2 desviaciones estándar — son rachas cortas (3–5 puntos =
45–75 s) dentro de una ventana de 300 s, no un cambio de régimen sostenido.

**Interpretación en el momento (ver también §8):** estas 8 rachas no
coincidían temporalmente con ninguna otra inyección conocida — no eran
contaminación cruzada, sino variabilidad real del propio servicio dentro de
su ventana PRE. Por eso se decidió **repetir los 8 casos con el runner
corregido** (fase 7, §6i) en vez de reclasificarlos o relajar la banda.

---

## 6. Correcciones aplicadas a (c) señal y (b) contaminación — segunda y
tercera ronda (runner), fases 7 y 8

Resumen; ver `PREREGISTRO_recampana_29_v2.md` §6i, §6j, §6k para el detalle
completo, código de referencia y tests.

### §6i (fase 7): el chequeo en vivo tampoco aplicaba la regla preregistrada

`ejecutor.signal_check.wait_for_steady_state` (usada por `Campaign._signal`)
aceptaba con 3 lecturas **en vivo** consecutivas dentro de banda, sin mirar
si hubo una racha real más temprano en los mismos 300 s de PRE que luego se
exportan. Se corrigió para que, antes de inyectar, consulte un *range
query* de los últimos `pre_seconds` (paso 15 s) y aplique la misma función
de rachas que el verificador; si hay racha ≥3, espera 60 s y reconsulta la
ventana desplazada, hasta agotar el presupuesto — si se agota, el caso
queda `dudoso` y la campaña se detiene y avisa (comportamiento ya exigido
por el preregistro, ahora correctamente implementado). Se repitieron los 8
`dudoso` de §5: 6/8 quedaron `limpio` sin incidentes.

### §6j (fase 8): el chequeo en vivo y el export pueden discrepar por
desalineación de rejilla, no por datos incompletos

Al repetir `case-2022`/`case-2026` con el runner ya corregido por §6i,
**volvieron a mostrar discrepancia**: el chequeo en vivo (ventana anclada 5 s
antes del `t_inject` real) dio `ok=True`, pero el verificador, sobre la
ventana exportada (anclada en el `t_inject` real), encontró una racha real
de 3–4 pasos. Diagnóstico contra Prometheus en vivo (no hipotético, ambas
consultas repetidas con los mismos parámetros exactos que se usaron en su
momento): el desplazamiento de 5 s cambia la rejilla de muestreo de 15 s,
que cae en instantes reales distintos; en ese desplazamiento, la rejilla del
export "atina" a una racha corta de ruido de alta frecuencia que la rejilla
en vivo no muestreó. **100% explicado por el desplazamiento de rejilla, 0%
por `rate[1m]` incompleto** (la reconsulta retrospectiva de la ventana en
vivo reproduce exactamente los mismos valores que el log registró en su
momento).

**Corrección:** el chequeo que decide `limpieza.c_senal` pasa a hacerse
**sobre el `metrics.json` ya exportado** (comparte la función de rachas con
el verificador), después de cada export exitoso. Si falla, se descarta el
export, se restaura, se espera el piso de separación completo y se repite
el mismo caso (máximo 2 reintentos); si el tercer intento también falla por
señal, se excluye el caso, se registra y **la campaña se detiene** — no se
relajó la banda en ningún momento. El chequeo en vivo (`_signal`, §6i) se
mantiene como filtro previo a inyectar, pero deja de ser la fuente de
`c_senal` en `limpieza.json`.

Se repitieron `case-2022`/`case-2026` (fase 9) con esta corrección: **ambos
`limpio`** en el primer intento, sin necesidad de reintento.

### §6k (fase 8): reinicio del pod inyectado durante una falla `loss` —
efecto de la falla, no contaminación

Al repetir `case-2018`/`case-2024` (fase 7), su primer intento salió
contaminado por "(b) pod inyectado se reinició inesperadamente". Investigado
a fondo (evidencia en §8) antes de tocar la regla: se confirmó que es un
efecto reproducible de la falla `loss` (pérdida de paquetes del 25% rompe el
*liveness probe* del propio servicio, con el texto literal `Liveness probe
failed: timeout: failed to connect service "..." within 1s: context deadline
exceeded` en los eventos de Kubernetes, en los 5 antecedentes históricos
encontrados). **No aplica a `delay`**: de 8 intentos `delay` en el registro,
ninguno escaló a un reinicio real (solo fallos de *readiness probe*
puntuales que nunca reiniciaron el contenedor).

**Regla aplicada:** un reinicio del pod inyectado cuenta como
`inducido_por_falla` (no contaminación) solo si se cumplen las tres
condiciones — (i) ocurre entre `t_inject` y `t_restaurado`; (ii) el motivo
no es `OOMKilled`; (iii) ningún otro pod se reinicia ni deja de estar Ready.
Cualquier reinicio fuera de ese intervalo, de otro pod, o por `OOMKilled`,
sigue siendo contaminación. Se marca con el campo
`reinicio_inducido_por_falla: true` en el registro privado para poder
estratificar B1/P1 más adelante. El reintento automático ya existente
(sin tocar su política) volvió a inyectar ambos casos limpiamente.

---

## 7. Desviaciones respecto del preregistro

Ver `PREREGISTRO_recampana_29_v2.md` §6a–§6k para el detalle completo y
evidencia de cada desviación. Resumen:

- **§6a–§6d:** desviaciones de las fases 3–5 (ya documentadas antes de esta
  sesión).
- **§6e:** corregido por §6i/§6j — el verificador y el runner en vivo tenían
  errores de implementación de la regla de rachas, no una ambigüedad del
  preregistro.
- **§6f:** `case-2019` excluido 3 veces en su intento original por un falso
  positivo de higiene (`PodNetworkChaos` huérfano de `checkoutservice`);
  resuelto en el lote `a2`.
- **§6g:** error operativo en el lote `a2` + bug real en `_restore`
  (lectura del pod del ReplicaSet anterior en `CrashLoopBackOff`) que causó
  2 fallos de restauración consecutivos en `case-2009`; corregido en el
  código (fase 6) y mediante una línea correctiva aditiva en el registro
  privado, con aprobación explícita del usuario.
- **§6h:** condición de memoria de `paymentservice` al 93.9% de su límite
  bloqueó la reanudación del lote `a2`; remedio aplicado: `rollout restart`
  con espera y reverificación antes de reanudar.
- **§6i:** corrección de implementación del chequeo de señal en vivo
  (`_signal`) para que aplique la regla de rachas preregistrada sobre un
  *range query*, no sobre 3 lecturas instantáneas seguidas.
- **§6j:** corrección de implementación: `limpieza.c_senal` se decide sobre
  el export ya escrito, no sobre el chequeo en vivo previo a inyectar, con
  reintento y detención de campaña si se agota.
- **§6k:** corrección de la regla (b) de contaminación para reclasificar
  como `inducido_por_falla` el reinicio del pod inyectado durante una falla
  `loss` cuando se cumplen tres condiciones verificables — no aplica a
  `delay`, no relaja ninguna otra condición de contaminación.

---

## 8. Auditoría de contaminación (actualizada tras fases 7–9)

Auditoría independiente (offline y contra Prometheus en vivo de solo
lectura, sin mutar el clúster) sobre los 29 casos finales:

| Chequeo | Fuente | Resultado |
|---|---|---|
| Flag `contaminado` del runner (intento final de cada caso) | `registro` privado | **29/29 `False`** en el intento que cuenta para cada caso |
| `ventana_limpia` del exportador | `manifest.json` de cada caso | **29/29 `True`** |
| Recálculo independiente con el historial COMPLETO (49 eventos: 29 finales + `a1` + reintentos + higiene + rollout de `paymentservice` + intentos descartados de fases 7–9) | esta auditoría (§4) | **0 pares con solapamiento de duración positiva** |
| Objetos Chaos residuales en el clúster | `kubectl get stresschaos,networkchaos,podchaos,iochaos -A` | `No resources found`, confirmado antes y después de las fases 7–9 |
| Reinicio del pod inyectado durante `loss` (5 antecedentes: `case-2018` x2, `case-2021` x1, `case-2024` x2) | `kube_pod_container_status_restarts_total`/`last_terminated_reason` de Prometheus (kube-state-metrics), consultado directamente, no solo inferido | Los 5 ocurren estrictamente entre `t_inject` y `t_restaurado`, motivo `Error` (nunca `OOMKilled`), ningún otro pod afectado — cumplen §6k, reclasificados `inducido_por_falla` |
| Texto literal de los eventos de reinicio | `k8s_state.json` de los exports afectados | `Liveness/Readiness probe failed: timeout: failed to connect service "<ip>:<puerto>" within 1s: context deadline exceeded` — confirma el mecanismo (pérdida de paquetes rompe el *health check* del propio servicio) |
| Plantilla de NetworkChaos (`loss`/`delay`) | `infra/smoke-loss-checkout.yaml`, `smoke-delay-checkout.yaml` | Sin `target`/`direction` que excluya el tráfico del *kubelet*: la pérdida/retardo alcanza cualquier paquete saliente del pod, incluida la respuesta al *probe* |
| `delay` como posible candidato a la misma excepción | inventario de 8 intentos `delay` en el registro | 0/8 escaló a reinicio real (solo *readiness probe* puntual) — **§6k no se extiende a `delay`** |
| Riesgo de pérdida de evidencia por Jaeger | `jaeger_memory_ratio` en el registro | 0.22–0.26 en toda la campaña, lejos del límite |
| Memoria de `paymentservice` (distractor de fondo) | §9 de este informe | Máximo 60.4% dentro de ventana (`case-2029`); el 93.9% que motivó el remedio de §6h fue fuera de ventana |

**Conclusión de la auditoría: no se encontró evidencia de contaminación
cruzada, residual ni de fondo en ninguno de los 29 casos finales.** Las
rachas de (c) nunca coincidieron temporalmente con otra inyección conocida;
los 5 reinicios de (b) durante `loss` son un efecto reproducible y acotado
de la propia falla, no contaminación entre casos, y quedan correctamente
marcados como tales.

---

## 9. Memoria de `paymentservice` como distractor de fondo

`paymentservice` no es objetivo de ningún caso de esta campaña; su memoria
crece de forma continua en segundo plano y se declaró como **distractor de
fondo fijo** en el preregistro. Máximo observado dentro de la ventana de un
caso: **60.4% del límite de 640Mi (`case-2029`)**. El pico de 93.9% que
motivó el remedio de §6h (y el posterior `rollout restart`) ocurrió **fuera
de ventana**, en el hueco entre el cierre de `case-2029` y la verificación
de condiciones para el lote `a2`.

---

## 10. Limitaciones residuales declaradas

- **Estado acumulado del clúster:** la campaña corrió sobre un clúster en
  pie desde una reconstrucción previa, con higienes puntuales y un `rollout
  restart` de `paymentservice`, no un reinicio completo entre casos. No se
  puede garantizar un estado "virgen" caso a caso, solo la ausencia de
  solapamiento temporal y contaminación detectable (§8).
- **Orden fijo de ejecución:** los 29 casos se ejecutaron en el orden del
  `plan.json`, no aleatorizado; cualquier efecto de orden queda confundido
  con el identificador del caso.
- **Límites de la banda de línea base y su interacción con `rate[1m]`:**
  - La banda de cada métrica se calcula sobre **45 muestras** de línea base
    por servicio/métrica (línea base tomada con el clúster sin fallas
    durante ≥30 min, paso 15 s), ampliadas ±10% sobre el percentil
    [p0.5, p99.5]. Una muestra de 45 puntos acota la precisión con la que se
    estima el borde real de la distribución, especialmente en sus colas.
  - La ampliación del 10% es **relativa al valor de cada borde** (percentil
    bajo/alto), no un margen absoluto: para métricas con un borde cercano a
    cero (p.ej. CPU en reposo), una ampliación relativa pequeña en términos
    absolutos deja una banda más estrecha en proporción al ruido real de la
    métrica que para métricas con un borde más alto.
  - Las consultas usan `rate(container_cpu_usage_seconds_total[1m])` con
    paso de 15 s: la ventana de 1 minuto de `rate` se solapa entre muestras
    consecutivas (cada punto comparte ~45 de sus 60 segundos de ventana con
    el punto siguiente), por lo que los puntos **no son independientes**
    entre sí. Esto hace que una racha de 3 puntos consecutivos fuera de
    banda (45 s) sea más fácil de alcanzar por una sola fluctuación corta
    sostenida de ~1 minuto que si cada punto fuera una medición
    independiente — es decir, el tamaño de racha exigido por el preregistro
    (§4) interactúa con la autocorrelación introducida por `rate[1m]` con
    paso de 15 s. Esto es solo una explicación de por qué las rachas de 3–5
    puntos observadas en §5 son plausibles como ruido real de corta
    duración; **no se usa para reclasificar ningún caso** — los 29 casos ya
    pasan la regla preregistrada tal como está escrita.
- **Ruido del entorno Docker Desktop:** el clúster corre sobre Docker
  Desktop en una máquina de desarrollo, no un entorno de laboratorio
  aislado; no se descarta ruido adicional de recursos del host no capturado
  por las métricas de Kubernetes/Prometheus.

---

## 11. Comparación con la campaña original (§10.4 de la TAREA)

Fuente (solo lectura): `agentes_v2_luna/agentesGPT/docs/AUDITORIA_PRECONGELAMIENTO.md:51-58`.
De los 29 casos originales, **19 estaban contaminados** (PRE solapada con el
caso anterior) y 10 no:

| Solapamiento viejo | Casos | N |
|---|---|---:|
| 293–300 s de 300 (prácticamente toda la PRE contaminada) | 2002, 2004, 2006, 2011, 2013, 2016, 2019, 2022, 2024, 2026, 2028, 2029 | 12 |
| 167–180 s de 300 (más de la mitad de la PRE contaminada) | 2003, 2005, 2012, 2014, 2015, 2017, 2025 | 7 |
| 0 s (sin solapamiento) | 2001, 2007, 2008, 2009, 2010, 2018, 2020, 2021, 2023, 2027 | 10 |

**Solapamiento nuevo: 0 s en los 29 casos** (confirmado de forma
independiente en §4 y §8, con el historial completo de 49 eventos de
perturbación, incluidas las tres rondas de repetición). La corrección
temporal del ejecutor (separación mínima de 420 s medida contra el evento
perturbador más reciente, §4) elimina por completo el problema que motivó
la recampaña.

---

## 12. Confirmación de (b): la falla se manifiesta en POST (§10.2 de la TAREA)

Para cada caso, evidencia directa de que la falla inyectada es observable en
POST (no solo que se inyectó):

- **`cpu`** (`case-2001,2003,2005,2006,2012,2017`): CPU del servicio objetivo
  sube de <0.03 núcleos en PRE a ~0.20 núcleos en POST en los 6 casos.
- **`memory`** (`case-2007,2008,2010,2015`): memoria del servicio objetivo
  sube de 10–20 MB en PRE a 77–86 MB en POST en los 4 casos.
- **`oom`** (`case-2002,2004,2016`): evento `OOMKilled` (exit_code 137) del
  pod del servicio objetivo dentro de la ventana, en los 3 casos.
- **`crashloop`** (`case-2009,2011,2013,2014`): evento `CrashLoopBackOff` del
  pod del servicio objetivo dentro de la ventana, en los 4 casos.
- **`loss`/`delay`** (`case-2018,2019,2020,2021,2022,2023,2024,2025,2026,2027,2028,2029`,
  12 casos): latencia p90 de las llamadas al servicio objetivo (trazas,
  `traces_agg.json`) sube de 1.2–38 ms en PRE a 216–5406 ms en POST — salto de
  uno a tres órdenes de magnitud, consistente en los 12 casos. Confirmado de
  nuevo para `case-2022` (3.2 ms → 216–548 ms) y `case-2026` (1.2–3.2 ms →
  400–590 ms) tras su repetición en fase 9.

**Confirmado: 29/29 casos manifiestan la falla en POST.** Ninguno se
reemplazó ni se ocultó.

---

## 13. Cierre y hashes de la entrega

Los 4 criterios de §10.2 de la TAREA se cumplen: **29/29 `limpio`, 0
discrepancias, 0 solapamiento (nuevo y viejo verificado), manifestación en
POST confirmada en los 29**. No se tocó `fixtures_reales/`,
`CONGELAMIENTO_*`, `approval_scope` ni `campaign_enabled` — fuera de alcance
de Hermes según §12 de `TAREA_recampana_29_sin_solapamiento_v0.md`; su
recálculo y la reevaluación B1/P1 quedan a decisión del usuario.

Hashes sha256 de los documentos de verificación de esta entrega (contenido
literal, recalculados contra el estado final de los 29 casos):

| Archivo | sha256 |
|---|---|
| `C:/rca_runs/verificacion_final_29_v5/informe_limpieza_v2.json` | `d0ca7e481ad84517922360ed310832b0f1661375bedb66b3dbd536a6aaf81a30` |
| `C:/rca_runs/verificacion_final_29_v5/informe_limpieza_v2.md` | `207dab28ed0d6d05bbc0e10b19b9e2324d70814fddd09fff096685d5bc67dc5a` |

(El hash de este mismo `INFORME_CAMPANA_propios_v2.md` depende de su
contenido final; recalcúlese con `sha256sum` después de cualquier edición
posterior.)
