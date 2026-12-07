# Informe: corrección de verificar_limpieza

## Causa raíz exacta

1. `metric_values()` solo entendía series PRE ya recortadas bajo
   `services[servicio].PRE.metrica` o `services[servicio].metrica.PRE`.
   El esquema exportado descrito en la tarea contiene las series completas bajo
   `services[servicio].series`, con grupos de etiquetas y `points`.
   Por ello se producía `KeyError` y se marcaban combinaciones válidas como
   `:sin_datos`, causando discrepancias en (c).
2. El bucle de (c) exigía siempre CPU y memoria. No aplicaba la exclusión
   deliberada de memoria de `currencyservice` que mantiene el runner.
3. La banda se calculaba mediante una implementación duplicada, susceptible de
   divergir de la definición del runner, incluso en redondeos de percentiles.

## Cambios realizados

En `scripts/verificar_limpieza.py`:

- Lectura del esquema exportado: `cpu` → `cpu_usage_cores`, `mem` →
  `memory_working_set_bytes`.
- Concatenación de puntos de todos los grupos y filtrado exclusivo de PRE con
  `window.start <= timestamp_unix < window.t_inject`. Se incluye el inicio y
  se excluye el instante de inyección; no se infieren límites desde los puntos
  ni desde los argumentos de la comprobación temporal.
- Compatibilidad con ambas formas antiguas, con números, pares o contenedor
  `values`. Si existe `series`, un error en ese esquema no se oculta usando
  datos alternativos del esquema antiguo.
- Validación de ventana, grupos y puntos. Métricas requeridas ausentes, vacías
  o sin puntos PRE siguen produciendo `:sin_datos`; valores PRE no finitos o
  fuera de banda tampoco pasan la guarda.
- Importación y uso directo de `SIGNAL_METRICS_BY_SERVICE` desde
  `ejecutor.runner`: `currencyservice/mem` no se lee ni se añade a chequeos,
  aunque falten tanto su serie como su línea base. CPU sigue siendo obligatoria.
- Importación y uso de `band_from_baseline` e `in_band` desde
  `ejecutor.signal_check`, eliminando la aritmética duplicada.
- Soporte de los imports al invocar directamente el archivo desde la CLI.
- Docstring actualizado al esquema admitido.

La lógica temporal (a) permanece idéntica, al igual que la comparación del
bloque privado después del recálculo. No se identificó un problema adicional
demostrado de (a) durante esta tarea. No se modificó ningún módulo de `ejecutor/`.

## Fixtures y pruebas nuevas

`scripts/tests/fixtures/metrics_real_schema.json` es completamente sintético:
tres servicios, varios grupos de etiquetas, puntos PRE dentro de banda y puntos
fuera de banda anteriores a la ventana y en POST. No se copiaron datos del clúster.

Pruebas de `scripts/tests/test_verificar_limpieza.py`:

| Clase | Nombre | Cobertura |
|---|---|---|
| MetricValuesTests | `test_real_schema_uses_explicit_half_open_window_and_all_groups` | Mapeo CPU/mem, límites PRE y concatenación de grupos. |
| MetricValuesTests | `test_legacy_pre_metric_and_metric_pre` | Ambas estructuras antiguas, con/sin `services`, pares y `values`. |
| SignalTests | `test_all_three_services_in_band` | Tres servicios válidos, incluido CPU de currency. |
| SignalTests | `test_checkout_memory_outside_in_second_group` | Detección de memoria fuera de banda en otro grupo. |
| SignalTests | `test_currency_memory_never_evaluated` | Memoria extrema o inválida, sin línea base de memoria, no entra en los resultados. |
| SignalTests | `test_currency_cpu_is_required` | La excepción no elimina la obligación de CPU. |
| SignalTests | `test_required_metric_missing_empty_or_without_pre_fails_closed` | Serie requerida ausente, lista vacía, puntos vacíos o solo POST. |
| SignalTests | `test_invalid_window_fails_closed_without_legacy_fallback` | Límites ausentes, inválidos o invertidos. |
| SignalTests | `test_nonfinite_pre_value_fails_closed` | NaN, infinito y valores no numéricos. |
| SignalTests | `test_uses_shared_band_and_policy` | Uso de las funciones compartidas, cinco combinaciones y diez lecturas. |
| ExportTests | `test_three_case_cli_export_has_zero_discrepancies` | Subproceso de la CLI real sobre tres exports sintéticos. |
| ExportTests | `test_bad_or_missing_required_metric_causes_discrepancy` | Una serie requerida adulterada o eliminada discrepa de la limpieza guardada. |

