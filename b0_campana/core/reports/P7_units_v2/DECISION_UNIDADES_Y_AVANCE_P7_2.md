# RE2-OB: decisión de unidades por campo y avance de P7.2

## 1. Decisión principal

**Podemos avanzar con el diseño descriptivo de P7.2 usando identidades de escala
nativa por campo, sin atribuir unidades físicas que todavía no están acreditadas.**

Este documento y el registro v2 concretan esa propuesta. No se han confirmado
nuevas unidades físicas ni activado cambios en el runtime. El registro v1 y los
artefactos históricos se conservan.

La revisión externa aportada es consistente con el hallazgo central de v1: solo
`metrics.time` tiene unidad de dataset documentada directamente. Definir todas las
columnas como porcentaje, bytes o segundos ahora exigiría asumir los eslabones de
exportación que faltan. La salida operativa separa ese problema de las operaciones
descriptivas que ya pueden realizarse.

## 2. Qué se hizo en esta ampliación

1. Se contrastó el contenido de la revisión externa proporcionada en la
   conversación con el registro v1 y sus evidencias. No se leyó de forma
   independiente el archivo de la ruta `D:` citada en el mensaje.
2. Se amplió la búsqueda pública a los repositorios del autor y a las ramas
   históricas `www25`, `ase24` y `fse26` de RCAEval.
3. Se buscaron nombres de archivos relacionados con colectores, conversión,
   Prometheus, Grafana, monitorización, consultas y exportación.
4. Se inspeccionaron árboles de repositorios relacionados: BARO, el fork del autor
   de Online Boutique y Sock Shop. Se encontraron configuraciones de monitorización
   o colectores genéricos, pero ninguna correspondencia demostrada con la
   exportación histórica de los campos RE2-OB.
5. Se revisó el código local de métricas, estadística, trazas y formato factual
   para distinguir operaciones ya implementadas de propuestas para P7.2.
6. Se creó una decisión operativa para cada uno de los 81 campos y sus 313
   apariciones. Las identidades de escala nativa quedan acotadas a captura y campo.
7. Se preparó una solicitud precisa al mantenedor para cerrar la procedencia.
8. Se preparó una validación independiente del registro, de la cobertura y de la
   preservación de los archivos anteriores.

La búsqueda adicional no localizó las consultas/exportadores exactos de OB. No se
interpretaron configuraciones genéricas o consultas TT como prueba de OB.

### Revisiones históricas consultadas

| Repositorio / rama | Commit del árbol consultado |
|---|---|
| RCAEval `www25` | `9d14687ce0644188f1f1a576fd3f57cd903af446` |
| RCAEval `ase24` | `19e54db4bf3b04f0759acaf491c202c3a5142324` |
| RCAEval `fse26` | `eeadab4f797ed7a0012958fb86f0e4af621ddba6` |
| `phamquiluan/baro` | `e35f4ec1095e5cac891d52de9ad18a5b32a37ec8` |
| `phamquiluan/microservices-demo` | `1f79e6cbbf4541518fa0820fcc740bcb6ed1365e` |
| `phamquiluan/sock-shop` | `44d4bf3b2c3704aa807609c5feee5f47d276e2df` |

Los seis árboles no estaban truncados. La búsqueda por nombres no sustituye una
revisión exhaustiva de todos los contenidos o de toda la historia Git. El detalle
y los snapshots se conservan en los archivos `research_*`, `related_*` y `sources/`.

La primera ejecución de recuperación se interrumpió por codificación de consola
Windows al imprimir una descripción con Unicode. Se corrigió la salida a UTF-8 y
se reanudó reutilizando el snapshot ya recuperado, sin reemplazar el inventario
previo. Esa recuperación parcial está identificada en el índice de investigación.

## 3. Correcciones a la interpretación de la revisión externa

### `unknown` no significa «no aplica»

- CPU, memoria, latencia, workload y DiskIO representan magnitudes numéricas;
  falta conocer con precisión su dimensión o transformación exportada.
