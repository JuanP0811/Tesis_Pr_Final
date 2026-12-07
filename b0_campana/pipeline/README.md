# Orquestador B0 1.1.0

**Hay un solo B0, con todas sus reglas, y su método oficial es `b0`.** El motor es `mm` y el flujo completo es `drive → mm → official`. El driver prepara métricas y Kubernetes; MM integra esas evidencias con trazas y topología. `diagnose` solo aporta funciones auxiliares de `b0_diagnose.rules`: no se ejecuta como capa de diagnóstico. **La precedencia temporal de DTF no forma parte de B0.**

## Entradas, reglas y decisión de B0

El driver consume los casos mediante su contrato congelado. MM lee las decisiones y hallazgos métricos de `pilot/<case>/`, la evidencia estructurada `k8s/<case>.json`, la predicción intermedia del driver, y `traces_agg.json`, `missing_signals.json` y `manifest.json` de cada caso. La única topología de este pipeline es `mm/topology/topologia.txt`, validada por MM contra su perfil y el manifest.

- **A:** máximo entre grado métrico elegible y grado de latencia de trazas entrantes. TR-LAT requiere al menos 30 llamadas PRE y POST, aumento de p90 de al menos 1 ms y efecto simétrico ≥ 1/5 (grados por cortes 1/5, 2/5 y 3/5).
- **F:** evidencia estructurada Kubernetes (K1–K5) y/o errores de trazas, limitada a 1. TR-ERR requiere incremento de tasa ≥ 1/20 y al menos 3 errores POST, con muestra suficiente.
- **T:** latencia propia detectada por TR-LAT; limitada a 1. No es precedencia temporal.
- **D:** apoyo topológico de un caller con arista observada degradada y evidencia propia débil (A≤1, F=0, T=0), para un servicio evaluable con A>0 o F=1; limitada a 1. No es una regla temporal de DTF.
- Elegibilidad: A>0 o F>0. Prioridad: `10A + 3F + 2T + D` (máximo 36). Sondas `grpc.health.v1.Health` excluidas; trazas no disponibles, parciales o no fiables no aportan evidencia. Ausencia de evidencia no equivale a salud.
- Tipos, por precedencia: `oom_killed`, `crash_loop`, `memory`, `cpu`, `network_loss`, `network_delay`. Los de red son residuales respecto a los cuatro anteriores; pérdida usa errores de trazas y demora usa latencia sin errores. Sin evidencia de tipo: `unknown`.
- Se conservan **bandas por puntuación, sin desempate**. Banda superior única: `diagnosed` si hay tipo, `localized_only` si no. Empate superior o ausencia de candidatos: `abstained`. Orden lexicográfico dentro de una banda solo serializa; no expresa prioridad. La confianza es prioridad normalizada, no probabilidad.

**Limitación conocida de latencia:** la regla de trazas puede producir falsos positivos en ventanas sin fallo. Se observó en un caso dev sin fallo: **1 de 15 aristas**, con **+1,6 ms en p90**, p50 casi sin cambio y **~55 llamadas**. Es una limitación conocida, **no corregida a propósito**. Esta observación es la comunicada por el investigador; la entrega no vuelve a ejecutar ese caso ni modifica los umbrales.

Solo biblioteca estándar. La raíz se calcula desde `__file__`. Los comandos siguientes se ejecutan desde `b0_campana/pipeline/` con el intérprete del proyecto; el padre de cada archivo de salida debe existir.

## Procedimiento exacto de campaña

1. Finalizar el código y los perfiles antes de evaluar. Crear el congelado único, que no depende de ninguna ejecución:

   ```text
    ../.venv/Scripts/python.exe -B -m b0_pipeline freeze create --out FREEZE_PIPELINE_1_1_0.json
   ```

