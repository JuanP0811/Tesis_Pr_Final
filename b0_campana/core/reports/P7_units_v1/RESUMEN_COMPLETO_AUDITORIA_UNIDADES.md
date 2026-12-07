# Memoria completa de la auditoría de unidades de RCAEval RE2-OB

**Auditoría:** P7 — unidades, versión 1.0.0.  
**Fecha de investigación:** 25 de octubre de 2026, UTC.  
**Carpeta de resultados:** `b0_baseline/reports/P7_units_v1/`.  
**Resultado:** `UNIT_AUDIT_COMPLETE_WITH_UNRESOLVED_PROVENANCE`.

## 1. Resumen ejecutivo

Se investigaron las unidades físicas y temporales de RE2-OB antes del diseño de
P7.2. Para ello se contrastaron documentación oficial, código de lectura y
preprocesamiento de RCAEval, contratos de instrumentación y código técnico local.
Se creó un registro consultivo por campo con evidencia y transformaciones
condicionales, y se verificó la preservación de los artefactos existentes.

La auditoría cubrió **cuatro bundles neutrales**, con **81 campos únicos** y
**313 apariciones campo/bundle**. Sus resultados son:

| Estado | Campos únicos | Significado |
|---|---:|---|
| `confirmed` | 1 | Unidad documentada directamente para el campo del dataset. |
| `proposed` | 46 | Unidad candidata respaldada, con un vínculo de procedencia pendiente. |
| `unknown` | 34 | Evidencia insuficiente o varias magnitudes posibles. |
| **Total** | **81** | Campos cubiertos por el registro. |

**Conclusión principal:** `metrics.time` está documentado en **segundos Unix**.
Jaeger respalda microsegundos para `startTime` y `duration`, y milisegundos para
`startTimeMillis`; falta localizar el exportador de RE2-OB que confirme que esos
campos conservan dichas unidades. Las métricas abreviadas requieren sus consultas
PromQL y transformaciones exactas para cerrar la procedencia.

La validación documental y de integridad terminó en **PASS**. Las unidades
propuestas conservan `verified_unit: unknown` y ninguna conversión se activó.

## 2. Objetivo y criterios utilizados

Se buscó establecer, para cada campo relevante:

1. Su unidad documentada o propuesta.
2. La fuente que respalda esa interpretación.
3. Las transformaciones realizadas o esperadas en la cadena de datos.
4. La conversión dimensional aplicable, únicamente si se confirma su condición.
5. El estado de confirmación y la información que falta.

Se distinguieron cinco niveles de procedencia:

- **Instrumento original:** qué mide cAdvisor, Istio, Prometheus o Jaeger.
- **Consulta y exportación:** qué agrega, deriva o escala el colector.
- **Campo RE2-OB:** cómo se corresponde el resultado con el nombre abreviado.
- **Conversión de formato:** qué sucede al pasar de JSON/CSV a Parquet.
- **Tratamiento local:** qué hacen la neutralización, los descriptores y el adapter.

El nombre de una columna, su rango numérico o la unidad del instrumento por sí
solos no se consideraron prueba suficiente de la unidad del campo exportado.

## 3. Trabajo realizado, paso a paso

### 3.1 Revisión del alcance local

- Se utilizó el inventario público de publicación de P7.1-A para identificar los
  cuatro bundles neutrales autorizados.
- Se revisaron sus manifests: columnas, tipos, unidades declaradas y mapeos.
- Se limitaron los campos del registro a las columnas numéricas y al auxiliar
  textual `traces.time`, cuya representación temporal también necesitaba aclararse.
- Se excluyeron del registro de unidades los identificadores, mensajes y demás
  columnas de texto sin magnitud física.
- Se revisó la línea base de P7.1-B con sus 38 hashes históricos protegidos.

La cobertura corresponde a esos cuatro bundles; no equivale a comprobar todos los
90 casos publicados de RE2-OB.

### 3.2 Inventario de preservación