- `statusCode` es un **código categórico**: no tiene unidad física. Su semántica
  de protocolo y de éxito/fallo continúa pendiente, pero no necesita una unidad
  física para contar frecuencias de códigos crudos.
- `traces.time` es un texto temporal no interpretado; su formato y zona horaria
  siguen pendientes.

Por eso v2 refina los conteos a:

| Estado de unidad física | Campos |
|---|---:|
| Confirmada | 1 |
| Propuesta | 46 |
| Desconocida | 33 |
| No aplicable (`statusCode`) | 1 |
| **Total** | **81** |

Esta reclasificación no es una confirmación nueva de unidad ni de protocolo.

### Respaldo de `logs.timestamp`

La tarjeta de datos S1 documenta explícitamente segundos para `metrics.time`;
no basta por sí sola para afirmar segundos en `logs.timestamp`. La base operativa
actual de los logs es el descriptor local, que declara `s`. La corroboración del
exportador sigue pendiente.

### Referencias de instrumentación

Para Jaeger se mantiene como evidencia fuerte del instrumento el código directo,
fijado a versión y conservado en v1. Los RFC o enlaces `main/latest/master` de la
revisión externa no demuestran la versión desplegada o el mapeo histórico de OB.

## 4. Definición operativa de cada tipo de campo

| Campos | Cantidad | Representación que puede utilizarse | Base y límite |
|---|---:|---|---|
| Metrics `time` | 1 | Epoch `s` | Documentación directa y contrato existente. |
| Logs `timestamp` | 1 | Epoch `s`, según contrato | Se mantiene la interpretación del descriptor; no hay corroboración nueva del exportador. |
| Traces `startTime` | 1 | Epoch `us`, según contrato | Se mantiene la interpretación del descriptor; Jaeger es compatible. |
| Métricas numéricas (`cpu`, `mem`, etc.) | 74 | Escala nativa de la misma captura/campo | Distribuciones y comparación descriptiva PRE/POST; unidad física no atribuida. |
| Traces `duration` | 1 | Escala nativa de duración | Resúmenes por entidad/operación/población; `us` continúa como propuesta. |
| Traces `startTimeMillis` | 1 | Auxiliar numérico sin normalización nueva | `ms` propuesto; no reemplaza el timestamp principal. |
| Traces `statusCode` | 1 | Código categórico sin unidad física | Conteos crudos; no significa automáticamente HTTP/gRPC o éxito/fallo. |
| Traces `time` | 1 | Texto literal sin parsear | No se usa como reloj alternativo ni para joins temporales. |

Los tres timestamps primarios pueden seguir utilizándose mediante el contrato
existente. La selección PRE/POST depende de que esa declaración sea correcta; la
auditoría no acredita de forma independiente sincronización entre fuentes.

### Definición de escala nativa

En v2, `source_scoped_native_numeric` significa:

> El valor numérico capturado de este campo, dentro de esta fuente y este
> manifest, sin conversión o interpretación física adicional.

Cada aparición incluye un identificador calculado a partir de:

```text
manifest_sha256 + source_sha256 + source_alias + nombre_exacto_del_campo
```

No se denomina esa escala «bytes», «porcentaje» o «segundos». Tampoco se comparte
una unidad nativa entre servicios, archivos o bundles por coincidir el sufijo.
El identificador nativo es una referencia técnica de comparabilidad, no una unidad
física recién descubierta ni una modificación de los manifests existentes.

El detalle exacto por columna está en
[CAMPOS_81_DECISION_OPERATIVA.md](CAMPOS_81_DECISION_OPERATIVA.md),
[operational_units.v2.csv](operational_units.v2.csv) y
[operational_units.v2.json](operational_units.v2.json).

## 5. Unidades físicas candidatas que se mantienen

