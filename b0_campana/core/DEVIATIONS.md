# Desviaciones declaradas de la copia B0 — campaña 1

## Alcance

Solo dos desviaciones funcionales: duración configurable por fase y permiso/etiquetas
de campaña. No son calibración. El baseline original no se ha accedido ni modificado.
Todas las rutas de esta tabla son relativas a `core/`; los rangos se refieren a la
versión modificada. Los archivos nuevos se declaran completos.

| Archivo / líneas | Cambio y motivo | Prueba o comprobación |
|---|---|---|
| `src/rca_b0/contracts.py:113-117` | Ventanas de enteros entre 60 y 3600 s; contigüidad preservada, sin igualdad de duración | `test_manifest_variable_windows`, `test_manifest_duration_rejected`, `test_manifest_contiguity` |
| `src/rca_b0/metrics.py:37-43` | Denominador de ocupación tomado de la ventana PRE o POST del manifest | `test_end_to_end_windows_and_direct_occupancy`; hash legado 720/720 |
| `src/rca_b0/fact_catalog.py:138-144` | Límite de bins y validación de ocupación con la duración de esa fase | `test_end_to_end_windows_and_direct_occupancy`, incluida alteración rehasheada del denominador |
| `src/rca_b0/v2/pilot_transport.py:24,49-68,98-100` | Permisos de 11/12/13 claves, scope explícito y case-dev; proyección de duraciones independientes | Pruebas de permisos y de proyección en `tests/test_campaign.py`; `test_legacy_publication_bytes` |
| `src/rca_b0/v2/pilot_cli.py:86-98,104-105,146-166` | Propagar propósito y exclusión, digest del permiso completo como `campaign_scope_sha256`, verificar variante y ausencia de etiquetas de desarrollo | `test_campaign_publication`, `test_campaign_guarded_cli`, `test_explicit_development_case`, hash legado |
| `src/rca_b0/resources/v2-pilot.schema.json:9,15-28` | Envelope con dos propósitos y restricciones condicionales de procedencia | `test_campaign_publication` (incluye procedencia inválida); verificadores de todas las publicaciones nuevas |
| `pyproject.toml:7` | Versión de distribución `0.1.0+campana1`; no cambia nombre ni versión de formato | `test_campaign_package_and_frozen_format_version` |
| `tests/test_contracts.py:63` | Única adaptación heredada: sustituir duración inválida 719 por 59 | `test_contract_semantics[duration]` |
| `tests/campaign_support.py` (nuevo, completo) | Constructores autocontenidos de datos y unidades artificiales; harness determinista para captura previa | Pilotos nuevos multimodales y hash legado |
| `tests/test_campaign.py` (nuevo, completo) | Casos positivos, límites, rechazos, ocupación directa, bloques, permisos y CLI con guard | Suite nueva normal y optimizada |
| `tests/test_campaign_legacy.py`, `tests/campaign_legacy_hashes.json` (nuevos, completos) | Hashes de todos los archivos de una publicación 720/720 capturados antes de editar producción | `test_legacy_publication_bytes` |
| `tests/test_campaign_frozen.py` (nuevo, completo) | Hashes previos del código numérico protegido, herramienta y metadatos de versión | `test_protected_baseline_bytes`, `test_deviation_hash_tool`, `test_campaign_package_and_frozen_format_version` |
| `tools/verify_core_deviation.py` (nuevo, completo) | JSON ordenado con SHA-256 de cada `.py` y JSON de `resources/`, leyendo solo el árbol proporcionado | Ejecución sobre `core/src/rca_b0` antes y después; `test_deviation_hash_tool` |
| `tools/run_campaign_checks.py` (nuevo, completo) | Ejecuta ambos comandos oficiales en subprocesos, mantiene temporales/caché y registros dentro de `core/` | Ejecución de ambas suites; `campaign_check_results.json` y logs |
| `DEVIATIONS.md`, `CHANGELOG_CAMPANA.md`, `INFORME_core_campana.md` (nuevos, completos) | Trazabilidad y cierre requeridos | Revisión documental y resultados reales de ejecución |
| `campaign_pytest_normal.log`, `campaign_pytest_optimized.log`, `campaign_check_results.json` (generados) | Registro persistente de resultados, incluidos fallos heredados | `tools/run_campaign_checks.py` |

Los añadidos fuera de los archivos productivos enumerados por la tarea son
exclusivamente pruebas, fixtures, herramientas de comprobación y documentación;
esta tabla justifica cada uno. Los directorios `.pytest_tmp*`, `.pytest_cache` y
`.legacy_capture` son salidas sintéticas de las ejecuciones, no cambios de lógica.

## Búsqueda de constantes y bloques

Se buscó `720|1440|\b360\b|\b240\b` en `core/src/` antes de editar:

