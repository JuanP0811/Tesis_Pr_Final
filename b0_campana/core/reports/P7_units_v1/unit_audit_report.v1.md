# P7 — Auditoría de unidades RE2-OB, v1.0.0

Fecha de consulta: **2026-10-25 UTC**.

**Resultado: `UNIT_AUDIT_COMPLETE_WITH_UNRESOLVED_PROVENANCE`.**

La evidencia consultada confirma directamente **segundos Unix para `metrics.time`**.
Las convenciones de Jaeger respaldan **microsegundos para `startTime` y `duration`**
y **milisegundos para `startTimeMillis`**, pero no se localizó el exportador
ES→CSV de RE2-OB que cierre la correspondencia. Por eso esas unidades son
**propuestas**, no confirmaciones físicas nuevas del dataset.

Para las métricas abreviadas falta la consulta/exportación exacta de RE2-OB.
La unidad del instrumento original y la del campo exportado se registran por
separado. **Ninguna propuesta habilita una transformación.**

## 1. Entregables y alcance

- `units_registry.v1.json`: registro consultivo por campo, con procedencia,
  declaración contractual actual, unidad verificada/propuesta, candidatos,
  condición de conversión y vínculo pendiente.
- `units_registry.v1.csv`: vista tabular para revisión.
- `units_registry.v1.schema.json`: esquema propio del registro consultivo.
- `evidence.json`: **23 extractos**, con líneas y SHA-256 del snapshot.
- `source_index.json`, `sources/`: **22 fuentes conservadas**, URLs/revisiones,
  fechas de recuperación remota y hashes. Incluye cuatro fuentes técnicas locales.
- `registry_validation.json`: validación de cobertura, referencias y estructura.
- `protected_before.json`, `verification.json`: inventario anterior y comprobación
  de preservación de archivos existentes.
- `artifact_inventory.json`: hashes de los entregables de esta auditoría.

Se cubren **81 campos únicos y 313 apariciones campo/bundle** en los descriptores
de los **cuatro bundles neutrales publicados**: campos numéricos y el campo textual
auxiliar `traces.time`. Se excluyen identificadores, mensajes y demás columnas de
texto sin unidad física. Esto no es una validación de los 90 casos de RE2-OB.

Estados: **1 confirmado, 46 propuestos, 34 unknown**. Un campo `proposed` conserva
`verified_unit: unknown`; `proposed_unit` no es una autorización de uso físico.

## 2. Resultados por campo/familia

| Campo o familia | Cantidad única | Unidad propuesta / candidatos | Estado RE2-OB | Respaldo principal y vínculo pendiente |
|---|---:|---|---|---|
| Metrics `time` | 1 | segundos Unix (`s`) | **confirmed** | Dataset card lo declara explícitamente; lector oficial también. E01–E04. |
| Logs `timestamp` | 1 | segundos Unix (`s`) | proposed | Los cuatro manifests lo declaran. No se encontró conversión Vector/Loki/ES→CSV. E03, E21. |
| Traces `startTime` | 1 | microsegundos Unix (`us`) | proposed | Manifest local + Jaeger JSON/ES y consumidor compatibles; falta exportador RCAEval. E10–E12, E16, E21. |
| Traces `startTimeMillis` | 1 | milisegundos Unix (`ms`) | proposed | Jaeger ES calcula `epoch_us / 1000`; no demuestra su conservación en el CSV. E11–E12. |
| Traces `duration` | 1 | microsegundos (`us`) | proposed | Jaeger lo documenta y convierte explícitamente; consumidor divide por 1000. Falta exportación RE2-OB. E10–E16. |
| Traces `time` | 1 | unknown | **unknown** | Auxiliar textual; formato, zona y relación con `startTime` no establecidos. E03. |
| `*_cpu` | 11 | CPU-segundos acumulados, cores o porcentaje | **unknown** | cAdvisor documenta contador CPU-segundos; falta rate/irate, escalado y denominador del colector. E05, E21. |
| `*_mem` | 11 | bytes (`By`) | proposed | cAdvisor usa bytes y `convert_mem_mb` divide por 1e6. Falta variante y consulta exactas. E06, E13–E14. |
| `*_latency-50`, `*_latency-90` | 20 | segundos propuestos; ms sigue siendo alternativa | proposed | Istio nativo en ms; división /1000 confirmada por autor solo para RE2-TT p90. No extrapolada a OB. E09, E22. |
| `*_workload` | 11 | solicitudes o solicitudes/s | **unknown** | Istio cuenta requests; falta distinguir counter/increase/rate y ventana. E09. |
| `*_error` | 5 | errores, errores/s, fracción o porcentaje | **unknown** | Faltan consulta, filtro, denominador, ventana y factor porcentual. E09. |
| `*_socket` | 11 | número de sockets (`{socket}`) | proposed | `container_sockets` es un gauge de sockets abiertos; falta mapeo y agregación RE2-OB. E08. |
| `*_diskio` | 5 | bytes, bytes/s, operaciones, operaciones/s, tiempo o razón | **unknown** | cAdvisor publica varias magnitudes DiskIO; sufijo abreviado insuficiente. E07. |
| Traces `statusCode` | 1 | sin unidad física establecida | **unknown** | Código discreto; no se determinó protocolo ni codificación. No se interpreta como HTTP/gRPC por su valor. |

