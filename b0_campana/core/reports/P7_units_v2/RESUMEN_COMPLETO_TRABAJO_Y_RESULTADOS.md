# RCAEval RE2-OB — Memoria del trabajo realizado y resultados de unidades

**Fecha de investigación:** 25 de octubre de 2026.  
**Alcance:** auditoría inicial v1 y ampliación operativa v2 para los cuatro bundles neutrales.  
**Carpeta de esta entrega:** `b0_baseline/reports/P7_units_v2/`.

## 1. Resultado principal

Se investigó la procedencia de las unidades de **81 campos únicos**, presentes en
**313 apariciones campo/bundle**. Se contrastaron fuentes oficiales, código técnico,
descriptores locales y la revisión externa proporcionada por el usuario.

El resultado tiene dos partes:

1. **Unidad física:** solo `metrics.time` está confirmado directamente como
   segundos Unix para el campo publicado. Persisten vínculos de exportación
   pendientes para las otras magnitudes.
2. **Uso operativo:** se dejó una decisión explícita por campo para continuar con
   el diseño descriptivo de P7.2 utilizando el contrato temporal existente y las
   comparaciones de una misma señal en escala nativa, cuando corresponda.

**No se obtuvieron nuevas confirmaciones físicas en la ampliación v2.** El avance
consiste en concretar operaciones, dependencias y límites por campo sin convertir
hipótesis en hechos físicos confirmados.

**Validación de v2: PASS**, sin errores y sin modificaciones a los archivos
protegidos. El registro es consultivo y no se activaron conversiones o reglas.

## 2. Qué se buscaba resolver

El objetivo era aclarar las unidades de:

- Timestamps de Metrics, Logs y Traces.
- Duración de spans.
- CPU, memoria, latencia, workload, errores, sockets y DiskIO.
- Campos auxiliares temporales y códigos de estado.

Se buscó distinguir la unidad del instrumento, la consulta o transformación del
colector, la unidad del campo exportado, la conversión de formato y el tratamiento
local. Esa distinción es necesaria porque una consulta puede aplicar `rate`,
agregaciones, divisiones, normalización o factores porcentuales antes de producir
una columna con nombre abreviado.

No se utilizó la magnitud de valores de telemetría para deducir unidades.

## 3. Trabajo realizado en la auditoría inicial v1

### 3.1 Revisión de los artefactos locales

- Se utilizó el resumen público de publicación P7.1-A para identificar los cuatro
  bundles neutrales.
- Se revisaron manifests, nombres de columnas, tipos, unidades declaradas y mapeos.
- Se recuperó la línea base con los 38 hashes históricos protegidos de P7.1-B.
- Se creó un inventario de preservación de 94 archivos.

La cobertura se limitó a los campos numéricos y al auxiliar textual `traces.time`.
Los identificadores y mensajes no se trataron como magnitudes físicas. No se
validaron todos los 90 casos publicados de RE2-OB.

### 3.2 Revisión de documentación e instrumentación

Se recuperaron y conservaron fuentes completas, con hashes, para evitar depender
de respuestas web truncadas:

| Fuente | Revisión de referencia | Información obtenida |
|---|---|---|
| RCAEval: README, lectores y código técnico | `2fca61b9730a69c21ef72411844735634dbb010f` | Lectura de datos, preprocesamiento de memoria y convenciones consumidoras de duración. |
| Dataset card Hugging Face | `afeacb11bcc94dadfd1c8f483ee4377b2b8b614e` | `metrics.time` en segundos Unix y declaración de conversión sin pérdida de valores. |
| Paper RCAEval | arXiv `2412.17015v4` | Herramientas de recolección por modalidad. |
| Prometheus | `v2.48.0` | Timestamps de salida de la API HTTP en segundos. |
| cAdvisor | `v0.47.2` | Magnitudes originales de CPU, memoria, sockets y múltiples variantes DiskIO. |
| Istio | Rama `release-1.20` | Contador de solicitudes y duración nativa en milisegundos. |
| Jaeger | `v1.50.0` | `startTime` y `duration` en microsegundos; derivación de `startTimeMillis`. |
| Aclaración del mantenedor | Issue #80, comentario `5870300859` | Consulta de latencia p90 RE2-TT con división entre 1000. |