Se construyó `protected_before.json` antes de producir los resultados del registro.
El inventario contiene hashes SHA-256 de archivos en `src`, `schemas`, `bundles`,
`design`, `reports` y `tools`, excluyendo esta nueva carpeta y `__pycache__`, además
del Schema raíz y el ZIP previo. El inventario incluye la utilidad inicial de
auditoría, ya creada al momento de capturarlo.

Se registraron **94 archivos**, y se mantuvo aparte el contraste contra los
**38 hashes históricos** de P7.1-B.

### 3.3 Recuperación de fuentes oficiales

Se recuperaron documentos y archivos de código completos para superar el
truncamiento de las consultas web. Se conservaron snapshots, hashes y, para las
fuentes remotas, fecha de consulta y URL.

Las fuentes principales fueron:

| Fuente | Revisión o versión | Uso en la auditoría |
|---|---|---|
| RCAEval: README, lectores y código técnico | Commit `2fca61b9730a69c21ef72411844735634dbb010f` | Layout, lectura, memoria y convenciones de duración. |
| Dataset card de Hugging Face | Revisión `afeacb11bcc94dadfd1c8f483ee4377b2b8b614e` | Unidad de `metrics.time` y declaración de conversión sin pérdida. |
| Paper RCAEval | arXiv `2412.17015v4` | Procedencia de las modalidades y proceso de recolección. |
| API de Prometheus | `v2.48.0` | Unidad de timestamps de salida de la API HTTP. |
| Métricas de cAdvisor | `v0.47.2` | Magnitudes originales de CPU, memoria, sockets y DiskIO. |
| Métricas de Istio | Rama `release-1.20` | Contadores de solicitudes y duración nativa. |
| Modelo y conversión de Jaeger | `v1.50.0` | Unidades explícitas de timestamps y duración. |
| Aclaración del mantenedor, issue #80 | Comentario `5870300859` | Consulta y escalado de latencia de RE2-TT. |

Las versiones de los instrumentos se usaron como referencias documentales; no se
demostró que fueran las versiones históricas desplegadas para recolectar RE2-OB.
La rama de documentación de Istio es mutable y quedó respaldada por su snapshot.

El índice final contiene **22 fuentes**, incluidas **cuatro fuentes técnicas
locales**. De ellas se seleccionaron **23 extractos** con líneas y hash de respaldo.

### 3.4 Búsqueda del colector y del conversor

Se consultó el árbol completo, no truncado, del commit RCAEval fijado; se buscaron
nombres relacionados con recolección, conversión, datos y documentación. También
se revisaron el README, documentación histórica y búsquedas de issues por
`units` y `collection`.

No se localizó el colector/conversor completo que permita reconstruir:

- Consulta PromQL exacta → campo abreviado RE2-OB.
- Exportación de logs → `logs.timestamp`.
- Jaeger/Elasticsearch → `traces.csv`.

`repository_candidates.json` conserva el resultado del filtro por nombres. Esta
es una búsqueda acotada, no una demostración de que el código no exista.

La primera URL probada para las funciones temporales de Jaeger devolvió HTTP 404.
Se corrigió hacia `model/time.go`; el intento fallido quedó registrado en
`source_index.json`, junto con la fuente recuperada correctamente.

### 3.5 Inspección del código técnico local

Se revisaron los siguientes comportamientos:

- **Descargador:** usa `urlretrieve` y lectura Parquet, sin escalado de medidas.
  El snapshot final conserva únicamente el extracto técnico y omite literales de
  nombres de casos.
- **`bundle_support.clean_table`:** conserva arrays, nombres, tipos y nulabilidad;
  elimina metadata de esquema/campos.
- **`write_source`:** escribe Parquet y comprueba igualdad Arrow con las condiciones
  de metadata correspondientes.
- **Adapter tabular:** crea `_time_ns` como columna derivada según la unidad
  declarada en el descriptor.
- **Ingestión:** contiene factores s/ms/us/ns → ns y validación de timestamps.