2. Verificarlo:

   ```text
    ../.venv/Scripts/python.exe -B -m b0_pipeline freeze verify --freeze FREEZE_PIPELINE_1_1_0.json
   ```

    Debe devolver `{"status": "OK"}` con exit 0. `create` es create-only: si el archivo existe devuelve exit 2. No se crea si falla la verificación del congelado base. El antiguo `../FREEZE_B0.json` se conserva: el investigador debe elegir un nombre nuevo para el congelado 1.1.0.

3. Preparar **un directorio WORK existente y completamente vacío** y una raíz CASES existente. Sustituir `CASES` y `WORK` por sus rutas. Lanzar todo B0 con un comando:

   ```text
    ../.venv/Scripts/python.exe -B -m b0_pipeline run --mode campaign --cases-root CASES --work-root WORK --freeze FREEZE_PIPELINE_1_1_0.json
   ```

   Se verifica el congelado único antes de escribir en WORK. El driver recibe además `--freeze ../FREEZE.json`. La selección de los 29 casos y su validación pertenecen al driver congelado; campaña rechaza `--cases`.

Para desarrollo:

```text
../.venv/Scripts/python.exe -B -m b0_pipeline run --mode dev --cases-root CASES --work-root WORK
../.venv/Scripts/python.exe -B -m b0_pipeline run --mode dev --cases-root CASES --work-root WORK --cases caso_01,caso_02
```

El congelado es opcional en desarrollo; si se proporciona, se verifica. Cada ejecución necesita su propio WORK vacío. No hay reintentos, borrado ni reanudación. Las raíces CASES y WORK deben ser distintas y no estar anidadas.

## Salidas

```text
WORK/
  convert/                       # driver, sin cambios
  jobs/
  pilot/
  k8s/
  predictions/*.prediction.json
  driver_log.jsonl
  summary.json
  predictions_aggregate.json
  diagnoses_mm/
    diagnoses/
    results/<case>.result_b0.json
    diagnoses_aggregate.json
    mm_components.json
  official/
    online__<case>__b0__r1/result.json
    index.json
  pipeline_log.json
  pipeline_summary.json
```

MM recibe un directorio de salida todavía inexistente. La publicación oficial añade `execution_id` y presenta `b0_variant` como `b0` si ese campo existe; mantiene el formato y el resto del contenido, sin recalcular el diagnóstico. Los archivos originales de MM conservan su identificación interna. El índice ordenado registra identificador, caso, estado del diagnóstico, abstención y SHA-256 del archivo publicado. Los casos esperados se toman de `summary.json` del driver. Una ausencia queda como `MISSING_RESULT` sin fabricar un resultado.

**Compatibilidad con agentes:** el layout `online__<case>__b0__r1/result.json` imita el de los agentes, pero el evaluador online de los agentes exige `config_hash` y `prompt_hashes` de LLM que B0 no tiene, así que no lo ingiere tal cual. El `config_hash` que ya genera MM identifica su perfil determinista, no una configuración LLM.

La cronología de especificación del motor multimodal después de conocer resultados agregados anteriores está en `../HISTORIAL_VERSIONES.md`.

## Referencia de ablación

`pipeline_summary.json` contiene `b0`, copiado de los `counts` de `diagnoses_mm/diagnoses_aggregate.json` (`diagnosed`, `localized_only`, `abstained`), y `ablation_reference`. Esta última ofrece `metrics_only` y `metrics_plus_k8s`, calculadas respectivamente desde las variantes **internas del driver** `b0_core` y `b0_k8s` en `predictions/*.prediction.json`, con la nota fija **«referencia de ablación; no es una versión de B0»**.

Cada referencia cuenta `with_candidate`, `tie_abstention` y `no_candidates`. No es otro producto B0, no genera resultados oficiales adicionales, no cubre las reglas multimodales ni los tipos completos y no sustituye una evaluación científica. La precedencia temporal queda fuera tanto de B0 como de estas referencias.

## Resumen, errores y determinismo