Las versiones de referencia no quedaron acreditadas como las versiones históricas
desplegadas para recolectar RE2-OB.

La auditoría v1 conservó **22 fuentes**, incluidas cuatro fuentes técnicas locales,
y **23 extractos de evidencia** con líneas y hashes.

### 3.3 Revisión de transformaciones locales

- El descargador usa `urlretrieve` y lectura Parquet, sin escalado de medidas.
  El extracto conservado omite los literales de nombres de casos.
- `clean_table` conserva arrays, nombres, tipos y nulabilidad, eliminando metadata.
- `write_source` incluye comprobaciones de fidelidad Arrow después de escribir.
- El adapter crea `_time_ns` según la unidad declarada en el descriptor.
- La ingestión contiene factores explícitos s/ms/us/ns → ns y validación.

Se revisó el código; no se repitió la publicación ni se compararon otra vez los
bundles con los originales privados.

### 3.4 Entregables iniciales

Se crearon el registro JSON/CSV v1, su esquema, un catálogo de evidencia, snapshots,
un informe técnico, un inventario previo y comprobaciones de preservación.

La validación inicial dio **PASS**: 81 campos, 313 apariciones, 23 extractos y 22
fuentes. Los 94 archivos inventariados conservaron sus hashes, al igual que los
38 hashes históricos protegidos.

## 4. Qué se hizo en la ampliación v2

### 4.1 Contraste de la revisión externa

Se contrastó el contenido Markdown proporcionado por el usuario con el registro
v1. No se leyó de forma independiente el archivo de la ruta `D:` citada en el
mensaje; el contenido utilizado fue el aportado en la conversación.

Se concretaron tres correcciones de interpretación:

1. **`unknown` y «no aplica» no son equivalentes.** En CPU o DiskIO falta identificar
   la magnitud exportada; `statusCode` es una categoría que no tiene unidad física.
2. La tarjeta del dataset documenta segundos para `metrics.time`; no acredita por
   sí sola la unidad de `logs.timestamp`. Para este último sigue vigente la
   declaración contractual local, pendiente de corroboración del exportador.
3. Los contratos de Jaeger y la consulta publicada para RE2-TT respaldan candidatos,
   pero no demuestran automáticamente el mapeo histórico RE2-OB.

### 4.2 Búsqueda pública adicional

Se amplió la búsqueda a metadatos de repositorios públicos del autor, ramas
históricas de RCAEval y árboles de repositorios relacionados. Se buscaron nombres
relacionados con colectores, conversión, consultas, exportación y monitorización.

| Repositorio o rama | Commit del árbol consultado |
|---|---|
| RCAEval `www25` | `9d14687ce0644188f1f1a576fd3f57cd903af446` |
| RCAEval `ase24` | `19e54db4bf3b04f0759acaf491c202c3a5142324` |
| RCAEval `fse26` | `eeadab4f797ed7a0012958fb86f0e4af621ddba6` |
| `phamquiluan/baro` | `e35f4ec1095e5cac891d52de9ad18a5b32a37ec8` |
| `phamquiluan/microservices-demo` | `1f79e6cbbf4541518fa0820fcc740bcb6ed1365e` |
| `phamquiluan/sock-shop` | `44d4bf3b2c3704aa807609c5feee5f47d276e2df` |

Los seis árboles no estaban truncados. Se encontraron configuraciones o colectores
genéricos, pero no una relación demostrada entre ellos y los campos históricos de
RE2-OB. No se localizó la consulta/exportación exacta que faltaba.

Esta búsqueda por nombres y documentación es acotada; no demuestra que el código
no exista en otro lugar o en otra revisión.