| Familia o campo | Candidata / alternativas | Qué falta |
|---|---|---|
| `*_cpu` | CPU-segundos, cores o porcentaje | PromQL, rate, factor y denominador. |
| `*_mem` | Bytes | Variante cAdvisor, agregación y escalado previo. |
| `*_latency-50/90` | Segundos propuestos; ms alternativo | Consulta específica OB y división previa, si existe. |
| `*_workload` | Solicitudes o solicitudes/s | Counter/increase/rate y ventana. |
| `*_error` | Cuenta, tasa, fracción o porcentaje | Numerador, denominador, filtro y escala. |
| `*_socket` | Conteo de sockets | Mapeo con `container_sockets`, selectores y agregación. |
| `*_diskio` | Bytes, operaciones o tiempo, acumulados o derivados | Métrica original, dirección, rate y agregación. |
| Logs `timestamp` | Segundos Unix | Exportador de logs. |
| Traces `startTime` | Microsegundos Unix | Exportador ES→CSV. |
| Traces `startTimeMillis` | Milisegundos Unix | Exportador ES→CSV. |
| Traces `duration` | Microsegundos | Exportador ES→CSV. |

`instrument_unit_candidates`, `exported_unit`, `normalization`, `promql`,
`source_version`, `provenance_status`, `confidence` y `unit_verified` se registran
por separado en v2. `promql` permanece `null` para OB: no se introduce una consulta
TT como sustituto. `confidence` expresa una clase cualitativa de evidencia, no
una probabilidad numérica inventada.

## 6. Qué puede utilizarse para avanzar

### Ya contemplado en P7.1-B

- Distribuciones de muestras capturadas por campo: media, mediana, desviación,
  cuantiles, mínimo y máximo, con sus nulos y valores inválidos.
- Para métricas: comparación PRE/POST de la misma entidad/señal/campo/fuente con
  identidad nativa declarada, sin conversión física.
- Para trazas: distribuciones de duración nativa por entidad/operación/población,
  conteos de códigos crudos y enlaces padre/hijo observados por IDs válidos.
- Selección temporal basada en la unidad del descriptor existente.

No se ejecutó nuevamente la extracción ni se generaron hechos nuevos en esta
ampliación; se inspeccionaron esas capacidades en el código y el contrato factual.

### Contrato propuesto para el diseño P7.2

1. Cada regla declara si requiere unidad física o si usa comparación descriptiva
   de la misma señal en escala nativa.
2. Las comparaciones nativas exigen misma captura, campo, entidad, operación y
   población cuando correspondan, además de filtros compatibles y muestras válidas
   en ambas fases.
3. Si la regla requiere segundos, bytes, porcentaje, requests/s o semántica de
   contador no acreditada, devuelve `not_assessable` con una razón explícita.
4. Las comparaciones entre campos o poblaciones no se habilitan por compartir
   sufijos o por obtener cocientes adimensionales.
5. La nueva política se revisa como parte del diseño; no se activa automáticamente
   en reglas, manifests o extractores históricos.

Para comparar PRE/POST de duraciones de trazas, v2 señala la operación como
**prospectiva**: P7.1-B ya produce distribuciones, pero no se afirma que implemente
esa nueva comparación de referencia para trazas.

### Ejemplo numérico sin asignar unidades físicas

Con estadísticas comparables del mismo campo:

```text
PRE = 2
POST = 3
cambio absoluto nativo = 1
cambio relativo numérico = (3 - 2) / abs(2) = 0.5
```

Si ambas fases se expresan con un factor positivo fijo de 1000, el cociente sigue
siendo 0.5. No hace falta decidir entre ms o s para describir ese cociente del mismo
campo. Pero **0.5 no es utilización CPU, fracción de solicitudes fallidas ni
probabilidad de causa**.

La invariancia se cumple frente a un factor multiplicativo positivo fijo, no
frente a cambios arbitrarios de offset o escala. La estabilidad de codificación
dentro de la captura es una condición, no un hecho nuevo demostrado aquí. Con
referencia cero/no finita, fase ausente o identidad incompatible, no se fabrica
un resultado. Si el campo fuera un contador, comparar niveles no equivale a
comparar tasas ni actividad del intervalo.

