# Solicitud preparada para el mantenedor — procedencia de unidades RE2-OB

Este borrador está listo para copiar en un issue o correo. No se publicó ni envió.
Solicita contratos de instrumentación; no solicita etiquetas ni cronologías de
inyección de ningún caso.

## Subject

RE2-OB: exact metric queries and log/trace export unit contract

## Message

Hello,

We are documenting the units of the published **RE2-OB / Online Boutique**
telemetry before building a descriptive analysis pipeline. We have consulted the
dataset card, RCAEval readers/preprocessing code, the paper and the latency
clarification in issue #80. The latter documents a **RE2-TT** query, so we have
not assumed it applies to RE2-OB.

Could you share the collector/exporter code, a pinned commit, or the exact
collection contract for **RE2-OB** below?

| Exported field family | Details needed |
|---|---|
| `*_cpu` | Original metric and full PromQL, rate/irate window, scaling, aggregation and CPU denominator, if any. Are values CPU-seconds, cores, percent of one core, quota or node? |
| `*_mem` | usage/working-set/RSS metric, aggregation and any bytes→MB/MiB or ratio conversion before export. |
| `*_diskio` | Original read/write metric, unit (bytes/operations/time), aggregation and rate/increase/scaling. |
| `*_socket` | Whether this is `container_sockets`, with selectors, aggregation and any normalization. |
| `*_workload` | Counter/increase/rate, full query, evaluation window, reporter/filter and aggregation. |
| `*_error` | Full query, response-code/protocol selector, numerator/denominator, window and whether result is count, rate, fraction or percent. |
| `*_latency-50`, `*_latency-90` | Exact OB quantile queries, filters, aggregation, histogram unit and any `/1000` conversion. |
| Logs `timestamp` | Exporter code and exact epoch unit/format/timezone after Vector/Loki/Elasticsearch processing. |
| Traces `startTime`, `startTimeMillis`, `duration` | Jaeger/Elasticsearch→CSV exporter and whether native us/ms/us values are preserved or rescaled. |
| Traces `time` | String format, timezone and relationship to `startTime`; whether it should be used as the event timestamp. |
| Traces `statusCode` | Source tag/attribute, possible protocol-specific or mixed encodings, and handling of missing values. The code itself needs no physical unit. |

For the metric queries, please also specify the naming/alias transformation that
produces the short `{service}_{metric}` columns and whether different collection
versions used different definitions. For traces, please clarify whether span-kind
information was exported; we do not infer CLIENT/SERVER from operation names.

The Hugging Face card states that JSON/CSV→Parquet conversion is value-for-value
lossless. Is the conversion script or verification code available, and does it
apply unchanged to these RE2-OB fields? Which collector/exporter revision produced
the originals consumed by that conversion?

We only need generic collection definitions and unit/encoding metadata. Please
omit case names that encode root causes, injected-fault labels, per-case injection
timestamps and evaluation results. No case-level experiment mappings are needed.

Until this is resolved, our register preserves unknown physical units and uses
only same-capture, same-field descriptive comparisons in native numeric scale.

Thank you.

## Cómo incorporar una respuesta

1. Conservar URL, fecha, autor y revisión del código citado.
2. Comprobar que se refiere a RE2-OB y a la versión de recolección pertinente.
3. Vincular consulta → alias exportado → conversión Parquet → campo del descriptor.
4. Registrar unidad original, transformaciones, unidad exportada y alcance.
5. Publicar una nueva versión del registro; no modificar retrospectivamente v1/v2.