Se conservaron **7 snapshots de investigación pública**: metadatos de repositorios
del autor y los seis árboles. La primera ejecución se interrumpió al imprimir
Unicode con la codificación de consola Windows; se corrigió a UTF-8 y se reanudó
desde el snapshot conservado sin reemplazar la línea base de preservación.

### 4.3 Revisión de capacidades ya implementadas

Se revisaron y conservaron **4 snapshots técnicos locales**:

- `metrics.py`: distribuciones y comparación PRE/POST de la misma señal.
- `statistics.py`: estadísticos y fórmula de cambio relativo.
- `traces.py`: distribuciones de duración, códigos crudos y enlaces observados.
- `FACTS_FORMAT.md`: condiciones de comparabilidad y límites del formato factual.

Esto permitió distinguir capacidades existentes de propuestas para P7.2. No se
ejecutó nuevamente la extracción ni se generaron nuevos hechos descriptivos.

### 4.4 Construcción del registro operativo

Se generó una decisión para cada uno de los **81 campos** y sus **313 apariciones**.
Cada entrada registra separadamente:

- Unidad física verificada, candidata y alternativas.
- Instrumentos candidatos y sus unidades documentadas.
- Estado de procedencia, versiones y referencias de evidencia.
- Unidad contractual existente por aparición.
- Representación operativa y operaciones ya implementadas.
- Operaciones prospectivas y dependencias físicas/semánticas pendientes.
- Identidad de escala nativa específica de captura y campo cuando corresponde.

La confianza se expresa como clase cualitativa de evidencia, no como probabilidad.
No se inventaron consultas OB: `promql` permanece `null`.

## 5. Resultados finales por familia de campos

| Campo o familia | Cantidad única | Unidad física respaldada o candidata | Decisión operativa |
|---|---:|---|---|
| Metrics `time` | 1 | **Segundos Unix confirmados** | Usar `s`, conforme a documentación y contrato. |
| Logs `timestamp` | 1 | Segundos Unix propuestos; contrato declara `s` | Mantener el reloj contractual, pendiente de corroboración externa. |
| Traces `startTime` | 1 | Microsegundos Unix propuestos; contrato declara `us` | Mantener el reloj contractual, pendiente del exportador. |
| Traces `startTimeMillis` | 1 | Milisegundos Unix propuestos | Conservar auxiliar sin normalización nueva ni sustitución de `startTime`. |
| Traces `duration` | 1 | Microsegundos propuestos | Resumir valores en escala nativa; no convertirlos como unidad física confirmada. |
| Traces `time` | 1 | Formato y zona horaria desconocidos | Conservar texto literal sin usarlo como reloj alternativo. |
| `*_cpu` | 11 | CPU-segundos, cores o porcentaje; no resuelto | Escala nativa de cada campo/captura. |
| `*_mem` | 11 | Bytes propuestos | Escala nativa; no ejecutar MB/MiB nuevos. |
| `*_latency-50/90` | 20 | Segundos propuestos; milisegundos alternativos | Escala nativa; no extrapolar consulta TT a OB. |
| `*_workload` | 11 | Solicitudes o solicitudes/s; no resuelto | Niveles de muestras en escala nativa; no derivar tasa. |
| `*_error` | 5 | Cuenta, tasa, fracción o porcentaje; no resuelto | Escala nativa sin llamarla porcentaje de errores. |
| `*_socket` | 11 | Conteo de sockets propuesto | Escala nativa hasta probar el mapeo y agregación. |
| `*_diskio` | 5 | Bytes, operaciones o tiempo, acumulados o derivados; no resuelto | Escala nativa sin asumir bytes/s. |
| Traces `statusCode` | 1 | **No aplica unidad física** | Frecuencias de códigos crudos; protocolo y éxito/fallo pendientes. |

### Conteos finales de unidades físicas

