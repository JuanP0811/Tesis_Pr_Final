# Auditoría de `C:\rca_runs\export_propios_v4` (29 casos)

Fecha: 2026-12-05. Auditoría **ciega**: no se abrió la verdad de los casos (`privado_propios_v2` ni los informes de
campaña). Scripts y salidas en esta carpeta.

## Veredicto
**Los datos están completos e íntegros, y B1 y P1 reciben exactamente las mismas fuentes. Sirven para compararlos,
con las reservas R1–R6.** Falta comprobar que cada falla inyectada deja señal observable: eso requiere la verdad.

## Comprobaciones superadas
| Comprobación | Resultado |
|---|---|
| Hashes y tamaños de los manifiestos | 29/29 correctos |
| Cambios respecto de v2 | solo `logs.jsonl`, `manifest.json`, `metrics.json.log_volume` y `missing_signals.json` (28) |
| Logs contra Loki (caso × 10 servicios × 2 fases) | 580 celdas, 0 discrepancias; el defecto de v3 está corregido |
| `log_volume` y fase de cada línea | coherentes |
| Líneas por caso | 10 155 a 15 727 (mediana 14 870; casos antiguos 14 987) |
| Métricas (CPU, memoria, reinicios, ready) | 290/290 pares caso-servicio con PRE y POST |
| Trazas | 29/29 disponibles, no parciales, sin truncado ni reinicio de Jaeger |
| Ventanas | 300 s + 300 s; sin solapes; hueco mínimo entre casos 200 s |
| `ventana_limpia` | 29/29, calculada con los intervalos de las inyecciones anteriores (incluye intentos descartados) |
| Salud en PRE | ningún `container_ready=0`; latencia y errores de trazas sin atípicos; solo la memoria de R5 |
| Vista del agente (cargador de P1v4, copia temporal) | 29/29 cargan; ninguna mención de Chaos Mesh ni de inyección; los objetos `*Chaos` se filtran |

## Reservas
Afectan por igual a B1 y a P1, pero influyen en qué se está midiendo.

- **R1. Atajo por despliegue (7 casos: 2002, 2004, 2009, 2011, 2013, 2014, 2016).** Hay un único servicio con pod
  nuevo, eventos de rollout, reinicios y dos pods en las métricas. Es observable legítimamente en un incidente
  real, pero señala con mucha fuerza un servicio. Conviene reportar estos casos como estrato aparte.
  - En 2002, 2004, 2009, 2013 y 2016 el borrado del pod anterior cae 1 a 6 s **antes** de `t_inject`, así que aparece
    como PRE.
  - En 2004 y 2009 el evento agregado `ScalingReplicaSet` arrastra apariciones anteriores a la ventana.
- **R2. Historia en eventos (7 casos con `Unhealthy`: 2018, 2019, 2021, 2022, 2023, 2028, 2029).** El evento agregado
  empieza entre 10 min y 21 h antes del PRE: acumula fallos de readiness anteriores a la ventana sobre el mismo pod.
  Puede ayudar o distraer; sin la verdad no se puede saber cuál.
- **R3. Reinicio antiguo (8 casos: 2007, 2008, 2018, 2019, 2022, 2024, 2025, 2026).** Un mismo servicio arrastra
  `restart_count=1` ocurrido antes de la ventana (entre 1 y 13 h). Es constante en la ventana: distractor menor.
- **R4. Cobertura por fuente.** `adservice`, `cartservice` y `shippingservice` no emiten trazas;
  `productcatalogservice` casi no escribe logs (57/58 fases en cero; antes 56/58). Las métricas no incluyen red,
  latencia ni errores: una falla de red solo puede verse en trazas, logs o eventos.
- **R5. Memoria de `paymentservice`.** Crece a lo largo de la campaña (45 a 536 MB; límite 640 MB). En 2022 y 2026
  duplica la mediana. PRE y POST son iguales dentro de cada caso.
- **R6. Condiciones distintas de las campañas anteriores.** Exportador 0.3.0, pila reinstalada y logs recuperados
  después desde Loki (declarado en `manifest.logs_recuperados`). No comparar cifras directamente con los 29 antiguos.

## Pendiente antes de lanzar
1. p1-0.3.2 y P1v4 rechazan el exportador 0.3.0 (`agent_runtime/case_source.py:63`). Requiere autorización.
2. Comprobar con la verdad (requiere autorización): señal observable de cada falla en al menos una fuente, y si los
   eventos de R2 apuntan al servicio correcto o a otro.
3. Declarar R1–R6 en el preregistro.
