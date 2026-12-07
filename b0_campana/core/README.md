# B0 bootstrap y extracción factual — P7.1-A / P7.1-B

Paquete Python de **inspección y extracción factual offline**, sin LLM, reglas RCA,
ranking, diagnóstico o scoring de anomalías. Python seleccionado: **3.12.5 Windows** (disponible
localmente; preferido frente al 3.13 también instalado). Las fuentes reales se publican
solo mediante un controlador externo, nunca mediante imports privados del runtime.

## Entorno PowerShell

Desde `b0_baseline/`:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python tools/sync_schema_resource.py
python -m pip install -e ".[dev]"
python -m pytest -q
deactivate
```

No es obligatorio activar: si la política de PowerShell impide `Activate.ps1`, invocar
directamente `.\.venv\Scripts\python.exe` (así se realizó esta implementación).
No cambiar la política global de ejecución. `.env` no sustituye `.venv`.

Reproducción de dependencias efectivas:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-lock.txt
.\.venv\Scripts\python.exe tools/sync_schema_resource.py
.\.venv\Scripts\python.exe -m pip install --no-deps -e ".[dev]"
.\.venv\Scripts\python.exe -m pip check
```

El Schema del manifest es propio de entrada, **no EGT ni Evidence Package Schema**.
Fuente canónica: `schemas/run-manifest.schema.json`. El script genera un espejo
idéntico en `src/rca_b0/resources/`, incluido en el paquete; hay una prueba de igualdad.
No se descubre la raíz del proyecto ni se abre el Schema privado desde B0.

## Bundle artificial e inspección

```powershell
.\.venv\Scripts\python.exe tools/build_synthetic_bundle.py --output bundles/bundle-synthetic
.\.venv\Scripts\python.exe -I -m rca_b0 inspect --input-root bundles/bundle-synthetic --manifest run_manifest.json
```

El publicador no sobrescribe un bundle existente. El inspector escribe JSON técnico
a stdout y errores redactados a stderr (exit 2 contrato/integridad, 3 error interno).
La operación `inspect` conserva su interfaz; `extract` se documenta abajo. Ninguna
produce `diagnosis.json` ni Evidence Packages de diagnóstico.

## Contrato implementado y límites

- Perfil `contract_version=0.1.0`, offline, IDs recién generados opacos; caso de ocho
  dígitos, dataset/system aliases hex. Es una concreción más estricta del borrador P7.0.
- Exactly four source declarations: metrics/logs/traces/kubernetes. El lector actual
  soporta metrics wide/long, logs y traces; Kubernetes queda no verificado/no recogido.
- JSON estricto, sin duplicados, NaN, includes o plugins; propiedades cerradas.
- Fuentes solo `data/<alias>.parquet`, hash y schema reales, metadata/footer limpios.
- Snapshots de bytes de un handle verificado; Windows comprueba destino final y
  rechaza reparse, con share lock que impide write/delete mientras lee el handle.
- Tiempo entero s/ms/us/ns, ventanas contiguas semiabiertas 720/720, nulos y fuentes
  ausentes distintos de cero; solo conteos, no estadísticas diagnósticas.
- Límites de archivo/filas antes de lectura y de bytes de tabla después de decode;
  tiempo cooperativo, no control duro de RAM/CPU a nivel OS.

**OS_ISOLATION_NOT_VERIFIED.** `.venv` aísla dependencias, no permisos de la cuenta.
La validación de código no impide que otro programa de la misma cuenta lea fuera
del bundle. No se configuraron ACL de otra identidad, sandbox o bloqueo de red del OS.
Un centinela sintético demuestra esta capacidad residual; no se consultaron GT reales
para esa prueba. No usar el smoke test local como evaluación ciega certificada.

## P7.1-B — extracción factual, sin diagnóstico

El nuevo comando `extract` genera un **formato técnico provisional**, no un
Evidence Package del Schema 1.0.0-rc.1 ni un diagnóstico. `inspect` conserva su
interfaz y resultados anteriores. No existen rules.py, ranking.py ni correlation.py.

```powershell
# Desde b0_baseline. El parent de output-root debe existir; la carpeta final no.
.\.venv\Scripts\python.exe -I -m rca_b0 extract --input-root bundles/BUNDLE_OPACO --output-root reports/P7_1_B/NUEVA_EJECUCION
```

Sustituir BUNDLE_OPACO solo por una ruta del resumen neutral de publicación.
No se descubren incidentes ni se consultan mappings privados. La salida contiene
`facts.json` y `extraction_audit.json`; no se sobrescribe una carpeta existente ni
se escribe dentro de la entrada. Ver `schemas/FACTS_FORMAT.md`.

- Metrics: distribuciones por entidad/señal/fase, máscaras separadas de null y
  no finito, cuantiles lineales, std ddof=0 y cambios PRE/POST comparables. No
  anomaly score, tasas de counters ni percentiles globales de requests inventados.
- Logs: registros, contexto acotado y búsquedas literales versionadas; severidad
  y event IDs solo con columna/perfil declarados, sin clasificación de mecanismo.
- Traces: operaciones y parent-child observables; CLIENT/SERVER y status semantics
  solo bajo perfil técnico explícito. El perfil por defecto no inventa roles.
  Paired y CLIENT total son poblaciones distintas; gap solo por par y con unidad
  documentada compatible, nunca RTT o tiempo de red.

Opciones técnicas explícitas: `--batch-rows`, `--trace-role-column`,
`--trace-protocol grpc`, `--duration-unit-column`, `--log-severity-column` y
`--log-event-id-column`. Las columnas deben existir declaradas y con tipo correcto.
No son nuevos campos del manifest ni reglas diagnósticas. No deben suministrarse
a capturas cuya semántica no los sustente. La API también permite normalización
de operaciones `literal` o `grpc_prefix_v1` mediante `TraceProfile` versionado.

Los cuatro bundles actuales no declaran roles CLIENT/SERVER ni unidad física de
duration: se ejecutan sin overrides, se describen spans `unknown_role_total` y
relaciones padre/hijo, y pairing/gaps quedan `not_assessable`. Los tests artificiales
sí verifican el algoritmo completo con roles/unidades explícitos.

La lectura mantiene un snapshot completo verificado del archivo comprimido,
decodifica por lotes y **materializa la fuente completa** como Arrow/DataFrame.
Los cuantiles son exactos sobre muestras capturadas, no streaming de RAM constante.
Se miden batches, row groups, bytes Arrow/DataFrame, tiempos y working set/peak de
proceso Windows. Las cuotas siguen siendo cooperativas, no aislamiento OS.

No se cambiaron dependencias ni versión del contrato de entrada. La versión del
extractor/algoritmo y hashes del código se registran separadamente para reproducibilidad.

## Separación de herramientas

`src/rca_b0` no importa herramientas del publicador ni rutas privadas. `tools/` genera
solo fixtures y utilidades técnicas. El controlador real vive fuera del paquete,
en `experiment_controller/evaluator_private/P7_1_A/`; no se distribuye con el wheel.
Sus mappings, nombres originales y ancla temporal son privados, fuera de cada bundle.
El empaquetado selecciona únicamente `src/rca_b0*` y su recurso Schema.

Los seis diseños P7.0 quedan intactos. La instrucción actual P7.1-A v0.2 autoriza
smoke descriptivo real en Windows sin exigir Docker/ACL como gate; esto no revoca
la exigencia de aislamiento verificado antes de evaluación definitiva.