| Estado | v1 | v2 | Explicación |
|---|---:|---:|---|
| Confirmada | 1 | 1 | Solo `metrics.time`. |
| Propuesta | 46 | 46 | No se promovieron hipótesis a confirmaciones. |
| Desconocida | 34 | 33 | Se separó `statusCode`. |
| No aplicable | 0 | 1 | Código categórico `statusCode`. |
| **Total** | **81** | **81** | Misma cobertura. |

### Conteos operativos v2

| Tipo operativo | Campos únicos |
|---|---:|
| Timestamps primarios | 3 |
| Señales numéricas en escala nativa | 75 |
| Timestamp auxiliar | 1 |
| Código categórico | 1 |
| Texto temporal sin interpretar | 1 |
| **Total** | **81** |

Las 75 señales nativas son las 74 métricas numéricas y `traces.duration`. Sus
apariciones tienen **289 identidades nativas distintas**, separadas por captura,
fuente y campo.

## 6. Hallazgos que explican las decisiones

### Latencia

Istio documenta duración en milisegundos. El mantenedor explicó una consulta p90
para RE2-TT que divide entre 1000 y produce segundos. Esa transformación demuestra
por qué no basta la unidad nativa del instrumento para conocer la del campo
abreviado. No confirma la consulta ni la escala de OB.

### Memoria

`convert_mem_mb` divide `_mem` por `1e6` y lo llama MB. Es consistente con entrada
en bytes y salida en megabytes decimales del consumidor. No acredita por sí solo
la variante cAdvisor ni una ejecución de esa conversión en B0. MiB usaría `1048576`.

### Trazas

El código de Jaeger declara `startTime` y `duration` en microsegundos y deriva
`startTimeMillis` mediante división entre 1000. El consumidor TraceRCA también
usa divisiones de duración compatibles con esa convención. Falta el exportador
Jaeger/Elasticsearch → CSV de RE2-OB que cierre la correspondencia.

### Conversión Parquet

La tarjeta del dataset declara conversión JSON/CSV → Parquet sin pérdida de valores,
sin resampling, interpolación o forward-fill en reposo. Se conservó esa declaración
y se inspeccionaron lectores compatibles. No se reejecutó la validación del
publicador contra los originales ni se comprobó la revisión histórica exacta de
la descarga local.

## 7. Qué significa avanzar en escala nativa

Una identidad nativa se calcula a partir de:

```text
manifest_sha256 + source_sha256 + source_alias + nombre_exacto_del_campo
```

No es una unidad física nueva. Identifica qué valores se pueden describir como
muestras del mismo campo y captura. No permite asumir equivalencia entre servicios,
fuentes o bundles por compartir un nombre o sufijo.

Para una comparación PRE/POST se requieren muestras válidas y la misma señal,
entidad, captura, población, operación cuando corresponda y filtros compatibles.

Ejemplo puramente numérico:

```text
PRE = 2
POST = 3
cambio absoluto nativo = 1
cambio relativo = (3 - 2) / abs(2) = 0.5
```

El cociente se conserva si ambas fases tienen el mismo factor multiplicativo
positivo de escala. No equivale a utilización CPU, tasa de solicitudes, fracción
de errores o probabilidad de causa. No es invariante a offsets arbitrarios o
cambios de escala entre fases. La estabilidad de codificación es una condición,
no una propiedad nueva demostrada por esta auditoría.

Con referencia cero/no finita, fase ausente o identidad incompatible, no se fabrica
un cambio relativo. Si el campo fuera un contador, sus niveles no se interpretan
como actividad o tasa del intervalo.

## 8. Capacidades existentes y propuestas para P7.2

### Ya contempladas en P7.1-B

- Distribuciones de muestras numéricas y conteos válidos/nulos/inválidos.
- Comparaciones PRE/POST de métricas bajo identidad nativa de la misma señal.
- Distribuciones de duración de spans por población/entidad/operación.
- Frecuencias de códigos crudos y relaciones padre/hijo observadas por IDs.
- Selección temporal según el descriptor existente.