Se inspeccionó el código; no se repitió la publicación ni se cotejaron los bundles
contra originales privados. La revisión no acredita una comparación nueva con los
JSON/CSV originales.

### 3.6 Construcción del registro

Se generaron:

- Registro JSON completo por campo.
- Vista CSV para revisión.
- JSON Schema propio del registro consultivo.
- Catálogo de evidencia con extractos, líneas, alcance y hashes.
- Resumen agregado por estado y familia.

Cada entrada conserva la unidad contractual actual por aparición, la unidad
verificada, la propuesta, las alternativas, los vínculos pendientes y las
transformaciones condicionales. Todas las transformaciones tienen
`executed: false`; el registro tiene `activated: false`.

## 4. Resultados detallados por modalidad y familia

| Campo o familia | Campos únicos | Unidad propuesta o alternativas | Estado | Resultado y fundamento |
|---|---:|---|---|---|
| Metrics `time` | 1 | Segundos Unix (`s`) | **confirmed** | Dataset card y lector oficial lo declaran explícitamente; API Prometheus compatible. E01–E04. |
| Logs `timestamp` | 1 | Segundos Unix (`s`) | proposed | Los manifests lo declaran, pero falta la conversión de la cadena Vector/Loki/ES al campo exportado. E03, E21. |
| Traces `startTime` | 1 | Microsegundos Unix (`us`) | proposed | Jaeger JSON/ES y contrato local compatibles; falta el exportador de RCAEval. E10–E12, E16, E21. |
| Traces `startTimeMillis` | 1 | Milisegundos Unix (`ms`) | proposed | Jaeger ES calcula el campo a partir de microsegundos divididos entre 1000; falta confirmar su conservación. E11–E12. |
| Traces `duration` | 1 | Microsegundos (`us`) | proposed | Jaeger lo documenta y convierte explícitamente; consumidor RCAEval compatible. Falta el enlace de exportación. E10–E16. |
| Traces `time` | 1 | Desconocida | **unknown** | Campo auxiliar textual sin formato, zona horaria o relación con `startTime` establecidos. E03. |
| `*_cpu` | 11 | CPU-segundos acumulados, cores o porcentaje | **unknown** | Falta consulta, rate/irate, escalado, agregación y denominador. E05, E21. |
| `*_mem` | 11 | Bytes (`By`) | proposed | cAdvisor usa bytes y el preprocesador divide por 1e6; falta identificar variante y consulta exactas. E06, E13–E14. |
| `*_latency-50` y `*_latency-90` | 20 | Segundos propuestos; milisegundos como alternativa | proposed | Istio nativo usa ms; división por 1000 documentada solo para RE2-TT p90. E09, E22. |
| `*_workload` | 11 | Solicitudes o solicitudes/s | **unknown** | Falta distinguir contador, increase o rate, además de ventana y población. E09. |
| `*_error` | 5 | Errores, errores/s, fracción o porcentaje | **unknown** | Faltan filtro de errores, denominador, ventana y escalado. E09. |
| `*_socket` | 11 | Número de sockets (`{socket}`) | proposed | `container_sockets` cuenta sockets abiertos; falta mapeo y agregación RE2-OB. E08. |
| `*_diskio` | 5 | Bytes, bytes/s, operaciones, operaciones/s, tiempo o razón | **unknown** | cAdvisor expone varias magnitudes DiskIO; no se identificó la consulta abreviada. E07. |
| Traces `statusCode` | 1 | Sin unidad física establecida | **unknown** | Código discreto; protocolo y codificación no documentados para interpretarlo. |

Los nombres exactos y sus apariciones se encuentran en
[`units_registry.v1.json`](units_registry.v1.json) y
[`units_registry.v1.csv`](units_registry.v1.csv).

### 4.1 Hallazgo sobre latencia: evitar una extrapolación incorrecta

El mantenedor documentó para RE2-TT la siguiente consulta:

```promql
histogram_quantile(0.90,
  sum(rate(istio_request_duration_milliseconds_bucket{
    destination_workload_namespace="default"
  }[1m])) by (le, destination_workload)
) / 1000
```