| Hallazgo original | Decisión |
|---|---|
| `contracts.py:114`, duración exactamente 720 | Sustituida por rango 60..3600 |
| `fact_catalog.py:141`, `min(720,n_rows)` | Sustituida por duración de la fase |
| `fact_catalog.py:142`, división por 720 | Sustituida por duración de la fase |
| `metrics.py:41`, división por 720 | Sustituida por duración de la fase |
| `v2/pilot_transport.py:86`, ambas duraciones exactamente 720 | Sustituida por comprobación independiente del rango |
| `resources/run-manifest.schema.json:18`, coincidencia de subcadena en `9223372036` | No es duración: límite superior del timestamp. Sin cambios |
| 1440, 360 y 240 como constantes temporales independientes | No aparecieron en `src/` |

La búsqueda posterior no deja ningún 720 fijo dependiente de la duración.
`v2/observations.py:73,112` obtiene inicio/fin del manifest y asigna
`block = (3*offset)//(end-start)`; `:145` mantiene los tres bloques.
`v2/observations.py:295` también deriva la duración del manifest para validación.
`v2/multimodal.py:170,195` usa `3*(tick-start)//duration` para bloques funcionales.
No se editan. Las pruebas E2E comprueban los tres bloques en cada fase, también
cuando las duraciones difieren y con POST de 280 s, no divisible por tres.

## Compatibilidad legado y captura previa

Antes de modificar cualquier archivo productivo se ejecutó un piloto artificial
de métricas, 720/720, con permiso de las once claves. Se verificó su publicación y
se capturaron los SHA-256 de sus doce archivos, incluyendo reporte, manifest de
finalización y marcador `COMPLETED`, en `tests/campaign_legacy_hashes.json`.

El harness fija `time.monotonic` y `time.process_time`, y los contadores de memoria;
normaliza **antes de serializar** la ruta de autorización a `SYNTHETIC_ROOT` y usa
esa misma representación para el digest de autorización. No normaliza ningún
archivo publicado después de generarlo. La comparación es de hashes de bytes de
todos los archivos publicados bajo ese harness idéntico, antes y después. Las
versiones de Python/dependencias permanecen las del entorno proporcionado; una
migración de entorno puede cambiar los bytes registrados en la auditoría.

La excepción pública `evidence_package` conserva su formato exacto y no recibe
envelope, igual que el baseline. La procedencia de campaña está en los demás
artefactos/auditoría. `campaign_scope_sha256` es el digest canónico del **permiso
completo**, no solo de la lista, conforme a la especificación.

## Lo no cambiado

- `DetectorPolicy`, `RankingPolicyV2`, `WEIGHTS`, umbrales y políticas.
- `configuration()` y todo `v2/pilot_engine.py`, incluida la función original de envelope.
- `v2/detectors.py`, `v2/observations.py`, `v2/ranking.py`, `v2/aggregation.py`,
  `v2/diagnosis.py`, `v2/export.py`: bytes comprobados con hashes capturados antes.
- Contratos públicos, schema de manifest, versión `VERSION='2.0.0-i5a'`, adapters,
  cálculo de puntuaciones, agregación, detección, extracción de logs/traces.
- `BASELINE_ORIGIN.json`, registros congelados y todas las demás pruebas heredadas.

## Adaptaciones heredadas, una por una

1. `tests/test_contracts.py::test_contract_semantics[duration]`, línea 63:
   `reference.end_exclusive=719` pasa a `59`. El propósito de esta rama era
   rechazar una duración incompatible con el contrato; 719 ahora está dentro del
   rango permitido (aunque el ejemplo original también introducía un hueco).
   Se conserva la expectativa de rechazo y se prueba inequívocamente el nuevo
   límite inferior. Las otras siete ramas parametrizadas no se modifican.

Ninguna otra prueba heredada se adaptó, omitió ni se marcó xfail. Los fallos por
ausencia de `core/reports/` ya existían en la ejecución previa y se registran en
el informe. No se inventó un sustituto de una prueba normativa ausente.

## Corrección posterior de la copia (orquestador)

| Archivo | Cambio y motivo |
|---|---|
| `reports/P7_3_R/fixtures/review_synthetic.py:21` | La ruta fija `ROOT/'b0_baseline/configs/...'` depende del nombre de la carpeta raíz del baseline; en esta copia se resuelve a `core/configs/` (`OUT.parents[1]/'configs/...'`). Solo cambia la ruta del archivo de configuración sintética; el contenido es idéntico al baseline. Sin efecto en el motor. |
| `reports/P7_units_v1`, `P7_units_v2`, `P7_2_A/examples`, `P7_3_R/fixtures` | Copiados del baseline sin cambios (verificados por hash de árbol) porque las pruebas heredadas los leen. Faltaban en la primera copia (causa de los 46 fallos y 148 errores reportados antes). |