Los timestamps de logs y trazas siguen dependiendo de la corrección de sus unidades
contractuales. No se acreditó sincronización independiente entre fuentes.

### Propuesta de diseño P7.2

Cada regla debería declarar una dependencia:

- `native_scale_comparison`: comparación descriptiva de la misma señal, bajo las
  condiciones anteriores.
- `physical_unit_required`: operación que necesita una unidad física o una
  semántica específica. Si falta esa dependencia, resultado `not_assessable`.

La comparación PRE/POST de duraciones de trazas se registra como **prospectiva**:
existen los resúmenes, pero no se afirmó que esa nueva comparación estuviera ya
implementada para trazas.

La ampliación no implementó ni validó un motor de reglas RCA.

## 9. Validaciones efectivamente ejecutadas

Resultado de [`validation_and_preservation.json`](validation_and_preservation.json):

| Comprobación | Resultado |
|---|---|
| Estado general | **PASS** |
| Errores reportados | **0** |
| JSON Schema | Válido |
| Campos únicos | **81** |
| Apariciones campo/bundle | **313** |
| Identidades nativas distintas de señales | **289** |
| Confirmaciones físicas nuevas | **0** |
| Snapshots de investigación pública | **7** |
| Snapshots técnicos locales nuevos | **4** |
| Archivos protegidos contrastados | **136** |
| Archivos protegidos modificados o ausentes | **0** |
| Hashes históricos contrastados | **38** |
| Discrepancias con hashes históricos | **0** |
| Lectura de valores Parquet para esta ampliación | **No** |
| Activación runtime | **No** |
| Diagnóstico realizado | **No** |
| Aislamiento de permisos verificado | `OS_ISOLATION_NOT_VERIFIED` |

Se comprobaron además cobertura exacta frente a v1/manifests públicos, conservación
de candidatos, reclasificación exclusiva de `statusCode`, referencias de evidencia,
identidades nativas, consistencia JSON/CSV, presencia de los 81 campos en la tabla
Markdown y hashes de fuentes.

El inventario de entregables v2 se generó y verificó con **29 archivos**, excluyendo
su propio inventario y `__pycache__`. Esta memoria se añadió después y no forma
parte de aquel inventario original, que se conserva sin modificación.

Las comprobaciones corresponden al registro documental y a integridad. No se
atribuyen a esta ampliación nuevas ejecuciones de extracción o pruebas del motor.

## 10. Scripts y herramientas creados o utilizados

Se utilizó `b0_baseline/.venv/Scripts/python.exe`.

| Utilidad | Función |
|---|---|
| `research_provenance.py` | Inventario previo, metadatos de repositorios del autor y árboles de ramas históricas. |
| `research_related_repositories.py` | Árboles de BARO, Online Boutique y Sock Shop y búsqueda por nombres. |
| `build_operational_registry.py` | Evidencia técnica local, decisiones por campo, identidades nativas, JSON/CSV, tabla y resumen. |
| `validate_operational_registry.py` | JSON Schema, cobertura, procedencia, decisiones, hashes y creación/verificación del inventario final. |

Las utilidades de v1 se documentan en la
[memoria inicial](../P7_units_v1/RESUMEN_COMPLETO_AUDITORIA_UNIDADES.md).

Los scripts son utilidades de auditoría, no componentes runtime. Los outputs se
crean con modo exclusivo; no se deben ejecutar para sobrescribir una versión
poblada. Una investigación repetida debe conservar los resultados previos y
generar otra versión.

## 11. Archivos entregados en v2