El constructor `build_export()` escribe los bloques `limpieza.json` mediante
expectativas literales, sin calcularlos con el verificador. El export de tres
casos queda en `scripts/tests/artifacts/export_demo/`:

- `synthetic-1`: los tres servicios dentro de banda.
- `synthetic-2`: memoria de currency a `1e12`, deliberadamente fuera de banda.
- `synthetic-3`: serie de memoria de currency completamente ausente.

Los tres deben ser limpios. La separación esperada de los casos segundo y
tercero es 1140 segundos, con mínimo exigido de 420 segundos.

## Ejecución y resultados

Comando ejecutado desde la raíz, con salida registrada en
`scripts/tests/artifacts/suite_results.txt`:

```bash
python -B scripts/tests/run_suite.py
```

Resultado final: **13 pruebas, 0 fallos, 0 errores, OK** (0.632 s).
Incluye toda la suite nueva de `scripts/tests/` y la regresión previa existente
`tests.test_fase2.Phase2.test_verifier_recalculates_and_detects_forgery`, que
también pasó. Antes de esta tarea no había pruebas en `scripts/`.

El lanzador sitúa los temporales de esa regresión dentro de
`scripts/tests/artifacts/tmp/` y desactiva la escritura de bytecode, también en
subprocesos. La regresión utiliza dobles locales y reloj virtual.

La prueba de punta a punta ejecutó mediante `subprocess.run` el equivalente a:

```bash
python -B scripts/verificar_limpieza.py scripts/tests/artifacts/export_demo/export --truth-log scripts/tests/artifacts/export_demo/truth.jsonl --baseline scripts/tests/artifacts/export_demo/baseline.json --private-dir scripts/tests/artifacts/export_demo/private --report-dir scripts/tests/artifacts/export_demo/reports
```

Resultado: **código 0; 3 casos limpios; 0 discrepancias; `c_senal_ok=true`
en los tres casos; ninguna métrica fuera de banda en los resultados**.
Evidencia: `scripts/tests/artifacts/export_demo/reports/informe_limpieza_v2.json`
y su versión Markdown. Los controles negativos detectaron las discrepancias
esperadas de `c_senal` y de `metricas_fuera_de_banda`.

No se ejecutó el verificador contra datos reales ni contra `C:/rca_runs/`.
No se hicieron consultas de red ni operaciones de clúster.

## Alcance y comprobación de archivos

El directorio no es un repositorio Git. Para comprobar el alcance se guardó un
inventario SHA-256 antes de modificar el verificador y se comparó después:

```bash
python -B scripts/tests/audit_scope.py before
python -B scripts/tests/audit_scope.py after
```

Evidencias:

- `scripts/tests/scope_before.json`: hashes iniciales de los 259 archivos
  fuera de `scripts/` y texto original del verificador.
- `scripts/tests/scope_after.json`: listado de archivos de `scripts/` y
  diferencias externas observadas.
- `scripts/tests/verificar_limpieza.diff`: diff del verificador; permite
  comprobar que no cambia el bloque temporal de `recalculate()`.

**Todas las escrituras realizadas por las ediciones y pruebas de esta tarea
están dentro de `scripts/`.** No se editaron `ejecutor/`, `infra/`, `.env` ni
otros paquetes o archivos externos. Los archivos creados son el informe,
las pruebas, el fixture, los lanzadores y sus evidencias, todos bajo `scripts/`.

