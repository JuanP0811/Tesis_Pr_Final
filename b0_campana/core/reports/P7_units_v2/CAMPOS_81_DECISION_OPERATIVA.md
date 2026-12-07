# Decisión operativa para los 81 campos

Propuesta consultiva para P7.2. `unknown` no se convierte en una unidad física; `native` es una escala propia del campo y captura.

| Modalidad | Campo exacto | Estado físico | Unidad física verificada | Candidata | Representación operativa |
|---|---|---|---|---|---|
| logs | `timestamp` | proposed | unknown | s | s |
| metrics | `adservice_cpu` | unknown | unknown | — | source_scoped_native_numeric |
| metrics | `adservice_diskio` | unknown | unknown | — | source_scoped_native_numeric |
| metrics | `adservice_error` | unknown | unknown | — | source_scoped_native_numeric |
| metrics | `adservice_latency-50` | proposed | unknown | s | source_scoped_native_numeric |
| metrics | `adservice_latency-90` | proposed | unknown | s | source_scoped_native_numeric |
| metrics | `adservice_mem` | proposed | unknown | By | source_scoped_native_numeric |
| metrics | `adservice_socket` | proposed | unknown | {socket} | source_scoped_native_numeric |
| metrics | `adservice_workload` | unknown | unknown | — | source_scoped_native_numeric |
| metrics | `cartservice_cpu` | unknown | unknown | — | source_scoped_native_numeric |
| metrics | `cartservice_diskio` | unknown | unknown | — | source_scoped_native_numeric |
| metrics | `cartservice_latency-50` | proposed | unknown | s | source_scoped_native_numeric |
| metrics | `cartservice_latency-90` | proposed | unknown | s | source_scoped_native_numeric |
| metrics | `cartservice_mem` | proposed | unknown | By | source_scoped_native_numeric |
| metrics | `cartservice_socket` | proposed | unknown | {socket} | source_scoped_native_numeric |
| metrics | `cartservice_workload` | unknown | unknown | — | source_scoped_native_numeric |
| metrics | `checkoutservice_cpu` | unknown | unknown | — | source_scoped_native_numeric |
| metrics | `checkoutservice_latency-50` | proposed | unknown | s | source_scoped_native_numeric |
| metrics | `checkoutservice_latency-90` | proposed | unknown | s | source_scoped_native_numeric |
| metrics | `checkoutservice_mem` | proposed | unknown | By | source_scoped_native_numeric |
| metrics | `checkoutservice_socket` | proposed | unknown | {socket} | source_scoped_native_numeric |
| metrics | `checkoutservice_workload` | unknown | unknown | — | source_scoped_native_numeric |
| metrics | `currencyservice_cpu` | unknown | unknown | — | source_scoped_native_numeric |
| metrics | `currencyservice_error` | unknown | unknown | — | source_scoped_native_numeric |
| metrics | `currencyservice_latency-50` | proposed | unknown | s | source_scoped_native_numeric |
| metrics | `currencyservice_latency-90` | proposed | unknown | s | source_scoped_native_numeric |
| metrics | `currencyservice_mem` | proposed | unknown | By | source_scoped_native_numeric |
| metrics | `currencyservice_socket` | proposed | unknown | {socket} | source_scoped_native_numeric |
| metrics | `currencyservice_workload` | unknown | unknown | — | source_scoped_native_numeric |
| metrics | `emailservice_cpu` | unknown | unknown | — | source_scoped_native_numeric |
| metrics | `emailservice_diskio` | unknown | unknown | — | source_scoped_native_numeric |
| metrics | `emailservice_latency-50` | proposed | unknown | s | source_scoped_native_numeric |
| metrics | `emailservice_latency-90` | proposed | unknown | s | source_scoped_native_numeric |
| metrics | `emailservice_mem` | proposed | unknown | By | source_scoped_native_numeric |
| metrics | `emailservice_socket` | proposed | unknown | {socket} | source_scoped_native_numeric |
| metrics | `emailservice_workload` | unknown | unknown | — | source_scoped_native_numeric |
| metrics | `frontend-external_error` | unknown | unknown | — | source_scoped_native_numeric |
| metrics | `frontend-external_workload` | unknown | unknown | — | source_scoped_native_numeric |
| metrics | `frontend_cpu` | unknown | unknown | — | source_scoped_native_numeric |
| metrics | `frontend_error` | unknown | unknown | — | source_scoped_native_numeric |
| metrics | `frontend_latency-50` | proposed | unknown | s | source_scoped_native_numeric |
| metrics | `frontend_latency-90` | proposed | unknown | s | source_scoped_native_numeric |
| metrics | `frontend_mem` | proposed | unknown | By | source_scoped_native_numeric |
| metrics | `frontend_socket` | proposed | unknown | {socket} | source_scoped_native_numeric |
| metrics | `frontend_workload` | unknown | unknown | — | source_scoped_native_numeric |
| metrics | `paymentservice_cpu` | unknown | unknown | — | source_scoped_native_numeric |
| metrics | `paymentservice_latency-50` | proposed | unknown | s | source_scoped_native_numeric |
| metrics | `paymentservice_latency-90` | proposed | unknown | s | source_scoped_native_numeric |
| metrics | `paymentservice_mem` | proposed | unknown | By | source_scoped_native_numeric |
| metrics | `paymentservice_socket` | proposed | unknown | {socket} | source_scoped_native_numeric |
| metrics | `paymentservice_workload` | unknown | unknown | — | source_scoped_native_numeric |
| metrics | `productcatalogservice_cpu` | unknown | unknown | — | source_scoped_native_numeric |
| metrics | `productcatalogservice_error` | unknown | unknown | — | source_scoped_native_numeric |
| metrics | `productcatalogservice_latency-50` | proposed | unknown | s | source_scoped_native_numeric |
| metrics | `productcatalogservice_latency-90` | proposed | unknown | s | source_scoped_native_numeric |
| metrics | `productcatalogservice_mem` | proposed | unknown | By | source_scoped_native_numeric |
| metrics | `productcatalogservice_socket` | proposed | unknown | {socket} | source_scoped_native_numeric |
| metrics | `productcatalogservice_workload` | unknown | unknown | — | source_scoped_native_numeric |
| metrics | `recommendationservice_cpu` | unknown | unknown | — | source_scoped_native_numeric |
| metrics | `recommendationservice_diskio` | unknown | unknown | — | source_scoped_native_numeric |
| metrics | `recommendationservice_latency-50` | proposed | unknown | s | source_scoped_native_numeric |
| metrics | `recommendationservice_latency-90` | proposed | unknown | s | source_scoped_native_numeric |
| metrics | `recommendationservice_mem` | proposed | unknown | By | source_scoped_native_numeric |
| metrics | `recommendationservice_socket` | proposed | unknown | {socket} | source_scoped_native_numeric |
| metrics | `recommendationservice_workload` | unknown | unknown | — | source_scoped_native_numeric |
| metrics | `redis_cpu` | unknown | unknown | — | source_scoped_native_numeric |
| metrics | `redis_diskio` | unknown | unknown | — | source_scoped_native_numeric |
| metrics | `redis_mem` | proposed | unknown | By | source_scoped_native_numeric |
| metrics | `redis_socket` | proposed | unknown | {socket} | source_scoped_native_numeric |
| metrics | `shippingservice_cpu` | unknown | unknown | — | source_scoped_native_numeric |
| metrics | `shippingservice_latency-50` | proposed | unknown | s | source_scoped_native_numeric |
| metrics | `shippingservice_latency-90` | proposed | unknown | s | source_scoped_native_numeric |
| metrics | `shippingservice_mem` | proposed | unknown | By | source_scoped_native_numeric |
| metrics | `shippingservice_socket` | proposed | unknown | {socket} | source_scoped_native_numeric |
| metrics | `shippingservice_workload` | unknown | unknown | — | source_scoped_native_numeric |
| metrics | `time` | confirmed | s | s | s |
| traces | `duration` | proposed | unknown | us | source_scoped_native_numeric |
| traces | `startTime` | proposed | unknown | us | us |
| traces | `startTimeMillis` | proposed | unknown | ms | native_unresolved |
| traces | `statusCode` | not_applicable | no aplica | — | category_code |
| traces | `time` | unknown | unknown | — | literal_text |

Los timestamps primarios mantienen la unidad del contrato actual. Solo `metrics.time` tiene corroboración directa de unidad del dataset. Los identificadores nativos específicos de cada aparición, operaciones y evidencia están en `operational_units.v2.json`.