| Archivo | Contenido |
|---|---|
| [Decisión y avance P7.2](DECISION_UNIDADES_Y_AVANCE_P7_2.md) | Fundamento de la propuesta operativa y sus dependencias. |
| [Tabla de los 81 campos](CAMPOS_81_DECISION_OPERATIVA.md) | Estado físico, candidata y representación operativa por columna. |
| [Registro JSON](operational_units.v2.json) | Decisiones completas por campo y aparición, con evidencia e identidades. |
| [Registro CSV](operational_units.v2.csv) | Vista tabular para revisión. |
| [Esquema JSON](operational_units.v2.schema.json) | Restricciones estructurales y de estados. |
| [Resumen de decisiones](decision_summary.json) | Conteos por estado físico y tipo operativo. |
| [Resumen de investigación](research_summary.json) | Metadatos y búsqueda en ramas históricas. |
| [Fuentes de investigación](research_sources.json) | URLs, hashes y recuperación de metadatos/árboles. |
| [Hallazgos de repositorios relacionados](related_findings.json) | Candidatos por nombres y commits consultados. |
| [Fuentes relacionadas](related_sources.json) | Índice de sus snapshots. |
| [Evidencia técnica local](local_technical_evidence.json) | Extractos de código con líneas y hashes. |
| `sources/` | Snapshots públicos y técnicos locales conservados. |
| [Inventario previo](protected_before.json) | Hashes de los 136 archivos protegidos. |
| [Validación y preservación](validation_and_preservation.json) | Resultado PASS y cantidades comprobadas. |
| [Inventario final](artifact_inventory.json) | Hashes de los 29 archivos inventariados de v2. |
| [Solicitud al mantenedor](SOLICITUD_MANTENEDOR_RE2_OB.md) | Borrador en inglés para resolver las unidades pendientes. |
| Este documento | Memoria consolidada del trabajo y sus resultados. |

## 12. Límites de acceso y alcance de los resultados

La ampliación v2 utilizó documentación, metadatos públicos de repositorios, código
técnico y descriptores neutrales. No abrió valores de telemetría, catálogos/EGT,
mappings privados ni resultados locales de evaluación ciega. No volvió a consultar
la lista general de comentarios del issue #80.

Como antecedente registrado en v1, una consulta general a ese issue devolvió también
metadata de campañas/inyecciones RE2-TT. Esa información no se utilizó para resolver
unidades, no se vinculó con los bundles y no se incorporó a los entregables. Se
conservó únicamente el comentario técnico pertinente recuperado por su ID. Las
fuentes públicas pueden contener ejemplos de nombres de casos.

Los archivos protegidos conservan sus hashes. La auditoría no activa conversiones,
diagnóstico, ranking, clasificación causal, pairing RPC o interpretación de códigos
de protocolo. `OS_ISOLATION_NOT_VERIFIED` permanece porque el entorno virtual no
demuestra aislamiento de permisos.

## 13. Qué falta para confirmar las unidades físicas restantes

1. Consultas PromQL exactas de OB: métrica original, selectores, rate/increase,
   ventana, agregación, denominadores y escalados.
2. Correspondencia de consultas con los aliases abreviados del dataset.
3. Exportación temporal de logs desde Vector/Loki/Elasticsearch.
4. Exportador Jaeger/Elasticsearch → CSV y tratamiento de campos temporales.
5. Semántica de protocolo de `statusCode` y disponibilidad de span-kind/roles.
6. Relación de esos exportadores con la conversión Parquet utilizada.

Se dejó una solicitud al mantenedor con todas estas preguntas, sin pedir etiquetas
ni cronologías de inyección. **El borrador no se publicó ni envió.**

## 14. Conclusión

El trabajo produjo una auditoría trazable y una decisión operativa concreta para
los 81 campos. El estado físico final es **1 confirmado, 46 propuestos, 33
desconocidos y 1 no aplicable**, sin nuevas confirmaciones en v2.

El diseño descriptivo de P7.2 puede continuar distinguiendo comparaciones nativas
de operaciones que necesitan unidades físicas. Las primeras deben respetar la
identidad de captura/campo y las poblaciones; las segundas permanecen
`not_assessable` hasta cerrar su procedencia.

**La consistencia del registro y la preservación de archivos se validaron con
PASS. Eso no significa que todas las unidades físicas estén resueltas ni que se
haya implementado o validado un motor RCA.**