El inventario detectó una única diferencia externa: `out_fix_verificar.jsonl`.
Su contenido se comprobó en lectura: es el registro automático de esta misma
sesión de OpenCode (`step_start`, `tool_use`, `step_finish`, con la lectura inicial
de la tarea). El proceso que registra la sesión lo actualiza automáticamente;
ninguna edición ni prueba escribe ese archivo. Por transparencia el auditor
conserva esa diferencia y devuelve código 1, en vez de declarar una igualdad
total falsa. **Los otros 258 archivos externos mantuvieron sus hashes**,
incluidos los de `ejecutor/`. No se modificó ni restauró el log automático.

## Limitaciones residuales

- La búsqueda local no encontró archivos `metrics.json` anteriores a esta
  tarea. `tests/fixtures_reales/` solo contenía un fixture de pods. Por ello no
  fue posible confirmar el mapeo contra más fixtures de métricas reales:
  se implementó el mapeo documentado en la evidencia de la tarea y se probó
  con tres servicios y tres casos sintéticos. No se accedió al export real ni
  a otras rutas para suplir esa ausencia.
- El esquema exportado se recorta explícitamente a PRE porque es el único
  intervalo requerido por (c); el lector antiguo sigue suponiendo PRE ya recortado.
- No se hizo una validación adicional de campaña real ni se alteró (a).

## Seguimiento — Tarea 2: guarda sobre el tramo final PRE

### Hallazgo y causa raíz exacta

El orquestador informó que, con el export real de `case-2001`, el verificador
anterior discrepaba en `productcatalogservice/mem`, aunque el `c_senal` del
runner era OK y no tenía métricas fuera de banda. Ese resultado real previo
es evidencia comunicada en la tarea, no una ejecución realizada en esta sesión.

La causa comprobada en el código era `any(not in_band(v, band) for v in values)`:
se rechazaba **cualquier** muestra fuera de banda de toda PRE. Ni siquiera se
limitaba a rachas de tres muestras fuera. Además, el lector concatenaba grupos
sin ordenar globalmente sus timestamps. El runner, en cambio, reinicia su
contador ante una lectura fuera y sigue esperando hasta lograr N lecturas
consecutivas dentro de banda para todas las métricas exigidas.

Se comprobó en lectura `ejecutor/runner.py::_signal`: no pasa un valor de
`consecutive_required`. Por tanto usa el default **3** de
`ejecutor/signal_check.py::wait_for_steady_state`. El verificador obtiene ese
default directamente mediante `inspect.signature` de la función importada,
sin ejecutar el sondeo ni duplicar el número de producción.

### Cambio de regla

- `metric_values()` conserva los timestamps y ordena los puntos globalmente
  entre todos los grupos, después de recortar a `[window.start, window.t_inject)`.
  También ordena las listas antiguas de pares temporales. Las listas antiguas
  sin timestamps conservan su orden suministrado.
- `recalculate()` exige que **los últimos N puntos** de cada servicio/métrica
  requerida estén dentro de banda. Las muestras numéricas fuera de banda
  anteriores a ese tramo ya no invalidan (c).
- Con menos de N puntos, la métrica falla cerrado y se reporta con
  `:sin_datos`. Una muestra final fuera de banda se reporta con el nombre de
  servicio/métrica, como antes. Todos los servicios/métricas exigidos deben pasar.
- N está expuesto como `consecutive_required` en `recalculate()` y `verify()`,
  y como `--consecutive-required` en la CLI, con el default compartido del runner.
  Se rechazan valores no positivos en la CLI y parámetros no enteros positivos
  en el recálculo.
- Se conserva `SIGNAL_METRICS_BY_SERVICE`, incluida la exclusión de memoria
  de currency, y las funciones compartidas de bandas. La lógica (a) no cambia.

### Fixture sintético y pruebas ejecutadas

Nuevo fixture `scripts/tests/fixtures/pre_recovery.json`: memoria de
productcatalog con tres muestras iniciales a 1000 (fuera de la banda [90, 110])
y tres finales a 105/100/100 dentro de banda. Sus puntos y grupos están
deliberadamente desordenados para comprobar el orden temporal global.

Antes de corregir el verificador se ejecutó:

```bash
python -B -m unittest scripts.tests.test_verificar_limpieza.SignalTests.test_initial_outside_streak_then_clean_tail_is_ok scripts.tests.test_verificar_limpieza.SignalTests.test_insufficient_required_points_fail_closed -v
```