La clasificación por sufijo sirve para **organizar campos**, no constituye evidencia
de sus unidades. Los nombres exactos y bundles donde aparecen están en el registro.

### Declaración contractual frente a confirmación externa

Los manifests existentes declaran `s` para timestamps Metrics/Logs y `us` para
`traces.startTime`; el resto de magnitudes numéricas conserva `unknown`.
El registro copia esas declaraciones a `observed_in[].contract_unit` y registra la
corroboración externa por separado. No convierte una declaración local en prueba
independiente del colector, ni indica que los timestamps existentes sean erróneos.

## 3. Cadena de procedencia revisada

### 3.1 Recolección original

El paper, sección 3.3, documenta Prometheus/cAdvisor/Istio para métricas;
Vector/Loki para logs almacenados en Elasticsearch; Jaeger para trazas enviadas a
Elasticsearch (E21). No publica allí consultas, escalas o versiones desplegadas.
Los ejemplos de tablas de la sección 3.4 no especifican unidades y no se usaron
sus magnitudes para inferirlas.

Documentación de referencia conservada: Prometheus **v2.48.0**, cAdvisor
**v0.47.2**, Jaeger **v1.50.0** e Istio rama **release-1.20**. Son versiones de
referencia, **no versiones históricas verificadas del despliegue**. La rama Istio
es mutable; su snapshot queda identificado por hash y fecha.

En particular, la API de consultas Prometheus devuelve timestamps en segundos,
pero eso no asigna segundos a toda columna numérica ni a todas sus APIs internas.

### 3.2 Aclaración del autor sobre latencia

