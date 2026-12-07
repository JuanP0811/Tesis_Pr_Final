# Formato factual técnico P7.1-B, versión 0.1.0

No es `evidence_package.json`, diagnóstico, EGT ni schema de evaluación. El
Evidence Package Schema original y el manifest se conservan sin modificaciones.
Los DTOs de Python y las comprobaciones de serialización/referencias prueban este
formato provisional; no se afirma validación contra un Schema EGT inexistente.

## facts.json

Raíz: `facts_format_version`, `extractor_version`, IDs opacos de manifest,
`manifest_sha256`, `semantic_config` y hash, `facts`, `quality_issues`.

Fact: `fact_id`, `source`, alias/hash, entidad observable o null, señal/operación,
población, fase, nombre de estadístico, `value`, `unit`, `scopes`, filtros,
procedencia, `assessability`, limitaciones y relación factual opcional.

`SampleScope` conserva fase/población/ventana, n filas/válidos/null/invalid,
SHA-256 de índices de filas seleccionadas y ejemplos de índices. Los índices
son posiciones base cero del archivo verificado; filtros/mappings/versiones
permiten reconstruir toda la selección sin publicar cada fila o duplicar el Parquet.
En paired se conserva además digest de pares con duraciones válidas **en ambos
lados**, igual en los resúmenes CLIENT/SERVER. Las máscaras de cada columna se
preservan internamente desde Arrow, no se confunden null y NaN válido no finito.

`QualityIssue`: ID estable, alias de fuente, código, n filas o null si desconocido,
y descripción técnica. No es una etiqueta de relevancia diagnóstica.

Los IDs son SHA-256 truncado de la representación canónica completa del hecho:
claves ordenadas, UTF-8, sin NaN/Infinity, muestras/filtros/config semántica/versiones
explícitas, sin reloj ni orden de sets. Orden final por ID. Cambiar tamaño de lote
no cambia el contenido analítico; sí puede cambiar auditoría/recursos.

## Estadísticos y comparaciones

- Resúmenes: media, mediana, std ddof=0, p50/p90/p95/p99 lineales, mínimo/máximo.
  Muestra vacía implica estadístico null, no 0. Overflow de un estadístico se registra
  como null/no computable; muestras no finitas se cuentan como invalid, no null.
- Comparación métricas: misma entidad/señal/campo/población/identidad de unidad.
  PRE/POST con válidos y unidad física documentada: assessable. Con unidad `unknown`
  pero **misma identidad nativa de campo/fuente**, se permite solo comparación
  numérica `assessable_native_identity_only`, sin conversión o interpretación física.
  Si falta esa identidad o una fase, `not_assessable` sin cambios fabricados.
- `relative_change` se omite con baseline cero/no finito; no se usa como anomalía.
  Counters solo como niveles de muestra, sin tasas/resets deducidos automáticamente.
- Cobertura temporal: timestamps únicos, bins de segundo observados, bins con valor
  válido y ocupación respecto de 720 s. **No es cobertura de muestreo esperada**:
  `sampling_coverage=null` porque no se declaró intervalo de adquisición.
- Media temporal de un campo llamado latency-90 sigue siendo estadístico de una
  serie temporal, nunca P90 global de requests reconstruido.

## Logs

Patrones `literal-search-v1`: error, failed, failure, timeout, deadline, unavailable,
exception, warning, restart. Se busca substring casefold de tamaño fijo, sin regex
aportadas por usuario ni backtracking; son consultas de texto, no detectores de causa.

Se reportan registros, máscaras, matches, primer/último timestamp y contexto con
truncamiento explícito. Sin event_id no hay conteo de eventos; con perfil explícito
se cuentan IDs distintos dentro de entidad/fase/purpose y se publica cobertura de IDs.
No se correlacionan logs y traces por proximidad. Severidad no se infiere de keywords.

Purpose solo reconoce markers documentados de exportación (`traces export:` o
TraceService/Export) y health estándar. El resto es `unclassified`, no «negocio
confirmado». Cero matches, cero filas y fuente no recogida permanecen distintos.

## Traces y perfiles

Poblaciones: client_total, server_total, unknown_role_total, paired_client,
paired_server, paired_gap y observed_parent_child. Totales son registros capturados:
duplicados se contabilizan, pero se excluyen todos del lookup/pairing. No se elige
el primero. Parent-child con IDs únicos es observable incluso sin roles; no se
declara automáticamente una llamada de red o relación causal.

El perfil técnico opcional contiene columna de rol explícito, protocolo de estado
y columna de unidad de duración por registro, además de normalización de operación.
Solo lee columnas declaradas; se registra en config y hashes. Es configuración
factual de instrumentación, **no** un nuevo campo privado ni cambio de manifest.
El perfil por defecto conserva roles/protocolo unknown y no empareja. No se
infiere rol exclusivamente por prefijos de operación o servicios del dataset.

Paired exige traceID/padre-hijo, roles explícitos compatibles, propietarios/operación
conocidos, IDs únicos y relación unívoca. Ambos inicios en la misma fase. Se auditan
cruces, parent ausente, ambigüedades, unknowns y denominadores. Sin semántica de
roles, `pairs_verified=null`, no 0: no se concluye que no existan parejas físicas.

Distribuciones paired usan el mismo conjunto de pares con duración válida en
ambos lados. En sus scopes `n_null/n_invalid` representan exclusiones conjuntas
del par; `own_null_duration_records` mantiene el conteo de null propio de cada lado.
Totales de CLIENT/SERVER mantienen su máscara original y población independiente.

Gap se calcula por par antes de agregarse, solo con unidad física documentada
igual en ambos lados; no convierte ms/us ni unknown automáticamente. Diferentes
unidades o desconocidas conservan el par identificable pero omiten gap. Valores
negativos del gap no se recortan y se cuentan. No es RTT ni latencia de red.

Estados raw conocidos/null se separan. Sin protocolo explícito no se declaran
éxitos/fallos semánticos; con grpc, 0 es éxito y 1..16 fallo, otros códigos o null
quedan desconocidos. Nada clasifica packet loss o familia. Repeticiones por traza
no son retries sin identidad de intento. Exportación y health no se mezclan con
otras operaciones.

## extraction_audit.json

Hashes/config, aliases leídos, conteos examinados/seleccionados/fuera, nulos,
row groups/lotes, bytes, estado del extractor, pairing/operaciones y limitaciones.
`rows_outside` incluye timestamps sin fase (también null), con flag explícito;
`timestamp_nulls` es subconjunto, no sumarlo otra vez. El antiguo `inspect` conserva
su partición anterior y su compatibilidad de salida.

Se guardan tiempos wall/CPU y `GetProcessMemoryInfo` Windows (working set y peak
del proceso completo, no cuota). Se declara snapshot completo comprimido, decode
por batches y DataFrame completo; límite de bytes/filas y cap de Arrow cooperativo,
no control duro de CPU/RAM/tiempo ni streaming de memoria constante.

Errores de hash/contrato/fuente esperada son técnicos y no producen facts de señal
cero. No comparabilidad es `not_assessable`, no excepción por diagnóstico. Errores
de memoria se propagan y CLI devuelve código técnico, sin ocultarlos como estadístico.

`OS_ISOLATION_NOT_VERIFIED` se mantiene. H4–H6 (backend Linux/races, cuotas duras,
alcance exhaustivo de neutralización) continúan pendientes. No hay reglas RCA,
ranking, clasificación de mecanismos o scores de acierto.