Resultado previo: **2 pruebas ejecutadas, 3 fallos de aserción** (dos en
subtests). El fixture recuperado daba `c_senal_ok=False` con
`productcatalogservice/mem`; las series de una y dos muestras pasaban
incorrectamente. Después de la corrección, esas pruebas pasan.

Pruebas nuevas añadidas en `scripts/tests/test_verificar_limpieza.py`:

| Prueba | Resultado comprobado |
|---|---|
| `test_initial_outside_streak_then_clean_tail_is_ok` | Racha inicial fuera, tres puntos finales limpios: `c_senal_ok=True`, lista de métricas fuera vacía. |
| `test_each_position_in_final_three_must_be_in_band` | Una muestra fuera en cada una de las tres posiciones finales: (c) falla aunque lo anterior esté limpio. |
| `test_insufficient_required_points_fail_closed` | Una o dos muestras de una métrica requerida: (c) falla cerrado. |
| `test_consecutive_required_matches_runner_and_is_configurable` | Default de producción 3; N=2 permite dos finales limpios; N=4 falla por datos insuficientes. |
| `test_invalid_consecutive_required_is_rejected` | Rechazo de cero, negativo, fraccionario y booleano. |
| `test_legacy_timestamped_points_are_sorted` | Orden temporal del esquema antiguo con pares. |
| `test_recovery_export_and_cli_consecutive_parameter` | Export sintético recuperado sin discrepancias; la CLI con N=4 falla cerrado y detecta discrepancia. |

Se actualizó el fixture previo `metrics_real_schema.json` de dos a tres
muestras PRE válidas por métrica: dos ya no bastan bajo la regla exigida.
La prueba de otro grupo de etiquetas coloca ahora su muestra fuera de banda
en el tramo final. Las pruebas previas de esquema real, currency y detección
de discrepancias siguen pasando.

Suite completa ejecutada:

```bash
python -B scripts/tests/run_suite.py
```

**20 pruebas, 0 fallos, 0 errores, OK (1.999 s)**: 19 pruebas de `scripts/tests/`
y la regresión previa `tests.test_fase2.Phase2.test_verifier_recalculates_and_detects_forgery`.
Salida conservada en `scripts/tests/artifacts/suite_results.txt`.
El export CLI sintético de tres casos sigue dando código 0 y cero discrepancias.
El `case-2001` impreso por la regresión es un caso simulado con dobles locales
y reloj virtual; no es una validación de la campaña real.

### Estado de la verificación real de case-2001

**Pendiente del orquestador.** En esta sesión no se ejecutó la verificación
contra el export real, no se leyó `C:/rca_runs/` ni se accedió a rutas fuera
de este directorio. No se declara resuelta la discrepancia real por una
ejecución inexistente: lo confirmado aquí es la reproducción y corrección
sintética del fallo con la forma solicitada.

### Alcance de escrituras y auditoría

Todas las ediciones y escrituras de pruebas de este seguimiento se realizaron
en `scripts/`. **No se modificó `ejecutor/` ni otro archivo fuera de `scripts/`.**
Los imports del ejecutor se hicieron con bytecode desactivado (`python -B`),
y los temporales y subprocesos de la suite se mantienen dentro de `scripts/`.

Se añadió `--task2` al auditor para conservar las evidencias de la tarea previa:

```bash
python -B scripts/tests/audit_scope.py before --task2
python -B scripts/tests/audit_scope.py after --task2
```

El inventario comparó **264 archivos externos**: los **263 restantes conservaron
sus hashes**, incluidos todos los de `ejecutor/`. La única diferencia fue
`out_fix_verificar2b.jsonl`, identificado en lectura como el registro automático
de esta sesión (incluye la lectura inicial de la tarea). No fue escrito por
las ediciones ni por las pruebas. El auditor devuelve código 1 al observar
esa diferencia y no la oculta. Evidencias nuevas:
`scripts/tests/scope_before_task2.json`, `scripts/tests/scope_after_task2.json`
y `scripts/tests/verificar_limpieza_task2.diff`.