- CLI `run`: stdout contiene solo el resumen JSON canónico. Exit 0 exclusivamente para `COMPLETED`; exit 2 para `FAILED`, `PARTIAL` o validación rechazada.
- Cualquier exit no cero de un hijo detiene inmediatamente el flujo: `FAILED`, `failed_step`, exit original, registros de los pasos ejecutados y artefactos ya producidos conservados. Un timeout o fallo de lanzamiento se convierte en exit 2.
- Si todos los hijos devuelven cero pero sus aggregates declaran `failed_cases`, o falta un resultado oficial, el estado es `PARTIAL` y exit 2. Se listan los fallos y se conservan los demás resultados.
- **Precedencia A3.2/A3.5:** ante exit 2 y `failed_cases` simultáneos prevalece la parada inmediata `FAILED` de A3.2; los fallos declarados disponibles se incluyen también en el resumen. No se ejecuta `official` después de un hijo fallido.
- Las referencias usan `selected_service` y `TOP_PRIORITY_TIE`; los conteos B0 se copian del aggregate de MM. `cases_total` cuenta los casos declarados por el driver. Versiones listadas: `core`, `k8s`, `convert`, `combine`, `drive`, `diagnose_lib`, `mm`, `pipeline`.
- JSON ordenado, UTF-8, indentación 2, sin NaN, con salto final; sin relojes ni rutas absolutas en los registros propios. Argumentos con `<ROOT>`, `<WORK>`, `<CASES>`; el módulo ejecutable de MM se registra como `<MODULE:mm>` (resuelto mediante `packages.mm` del perfil), para no publicar su nombre interno como producto. Los argumentos reales del subproceso no cambian. Se conservan solo hashes de stdout/stderr, nunca sus textos. Para `official`, que no tiene streams de proceso, son los hashes del texto vacío.
- El entorno del hijo contiene únicamente `PATH`, `SYSTEMROOT` (cuando existen), `PYTHONHASHSEED=0` y `PYTHONDONTWRITEBYTECODE=1`. No se usa shell. Timeout por hijo: 3600 segundos, incluido en el perfil.

Las validaciones previas fallidas no escriben resúmenes en WORK. La CLI emite un error genérico sin copiar rutas o mensajes internos. Los archivos de los hijos se conservan como fueron producidos; la determinación byte a byte del resumen presupone las mismas salidas de los hijos y las mismas versiones/congelado.

## Cobertura del congelado único

Incluye todos los `.py` de `pipeline/b0_pipeline/`, `diagnose/b0_diagnose/` (biblioteca) y `mm/b0_mm/`; los hashes de perfil `pipeline`, `diagnose_lib` y `mm`; el hash de `mm/topology/topologia.txt`; el SHA-256 de `FREEZE.json`, `REGLAS_EVALUACION_B0.md` y `ANEXO_EVALUACION_B0.md`; y el resultado OK de `b0_drive freeze verify`. Esa verificación base cubre core/K8s/conversión/combinador/driver y reglas según su contrato existente. `verify` recomputa todo y compara. Se excluyen el código y la topología DTF, `FREEZE_DIAG.json` y `FREEZE_DTF.json`.

No cubre datos de entrada, salidas de una ejecución, entorno completo del sistema, dependencias instaladas, README/tests/informes ni integración con el evaluador online. No hay acceso a red o clúster desde el orquestador; invoca los contratos locales existentes. No cambia las reglas científicas ni los paquetes previos. El flujo real y los 29 casos no se ejecutaron como parte de esta entrega: la verificación emplea pasos simulados y árboles temporales de código.

## Pruebas

```text
../.venv/Scripts/python.exe -B -m unittest discover -s tests -t . -v
```

Los temporales se crean con `tempfile.mkdtemp(dir=...)` bajo `pipeline/tests/_tmp/` y se eliminan al terminar. Los árboles de congelado contienen copias de código y archivos auxiliares sintéticos. La suite compara hashes de los `.py` de los otros ocho directorios antes/después y prueba alteraciones exclusivamente sobre las copias. Véase `INFORME_pipeline.md` para el recuento realmente ejecutado y las limitaciones.