La respuesta del mantenedor en
[issue #80, comentario 5870300859](https://github.com/phamquiluan/RCAEval/issues/80#issuecomment-5870300859)
documenta la consulta de **RE2-TT `ts-ui-dashboard_latency-90`**:

```promql
histogram_quantile(0.90,
  sum(rate(istio_request_duration_milliseconds_bucket{
    destination_workload_namespace="default"
  }[1m])) by (le, destination_workload)
) / 1000
```

Confirma segundos para ese campo TT y muestra por qué no debe asumirse que un
campo abreviado conserva los milisegundos nativos de Istio. No acredita la
consulta OB, ni p50, filtros, reporter o población OB. Tampoco se transfieren
cadencias de scrape o pasos de consulta TT a OB.

### 3.3 Conversión original→Parquet y lectores

Dataset card fijada a revisión
`afeacb11bcc94dadfd1c8f483ee4377b2b8b614e`:

- Declara explícitamente `metrics.time` como Unix seconds.
- Declara conversión original JSON/CSV→Parquet **value-for-value lossless**,
  verificada por el publicador, sin resampling, interpolación o forward-fill en
  reposo; unión de timestamps y nulos para muestras ausentes (E01).

Código RCAEval fijado al commit
`2fca61b9730a69c21ef72411844735634dbb010f`:

- `read_metrics` une timestamps, asigna valores sin escalado y declara segundos.
- Lectores Parquet son lecturas directas; lectores CSV de logs/traces no contienen
  conversión temporal o de duración (E02–E03).
- El lector no es el exportador: no basta para cerrar Jaeger→CSV o PromQL→campo.

No se localizó el colector/conversor completo en el árbol de ese commit, README,
README histórico y búsqueda de issues por `units`/`collection`. El árbol conservado
no estaba truncado; `repository_candidates.json` deja constancia del filtro por
nombres utilizado. Es una búsqueda acotada, no una afirmación de inexistencia.
No se revalidó la declaración lossless contra los originales ni se descargaron
casos para esta auditoría. Tampoco se demostró que la descarga local histórica
corresponda a la revisión Hugging Face consultada hoy.

### 3.4 Transformaciones posteriores del consumidor

`convert_mem_mb` divide `_mem` por **1e6** y lo etiqueta como MB (E13).
`preprocess` aplica esa conversión cuando `dataset` no es `None`, salvo la rama
`causalrca-sock-shop` (E14). Es evidencia de expectativa bytes→MB **decimal**,
no una transformación que deba ejecutarse sobre los bundles ni una prueba del
colector. No confundir MB con MiB, que usaría **1048576**.

El consumidor TraceRCA divide `duration` por 1000 y suma `startTime + duration`
(E15–E16). Su comentario segundos→microsegundos está desactivado. Se inspeccionó
como evidencia textual; no se ejecutó el método ni se usaron sus resultados.

### 3.5 Transformación local

- El extracto técnico del descargador usa `urlretrieve` y lee Parquet; no escala
  medidas (E23). El snapshot omite los literales de nombres de casos.
- `clean_table` conserva arrays, tipos, nombres y nulabilidad; elimina metadata.
  `write_source` compara fidelidad Arrow tras escribir (E17–E18). Se revisó el
  código; no se repitió la publicación ni se accedió a originales privados.
- El adapter crea `_time_ns` mediante factores declarados s/ms/us/ns y usa esa
  columna derivada para ventanas (E19–E20). No es descubrimiento de unidades.
- La identidad `field-<nombre>` de un campo unknown permite reconocer ese campo
  nativo; no permite comparar físicamente servicios/campos distintos ni equiparar
  ms, us, bytes o porcentajes.

## 4. Transformaciones registradas

Las expresiones constan por campo en `conditional_transformations`; todas tienen
`executed: false`, y el registro tiene `activated: false`.

| Si se confirma el valor nativo | Transformación dimensional |
|---|---|
| Epoch s/ms/us | A ns: multiplicar por 1e9 / 1e6 / 1e3, respectivamente; validar overflow. |
| Duración en us | A s: `/1e6`; a ms: `/1000`. |
| Memoria en bytes | A MB: `/1e6`; a MiB: `/1048576`. |
| CPU-segundos acumulados | `rate` produce CPU-segundos/segundo (cores); porcentaje requiere denominador explícito. |
| Contador de solicitudes | `rate` produce solicitudes/s; no volver a derivar una tasa existente. |
| Latencia nativa de Istio en ms sin escalado | `/1000` para segundos; identidad si el colector ya hizo esa división. |
| Fracción de errores con denominador conocido | `*100` para porcentaje. |
| Contador DiskIO de bytes | `rate` produce bytes/s solo con métrica y ventana verificadas. |

CPU `%` puede representar fracción de un core, de una cuota o de un nodo. Error
puede ser cuenta, tasa, razón o porcentaje. DiskIO puede medir operaciones o tiempo,
además de bytes. No hay conversión universal desde los sufijos actuales.

## 5. Procedimiento, preservación y límites de acceso

La auditoría leyó descriptores neutrales y código/documentación. No leyó valores
Parquet para estimar unidades ni abrió EGT, catálogos locales de casos, mappings
privados o resultados locales de evaluación ciega. Las comprobaciones de
preservación leen bytes únicamente para SHA-256.

**Registro de alcance de consultas:** una consulta general a los comentarios del
issue #80 devolvió también metadata de campañas/inyecciones de RE2-TT, ajena a la
consulta de unidades. Esa información no se usó para determinar unidades, no se
vinculó con los bundles y no se incorporó a los entregables. Se conservó únicamente
el comentario técnico de unidades recuperado por su ID. Por tanto, no se afirma
que todas las respuestas remotas carecieran de metadata experimental. Las fuentes
públicas de documentación pueden contener ejemplos genéricos de nombres de casos.

El inventario previo protege archivos existentes en `src`, `schemas`, `bundles`,
`design`, `reports` y `tools`, excluyendo esta nueva carpeta y `__pycache__`, más
el Schema raíz y el ZIP anterior. Se contrasta además con los **38 hashes
históricos protegidos** de P7.1-B. Las verificaciones y sus cantidades exactas están
en `verification.json`; la cobertura y hashes de evidencia en
`registry_validation.json`.

**Verificación ejecutada: PASS.** Los **94 archivos inventariados** conservaron
su SHA-256; los **38 hashes históricos** también coinciden. La validación del
registro pasó JSON Schema y comprobó exactamente **313/313 apariciones**, los
**23 extractos**, los **22 snapshots**, la consistencia JSON/CSV y la ausencia de
drift en las fuentes técnicas locales. No se ejecutaron conversiones físicas.

Los scripts de esta carpeta y `b0_baseline/tools/audit_units_v1.py` son utilidades
de documentación/auditoría. No son parte del runtime. Los outputs se crean con
modo exclusivo para impedir sobrescribir una auditoría anterior. Los scripts de
suplemento construyen el índice nuevo durante su preparación. Para repetir la
investigación debe crearse una versión nueva; no borrar ni sobreescribir v1.

`OS_ISOLATION_NOT_VERIFIED` se conserva: el entorno virtual no es aislamiento de
permisos. No se ejecutó diagnóstico, ranking ni clasificación causal.

## 6. Consecuencia para P7.2

La revisión de diseño puede usar la distinción entre **contrato declarado**,
**instrumento documentado** y **unidad RE2-OB confirmada**. Permanecen pendientes:

1. Consultas PromQL OB exactas y renombrado hacia cpu/mem/latency/workload/error/
   socket/diskio: métricas originales, rate/increase, ventanas, agregaciones,
   filtros, denominadores y escalados.
2. Exportación temporal de logs desde Vector/Loki/Elasticsearch.
3. Exportador Jaeger ES→traces.csv y tratamiento de `startTime`,
   `startTimeMillis`, `duration` y `time`.
4. Enlace documental entre esos exportadores y la conversión Parquet utilizada.

Hasta cerrar esos vínculos, las propuestas conservan unidad efectiva `unknown`
en este registro. Aclarar duración tampoco documentaría roles CLIENT/SERVER,
protocolo o semántica de status: no habilita por sí solo pairing o gaps reales.

El registro es un resultado de auditoría consultivo. Los bundles, manifests,
valores Parquet, Schema, reglas y outputs históricos conservan sus declaraciones
y contenido; su preservación se verifica por hashes.