## 7. Operaciones que aún necesitan procedencia o semántica adicional

- Convertir `duration` a ms/s como hecho físico confirmado.
- Usar umbrales físicos de CPU, memoria, latencia, workload, error o DiskIO.
- Derivar rate/increase, corregir resets o integrar series sin conocer su tipo.
- Comparar o sumar magnitudes entre servicios/campos por aparente unidad común.
- Interpretar la media temporal de `latency-90` como p90 global de requests.
- Interpretar `statusCode != 0` como fallo RPC o un determinado fallo de red.
- Inferir CLIENT/SERVER, pairing RPC o gaps a partir de unidades o nombres.
- Interpretar correlación temporal o enlaces padre/hijo como causalidad.

El diseño puede documentar estas rutas como `not_assessable` sin bloquear las
capacidades descriptivas que no necesitan esa interpretación.

## 8. Solicitud concreta que falta para cerrar las unidades físicas

Se preparó [SOLICITUD_MANTENEDOR_RE2_OB.md](SOLICITUD_MANTENEDOR_RE2_OB.md), en
inglés, con preguntas precisas para las siete familias métricas, timestamps de
logs, campos temporales de trazas, códigos de estado y conversión Parquet.

Solicita código o revisión del colector y del exportador, no etiquetas, casos,
fechas de inyección o resultados. Está preparada para enviar; no se publicó ni
envió desde esta sesión.

Una respuesta solo promoverá unidades cuando vincule consulta/instrumento,
transformación, alias exportado y versión pertinente de RE2-OB. Eso debe originar
otra versión del registro, conservando las anteriores.

## 9. Verificación y preservación

La validación de esta ampliación está en `validation_and_preservation.json` y el
inventario de entregables en `artifact_inventory.json`. Se comprueban:

- JSON Schema del registro operativo.
- Cobertura de los 81 campos y 313 apariciones contra v1 y manifests públicos.
- Preservación de candidatos físicos, sin nuevas promociones a confirmado.
- Reclasificación exclusiva de `statusCode` a unidad no aplicable.
- Identidades nativas separadas por captura/fuente/campo.
- Consistencia JSON/CSV y distinción entre operaciones existentes y prospectivas.
- Hashes de fuentes de investigación y de evidencia local.
- Preservación de los **136 archivos inventariados**, incluidos v1 y su memoria
  posterior, y contraste adicional con los **38 hashes históricos** de P7.1-B.

La ampliación usa documentación, metadatos de repositorios, código técnico y
descriptores neutrales. No lee valores de telemetría para deducir unidades ni
accede a catálogos/EGT/mappings privados. No consulta nuevamente los comentarios
generales del issue #80. No se modifican fuentes Parquet ni artefactos anteriores.
`OS_ISOLATION_NOT_VERIFIED` se mantiene.

## 10. Entregables y siguiente paso

- **Tabla completa:** `CAMPOS_81_DECISION_OPERATIVA.md`.
- **Registro operativo:** `operational_units.v2.json` y `.csv`.
- **Esquema del registro:** `operational_units.v2.schema.json`.
- **Resumen de estados:** `decision_summary.json`.
- **Investigación adicional:** `research_summary.json`, `related_findings.json`,
  sus índices de fuentes y `sources/`.
- **Soporte de las capacidades locales:** `local_technical_evidence.json`.
- **Solicitud al autor:** `SOLICITUD_MANTENEDOR_RE2_OB.md`.
- **Comprobaciones:** `validation_and_preservation.json`, `artifact_inventory.json`.

**Siguiente paso de diseño:** revisar las reglas P7.2 con dos dependencias
explícitas: `native_scale_comparison` y `physical_unit_required`. La primera puede
apoyarse en los hechos descriptivos existentes bajo las condiciones anteriores;
la segunda conserva `not_assessable` hasta disponer de procedencia suficiente.
No se ha implementado ni validado un motor de reglas en esta ampliación.