La división final convierte los milisegundos nativos en segundos. Esto confirma
segundos para el campo TT mencionado por el autor, pero no prueba las consultas
OB, sus percentiles, filtros, población o cadencia.

Fuente: [comentario técnico del mantenedor](https://github.com/phamquiluan/RCAEval/issues/80#issuecomment-5870300859).

### 4.2 Hallazgo sobre memoria: MB y MiB no son intercambiables

`convert_mem_mb` divide columnas `_mem` por **1e6** y denomina el resultado MB.
Eso respalda la expectativa de entrada en bytes del consumidor, con salida en
megabytes decimales. No respalda MiB, cuyo divisor es **1048576**, ni demuestra por
sí solo qué métrica de memoria exportó el colector de OB.

### 4.3 Hallazgo sobre trazas: contrato de Jaeger frente a exportación

Jaeger declara `startTime` como microsegundos desde Unix epoch y `duration` como
microsegundos. Su conversión a Elasticsearch utiliza funciones explícitas y deriva
`startTimeMillis` dividiendo el timestamp en microsegundos entre 1000.

El consumidor TraceRCA divide `duration` por 1000 y suma `startTime + duration`,
lo que es compatible con esa convención. Su comentario de conversión de segundos
a microsegundos está desactivado. Se inspeccionó como texto y no se ejecutó.

La coincidencia es evidencia para una propuesta, pero no sustituye al exportador
Jaeger ES → CSV de RE2-OB.

### 4.4 Hallazgo sobre Parquet: declaración publicada y comprobación local

La dataset card declara conversión **value-for-value lossless** de JSON/CSV a
Parquet, con unión de timestamps y nulos para ausencias, sin interpolación,
resampling ni forward-fill en reposo. Los lectores oficiales son compatibles con
esa descripción y no escalan las medidas al leerlas.

Se registró la declaración del publicador. No se repitió su comparación contra
los originales ni se acreditó que la descarga local histórica corresponda a la
revisión Hugging Face consultada durante esta auditoría.

## 5. Unidades contractuales y unidades verificadas

Los manifests existentes declaran:

| Campo | Declaración contractual existente |
|---|---|
| Metrics `time` | `s` |
| Logs `timestamp` | `s` |
| Traces `startTime` | `us` |
| Resto de magnitudes numéricas | `unknown` |

Estas declaraciones se conservaron en `observed_in[].contract_unit`. La
confirmación externa se registra aparte. En particular, un estado `proposed` no
indica que el contrato actual sea erróneo: indica que aún falta corroboración
documental completa del campo exportado.

La identidad nativa de un campo `unknown` no permite equiparar físicamente
servicios, columnas distintas o unidades distintas.

## 6. Transformaciones documentadas y condiciones de uso

| Origen, si se confirma | Transformación | Condición |
|---|---|---|
| Timestamp Unix en segundos | `x * 1000000000` → ns | Unidad y rango válidos; sin overflow. |
| Timestamp Unix en milisegundos | `x * 1000000` → ns | Unidad de origen confirmada. |
| Timestamp Unix en microsegundos | `x * 1000` → ns | Unidad de origen confirmada. |
| Duración en microsegundos | `x / 1000000` → s; `x / 1000` → ms | Exportación conserva duración nativa de Jaeger. |
| Memoria en bytes | `x / 1000000` → MB; `x / 1048576` → MiB | Valor nativo confirmado en bytes y destino explícito. |
| CPU-segundos acumulados | `rate(...)` → cores | Contador y ventana exactos confirmados. |
| CPU en cores | `100 * cores / denominador` → porcentaje | Denominador de core/cuota/nodo explícito. |
| Contador de solicitudes | `rate(...)` → solicitudes/s | No aplicar de nuevo a una tasa ya calculada. |
| Latencia en ms | `x / 1000` → s | Colector no aplicó ya esa división. |
| Fracción de errores | `100 * x` → porcentaje | Fracción y denominador conocidos. |
| Contador DiskIO de bytes | `rate(...)` → bytes/s | Métrica original, dirección y ventana confirmadas. |

Son expresiones consultivas; no se aplicaron a los datos. CPU, errores y DiskIO
no admiten una conversión universal a partir de sus nombres abreviados.

## 7. Validaciones ejecutadas y resultados

### 7.1 Validación del registro

Resultado de `validate_registry.py`, conservado en
[`registry_validation.json`](registry_validation.json):

| Comprobación | Resultado |
|---|---|
| Estado general | **PASS** |
| JSON Schema del registro | Válido |
| Campos únicos | 81 |
| Apariciones esperadas | 313 |
| Apariciones registradas | 313 |
| Extractos de evidencia comprobados | 23 |
| Fuentes conservadas comprobadas | 22 |
| Cobertura frente a manifests públicos | Exacta |
| Referencias y contenido de extractos | Consistentes |
| Hashes de fuentes y ausencia de cambios en fuentes locales | Verificados |
| Consistencia JSON/CSV | Verificada |
| Errores reportados | 0 |
| Unidades unknown promovidas a confirmadas sin respaldo | No |
| Transformaciones físicas ejecutadas | No |

### 7.2 Preservación de artefactos

Resultado conservado en [`verification.json`](verification.json):

| Comprobación | Resultado |
|---|---|
| Archivos inventariados | 94 |
| Archivos inventariados modificados o ausentes | 0 |
| Hashes históricos contrastados | 38 |
| Discrepancias con hashes históricos | 0 |
| Errores de fuentes conservadas | 0 |
| Diagnóstico realizado | No |
| Aislamiento de permisos del sistema operativo | `OS_ISOLATION_NOT_VERIFIED` |

Se generó y verificó además un inventario final de **41 archivos** de la auditoría
original. `artifact_inventory.json` excluye su propio archivo y `__pycache__`.
Esta memoria se añadió posteriormente como documento de entrega y no forma parte
de aquel inventario original.

### 7.3 Herramientas y ejecución

Se utilizó el intérprete `b0_baseline/.venv/Scripts/python.exe`.

| Utilidad | Acción realizada |
|---|---|
| `b0_baseline/tools/audit_units_v1.py capture` | Inventario previo, recuperación inicial de fuentes y búsqueda por nombres en el árbol oficial. |
| `supplement_sources.py` | Corrección de la fuente Jaeger, documentación complementaria y versión legible del paper. |
| `capture_clarification.py` | Recuperación del comentario técnico de latencia por su ID y versión legible. |
| `build_registry.py` | Extracto técnico del descargador, catálogo de evidencia, registros JSON/CSV y resumen. |
| `validate_registry.py` | Validación estructural, cobertura, referencias, hashes y consistencia. |
| `b0_baseline/tools/audit_units_v1.py verify` | Comparación del inventario previo y de los hashes históricos. |
| `finalize_inventory.py` | Creación y comprobación del inventario final de entregables. |

Los scripts de captura y construcción crean outputs con modo exclusivo; no deben
reutilizarse sobre la carpeta poblada para sobrescribir v1. Una repetición de la
investigación requiere una nueva versión de salida. Los scripts de suplemento
actualizaron el índice nuevo durante la preparación de esta auditoría.

La verificación ejecutada fue documental y de integridad. No se volvió a ejecutar
la extracción factual ni se atribuyen a esta tarea nuevas pruebas del motor RCA.

## 8. Alcance de acceso y observaciones metodológicas

Se trabajó con descriptores neutrales, documentación y código técnico. No se
leyeron valores Parquet para inferir unidades, ni se abrieron EGT, catálogos locales
de casos, mappings privados o resultados locales de evaluación ciega. Las
comprobaciones SHA-256 leen bytes para integridad, no valores para diagnóstico.

Una consulta general a los comentarios del issue #80 devolvió también metadata
de campañas/inyecciones de RE2-TT, ajena al objetivo de unidades. No se usó para
resolver unidades, no se vinculó a los bundles y no se incorporó a los entregables.
Se conservó únicamente el comentario técnico recuperado por su ID. Por ello, no
se afirma que todas las respuestas remotas estuvieran libres de metadata
experimental. Las fuentes públicas pueden incluir ejemplos de nombres de casos.

El entorno virtual no acredita aislamiento de permisos; permanece
`OS_ISOLATION_NOT_VERIFIED`.

## 9. Archivos producidos

Todos los enlaces siguientes son relativos a esta carpeta, salvo la utilidad
inicial indicada explícitamente.

| Archivo o carpeta | Contenido |
|---|---|
| [Informe técnico original](unit_audit_report.v1.md) | Metodología, evidencia, resultados y consecuencias para P7.2. |
| [Registro JSON](units_registry.v1.json) | Detalle completo por campo y por aparición en los bundles. |
| [Registro CSV](units_registry.v1.csv) | Vista tabular del registro. |
| [Esquema del registro](units_registry.v1.schema.json) | Reglas estructurales y restricciones de estados. |
| [Resumen cuantitativo](registry_summary.json) | Conteos por familia y estado. |
| [Evidencia](evidence.json) | 23 extractos con líneas, hashes y alcance de la afirmación. |
| [Índice de fuentes](source_index.json) | URLs, revisiones, fechas, hashes e intento fallido documentado. |
| `sources/` | 22 snapshots o extractos técnicos conservados. |
| [Paper legible](paper_readable.txt) | Texto derivado del HTML conservado. |
| [Aclaración de latencia legible](latency_clarification_readable.txt) | Comentario técnico del mantenedor. |
| [Candidatos del repositorio](repository_candidates.json) | Resultado de búsqueda por nombres en el árbol oficial. |
| [Inventario previo](protected_before.json) | 94 hashes para comprobar preservación. |
| [Resultado de preservación](verification.json) | Coincidencia del inventario y de los 38 hashes históricos. |
| [Resultado de validación](registry_validation.json) | PASS y comprobaciones de cobertura/evidencia. |
| [Inventario final](artifact_inventory.json) | Hashes de 41 archivos de la auditoría original. |
| Scripts de esta carpeta | Recuperación complementaria, construcción y validación de entregables. |
| `b0_baseline/tools/audit_units_v1.py` | Utilidad inicial de captura y verificación, relativa a la raíz del proyecto. |
| Este documento | Memoria consolidada del trabajo y sus resultados. |

Los registros, snapshots y scripts son consultivos/de auditoría. No se activaron
como configuración runtime.

## 10. Información pendiente para cerrar las unidades

1. **Consultas PromQL exactas de OB:** métricas originales y renombrado,
   rate/irate/increase, ventanas, agregaciones, filtros, denominadores y escalados.
2. **Exportación de logs:** normalización temporal desde Vector/Loki/Elasticsearch
   hasta `logs.timestamp`.
3. **Exportación de trazas:** tratamiento de `startTime`, `startTimeMillis`,
   `duration` y `time` al producir `traces.csv` desde Jaeger/Elasticsearch.
4. **Enlace con la conversión Parquet:** correspondencia documental entre los
   exportadores y los archivos convertidos utilizados.

## 11. Conclusión para P7.2

La auditoría dejó una base trazable para separar lo confirmado de las hipótesis.
El resultado **PASS** acredita la consistencia del registro y la preservación de
artefactos; no significa que todas las unidades físicas de RE2-OB estén resueltas.

Solo `metrics.time` obtuvo confirmación directa de unidad del dataset. Las demás
propuestas conservan `verified_unit: unknown` hasta cerrar sus vínculos. Aclarar
duración tampoco documenta roles CLIENT/SERVER, protocolo o semántica de status,
por lo que no habilita por sí solo pairing o gaps reales.

La auditoría finalizó con los bundles, manifests, valores Parquet, Schema, reglas
y outputs históricos preservados por las verificaciones indicadas. No se ejecutó
diagnóstico, ranking ni clasificación causal.
