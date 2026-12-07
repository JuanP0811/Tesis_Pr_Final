# Informe histórico v0 — ejecutor de campaña (Online Boutique RCA)

**El cierre vigente de v1 (0.2.0) está en [INFORME_V1.md](INFORME_V1.md).**
Este informe se conserva como historial de v0; las brechas que enumera no
describen el estado actual del código. `_test_run_output.txt` es también de v0.

Build y pruebas 100% simulados. **No hubo acceso a un clúster Kubernetes
real en ningún momento de este trabajo.** Todo lo que sigue describe
código ejecutado contra dobles de prueba (`FakeExecutor`, `FakeClock`,
`FakeExporterRunner`), nunca contra `kubectl` ni `rca_exporter` reales.

## 1. Tabla de secciones del enunciado

| Sección del enunciado | Estado | Notas |
|---|---|---|
| Entorno fijo: comprobar contexto/namespace, endpoints, estado base, abortar si difiere | PARCIAL | `ejecutor estado` carga y muestra el estado base desde los YAML congelados (`ejecutor/baseline.py`, probado). La comparación contra kubectl *vivo* y la comprobación de Prometheus/Loki/Jaeger respondiendo están implementadas como funciones (`baseline_from_live_json`, hooks de `HygieneChecker`) pero **nunca se ejercitaron contra servicios/kubectl reales** porque no existen en este entorno. |
| Recetas de inyección (cpu, memory, oom, crashloop) | HECHO | `ejecutor/recipes.py` + `ejecutor/plan.py` (validación de combinaciones). Probado: comandos exactos generados y su inversa, con `FakeExecutor` (`tests/test_recipes.py`, `tests/test_kubeclient_allowlist.py`). Nombre único `inj-<case_id>` sin el tipo, verificado. |
| `t_inject` (ReplicaSet / StressChaos) | PARCIAL | Lógica implementada y probada (`ejecutor/tinject.py`, `tests/test_tinject.py`). La **forma exacta** del JSON de `kubectl get rs -o json` y `kubectl get stresschaos -o json` es un supuesto no verificado (ver sección 4). |
| Restauración garantizada (`finally`, excepción, `KeyboardInterrupt`, fallo detiene campaña) | HECHO | `ejecutor/runner.py`. Probado explícitamente: excepción durante exportación, `KeyboardInterrupt` durante la espera, fallo de restauración que lanza `RestoreFailed` e imprime comandos manuales (`tests/test_runner_integration.py::TestRunnerRestoreGuarantees`). |
| Higiene entre casos (pods Ready, sin StressChaos residual, regla 90min/77MiB currencyservice, asentamiento) | PARCIAL | Implementado en `ejecutor/hygiene.py` y conectado en `runner.py`. Probados los umbrales exactos (91min/78MiB sí dispara, 89min/70MiB no) y el bloqueo por StressChaos residual. **Simplificación declarada**: ante higiene no limpia el ejecutor aborta con `HygieneNotClean` en vez de esperar/reintentar en bucle; el enunciado sugiere una espera activa que no se implementó. El asentamiento se modela como una espera fija de `settle_after_ready_seconds` antes de cada inyección (aproximación razonable, no un cálculo real de "desde que todos están Ready"). |
| Guarda de Jaeger (`--jaeger-memory-guard`) antes de iniciar un caso | NO HECHO | El ejecutor delega la protección de memoria de Jaeger al propio exportador (que la implementa, según su README). El ejecutor **no hace una comprobación previa propia** de ese guard antes de decidir si inicia el caso; solo pasa el parámetro de línea de comandos al exportador. |
| Ventanas y exportación (pre/post/fault/export_delay/settle, secuencia completa, argv exacto) | HECHO | `ejecutor/exporter.py` + `ejecutor/runner.py`. Argv probado contra la forma documentada en `exportador_help.txt`/`exportador_README.md` (`--allow-unknown-window-cleanliness` solo en el primer caso sin otras inyecciones; `--other-injections` creciente). Verificación de código 0 + `manifest.json` probada; `export_fallido` sin reintento automático probado. |
| Identidad del caso y verdad PRIVADA (JSONL append+fsync, comandos aparte, sin tipo/servicio en consola/carpeta) | HECHO (con una excepción documentada) | `ejecutor/privatelog.py`, `ejecutor/commandlog.py`, `ejecutor/console.py`. Probado con un barrido real de la salida de consola y de los nombres de archivo de la carpeta de casos (`tests/test_runner_integration.py::TestNoLeakInConsoleAndCaseFolder`). **Excepción deliberada y documentada**: cuando la restauración falla, el enunciado exige imprimir "los comandos manuales exactos para restaurar", y esos comandos SÍ contienen servicio y variable (p.ej. `kubectl set env deployment/checkoutservice ... SHIPPING_SERVICE_ADDR=...`). Esto está en tensión directa con "ningún mensaje impreso... debe contener el tipo ni el servicio"; se resolvió priorizando poder restaurar a mano (requisito de seguridad operativa) sobre el anonimato en ese único camino de error, y se imprime fuera del filtro `console.cprint` a propósito. Ver `ejecutor/runner.py::_manual_restore_commands`. |
| Contaminación (a, b, c, d) | HECHO | `ejecutor/contamination.py`, probado unitariamente y en integración (reinicio de pod ajeno dentro de un caso real de `Campaign.run_case`). |
| Plan (`plan_spec.json` por defecto, semilla reproducible, ids por orden de ejecución, variable de crashloop con la misma semilla, validación de combinaciones) | HECHO | `ejecutor/plan.py`. 17 casos totales verificados; reproducibilidad de orden y de elección de variable con la misma semilla, probadas. Validación de combinaciones no soportadas (memory+currencyservice, crashloop+currencyservice, oom+otro servicio) probada. |
| Subcomandos y seguridad (`plan`/`run`/`restore`/`estado`, `--confirm-real` obligatorio, allowlist, `--resume`, `--dev-run --limit N`) | PARCIAL | Los 4 subcomandos existen y funcionan (demostrado con ejecuciones reales de la CLI, ver sección 3). El gate `--confirm-real` → código 2 sin tocar nada está probado. La allowlist de kubectl está probada exhaustivamente. `--resume` está probado a nivel de `Campaign`/`CampaignState`, pero el *camino real* de `run --confirm-real` (que debería invocar kubectl/exportador de verdad) existe solo como stub (`cmd_run`/`cmd_restore` imprimen "no soportado en este entorno" y retornan 1): **nunca se implementó el wiring completo de la CLI a `Campaign` con argumentos reales**, por falta de tiempo y porque no había forma de probarlo sin un clúster. Esto es la brecha más importante del proyecto. |
| Registro de ejecución en archivo (fases/códigos, sin tipo/servicio en la copia junto a los casos) | PARCIAL | El estado (`estado_campana.json`) y el log de comandos privados existen y se probaron. No se implementó un "log de ejecución" de archivo separado adicional al registro privado; se consideró cubierto por `estado_campana.json` + `<registro-privado>.comandos.log`, pero no hay un tercer archivo específico "sin tipo ni servicio... junto a los casos" como el enunciado sugiere explícitamente. |
| Pruebas (todos los escenarios listados) | HECHO en su mayoría, ver detalle | Ver sección 2. Cubiertos: orden aleatorio reproducible, ids por ejecución, allowlist, recetas exactas + inversas, restauración en `finally`/excepción/`KeyboardInterrupt`, fallo de restauración, higiene (90min/77MiB en los bordes 91/78 y 89/70), `t_inject` de ambas fuentes, `--other-injections` creciente, `export_fallido` sin repetir, contaminación por reinicio ajeno, reanudación tras interrupción, ausencia de tipo/servicio en consola y carpeta de casos, bloqueo sin `--confirm-real`. **No cubierto**: pruebas de la guarda de Jaeger propia del ejecutor (porque no se implementó, ver arriba), pruebas de punta a punta de la CLI real con `--confirm-real` (porque esa rama es un stub). |
| Cierre (README, CHANGELOG, versión, pruebas, informe) | HECHO | Este documento, `README.md`, `CHANGELOG.md`, `ejecutor/__init__.py` (`__version__ = "0.1.0"`). |

## 2. Resultado real de las pruebas (pegado literal)

Comando ejecutado en este entorno:

```
cd ejecutor_campana
python3 -B -m unittest discover -s tests -t . -v
```

Salida completa (73 pruebas, todas con dobles — ver `_test_run_output.txt`
en esta misma carpeta para el log completo con las trazas de consola
intermedias de los casos simulados):

```
test_restore_without_confirm_real_exits_2 (tests.test_cli_confirm_real.TestCliConfirmRealGate.test_restore_without_confirm_real_exits_2) ... ok
test_run_without_confirm_real_exits_2_and_prints_commands (tests.test_cli_confirm_real.TestCliConfirmRealGate.test_run_without_confirm_real_exits_2_and_prints_commands) ... ok
test_allows_clean_text (tests.test_console.TestConsoleSanitize.test_allows_clean_text) ... ok
test_case_insensitive (tests.test_console.TestConsoleSanitize.test_case_insensitive) ... ok
test_rejects_fault_type (tests.test_console.TestConsoleSanitize.test_rejects_fault_type) ... ok
test_rejects_sensitive_var_name (tests.test_console.TestConsoleSanitize.test_rejects_sensitive_var_name) ... ok
test_rejects_service_name (tests.test_console.TestConsoleSanitize.test_rejects_service_name) ... ok
test_foreign_pod_restart_is_contamination_a (tests.test_contamination.TestContamination.test_foreign_pod_restart_is_contamination_a) ... ok
test_injected_pod_restart_on_cpu_is_contamination_b (tests.test_contamination.TestContamination.test_injected_pod_restart_on_cpu_is_contamination_b) ... ok
test_injected_pod_restart_on_oom_is_not_b_contamination (tests.test_contamination.TestContamination.test_injected_pod_restart_on_oom_is_not_b_contamination) ... ok
test_no_contamination_when_clean (tests.test_contamination.TestContamination.test_no_contamination_when_clean) ... ok
test_not_ready_detection (tests.test_contamination.TestContamination.test_not_ready_detection) ... ok
test_pending_previous_restore_is_contamination_d (tests.test_contamination.TestContamination.test_pending_previous_restore_is_contamination_d) ... ok
test_restart_counts_extraction (tests.test_contamination.TestContamination.test_restart_counts_extraction) ... ok
test_unrelated_not_ready_pod_is_contamination_c (tests.test_contamination.TestContamination.test_unrelated_not_ready_pod_is_contamination_c) ... ok
test_build_argv_has_required_fields (tests.test_exporter.TestExporterClient.test_build_argv_has_required_fields) ... ok
test_export_fallido_when_manifest_missing (tests.test_exporter.TestExporterClient.test_export_fallido_when_manifest_missing) ... ok
test_export_fallido_when_nonzero_returncode (tests.test_exporter.TestExporterClient.test_export_fallido_when_nonzero_returncode) ... ok
test_export_ok_when_returncode_zero_and_manifest_exists (tests.test_exporter.TestExporterClient.test_export_ok_when_returncode_zero_and_manifest_exists) ... ok
test_other_injections_grows_with_each_case (tests.test_exporter.TestExporterClient.test_other_injections_grows_with_each_case) ... ok
test_all_running_ready_ok (tests.test_hygiene.TestHygiene.test_all_running_ready_ok) ... ok
test_currencyservice_rule_at_70_mib_does_not_trigger (tests.test_hygiene.TestHygiene.test_currencyservice_rule_at_70_mib_does_not_trigger) ... ok
test_currencyservice_rule_at_78_mib_triggers (tests.test_hygiene.TestHygiene.test_currencyservice_rule_at_78_mib_triggers) ... ok
test_currencyservice_rule_at_89_minutes_does_not_trigger (tests.test_hygiene.TestHygiene.test_currencyservice_rule_at_89_minutes_does_not_trigger) ... ok
test_currencyservice_rule_at_91_minutes_triggers (tests.test_hygiene.TestHygiene.test_currencyservice_rule_at_91_minutes_triggers) ... ok
test_detects_missing_required_label (tests.test_hygiene.TestHygiene.test_detects_missing_required_label) ... ok
test_detects_not_ready_pod (tests.test_hygiene.TestHygiene.test_detects_not_ready_pod) ... ok
test_no_residual_stresschaos (tests.test_hygiene.TestHygiene.test_no_residual_stresschaos) ... ok
test_settle_elapsed (tests.test_hygiene.TestHygiene.test_settle_elapsed) ... ok
test_apply_stresschaos_allowed_with_inj_prefix (tests.test_kubeclient_allowlist.TestAllowlist.test_apply_stresschaos_allowed_with_inj_prefix) ... ok
test_apply_stresschaos_requires_inj_prefix (tests.test_kubeclient_allowlist.TestAllowlist.test_apply_stresschaos_requires_inj_prefix) ... ok
test_delete_stresschaos_requires_inj_prefix (tests.test_kubeclient_allowlist.TestAllowlist.test_delete_stresschaos_requires_inj_prefix) ... ok
test_get_describe_logs_allowed (tests.test_kubeclient_allowlist.TestAllowlist.test_get_describe_logs_allowed) ... ok
test_patch_allowed_for_target_services (tests.test_kubeclient_allowlist.TestAllowlist.test_patch_allowed_for_target_services) ... ok
test_patch_rejects_non_target_service (tests.test_kubeclient_allowlist.TestAllowlist.test_patch_rejects_non_target_service) ... ok
test_raw_always_forbidden (tests.test_kubeclient_allowlist.TestAllowlist.test_raw_always_forbidden) ... ok
test_rollout_rejects_non_target_service (tests.test_kubeclient_allowlist.TestAllowlist.test_rollout_rejects_non_target_service) ... ok
test_set_env_rejects_non_target_service (tests.test_kubeclient_allowlist.TestAllowlist.test_set_env_rejects_non_target_service) ... ok
test_set_resources_rejects_non_target_service (tests.test_kubeclient_allowlist.TestAllowlist.test_set_resources_rejects_non_target_service) ... ok
test_case_ids_sequential_by_execution_order (tests.test_plan.TestPlan.test_case_ids_sequential_by_execution_order) ... ok
test_crashloop_var_chosen_from_allowed_set (tests.test_plan.TestPlan.test_crashloop_var_chosen_from_allowed_set) ... ok
test_crashloop_var_reproducible_with_seed (tests.test_plan.TestPlan.test_crashloop_var_reproducible_with_seed) ... ok
test_default_plan_has_17_cases (tests.test_plan.TestPlan.test_default_plan_has_17_cases) ... ok
test_dev_run_prefix (tests.test_plan.TestPlan.test_dev_run_prefix) ... ok
test_different_seed_likely_different_order (tests.test_plan.TestPlan.test_different_seed_likely_different_order) ... ok
test_rejects_crashloop_currencyservice (tests.test_plan.TestPlan.test_rejects_crashloop_currencyservice) ... ok
test_rejects_memory_currencyservice (tests.test_plan.TestPlan.test_rejects_memory_currencyservice) ... ok
test_rejects_oom_other_service (tests.test_plan.TestPlan.test_rejects_oom_other_service) ... ok
test_same_seed_same_order (tests.test_plan.TestPlan.test_same_seed_same_order) ... ok
test_cpu_inject_then_restore_commands (tests.test_recipes.TestRecipes.test_cpu_inject_then_restore_commands) ... ok
test_crashloop_inject_then_restore_inverse (tests.test_recipes.TestRecipes.test_crashloop_inject_then_restore_inverse) ... ok
test_memory_valid_only_checkout_and_productcatalog_by_recipe_doc (tests.test_recipes.TestRecipes.test_memory_valid_only_checkout_and_productcatalog_by_recipe_doc) ... ok
test_oom_inject_commands_then_restore_are_inverse (tests.test_recipes.TestRecipes.test_oom_inject_commands_then_restore_are_inverse) ... ok
test_render_cpu_manifest_has_unique_name_and_no_type_in_name (tests.test_recipes.TestRecipes.test_render_cpu_manifest_has_unique_name_and_no_type_in_name) ... ok
test_case_output_folder_has_no_type_or_service_in_filenames (tests.test_runner_integration.TestNoLeakInConsoleAndCaseFolder.test_case_output_folder_has_no_type_or_service_in_filenames) ... ok
test_console_output_has_no_type_or_service (tests.test_runner_integration.TestNoLeakInConsoleAndCaseFolder.test_console_output_has_no_type_or_service) ... ok
test_foreign_pod_restart_marks_contaminado (tests.test_runner_integration.TestRunnerContamination.test_foreign_pod_restart_marks_contaminado) ... ok
test_export_fallido_marks_case_without_retry (tests.test_runner_integration.TestRunnerExportFailure.test_export_fallido_marks_case_without_retry) ... ok
test_other_injections_grow_across_cases (tests.test_runner_integration.TestRunnerHappyPath.test_other_injections_grow_across_cases) ... ok
test_single_cpu_case_end_to_end (tests.test_runner_integration.TestRunnerHappyPath.test_single_cpu_case_end_to_end) ... ok
test_residual_stresschaos_blocks_injection (tests.test_runner_integration.TestRunnerHygiene.test_residual_stresschaos_blocks_injection) ... ok
test_restore_failure_raises_and_prints_manual_commands (tests.test_runner_integration.TestRunnerRestoreGuarantees.test_restore_failure_raises_and_prints_manual_commands) ... ok
test_restore_runs_in_finally_on_exception_during_export (tests.test_runner_integration.TestRunnerRestoreGuarantees.test_restore_runs_in_finally_on_exception_during_export) ... ok
test_restore_runs_on_keyboard_interrupt (tests.test_runner_integration.TestRunnerRestoreGuarantees.test_restore_runs_on_keyboard_interrupt) ... ok
test_resume_skips_completed_cases (tests.test_runner_integration.TestRunnerResume.test_resume_skips_completed_cases) ... ok
test_finish_case_export_fallido_not_in_export_completed (tests.test_state.TestState.test_finish_case_export_fallido_not_in_export_completed) ... ok
test_finish_case_records_completion_and_other_injection_time (tests.test_state.TestState.test_finish_case_records_completion_and_other_injection_time) ... ok
test_new_state_defaults (tests.test_state.TestState.test_new_state_defaults) ... ok
test_persist_and_reload (tests.test_state.TestState.test_persist_and_reload) ... ok
test_replicaset_picks_newest_after_command (tests.test_tinject.TestTInject.test_replicaset_picks_newest_after_command) ... ok
test_replicaset_raises_if_none_after (tests.test_tinject.TestTInject.test_replicaset_raises_if_none_after) ... ok
test_stresschaos_creation_timestamp (tests.test_tinject.TestTInject.test_stresschaos_creation_timestamp) ... ok
test_extracts_expected_fields_for_all_three_services (tests.test_yamlmini.TestYamlMiniOnFixtures.test_extracts_expected_fields_for_all_three_services) ... ok

----------------------------------------------------------------------
Ran 73 tests in 0.437s

OK
```

(Las trazas intermedias `[case-XXXX] fase=...` de los casos simulados que
aparecían entremezcladas en la consola real se omitieron de este bloque
para legibilidad; el archivo `_test_run_output.txt`, en esta misma carpeta,
conserva la salida íntegra sin editar de la misma ejecución.)

**Total: 73 pruebas, 73 pasaron, 0 fallaron, 0 errores.**

CLI ejercitada de verdad (no solo en unittest) en este entorno:

```
$ python3 -B -m ejecutor plan --seed 42 --plan-out _demo_plan.json
plan escrito: 17 casos -> _demo_plan.json

$ python3 -B -m ejecutor estado --campana-dir campana
checkoutservice: limits.cpu=200m limits.memory=128Mi strategy=RollingUpdate
currencyservice: limits.cpu=200m limits.memory=128Mi strategy=RollingUpdate
productcatalogservice: limits.cpu=200m limits.memory=128Mi strategy=RollingUpdate
estado base cargado correctamente (sin cluster real disponible para comparar en vivo).

$ python3 -B -m ejecutor run --plan _demo_plan.json --registro-privado _demo_priv/verdad.jsonl \
    --output-dir _demo_out --topology-file _demo_topo.txt --estado-out _demo_estado.json
[dry-run] run: se requiere --confirm-real para tocar el cluster.
Comandos que se ejecutarian:
  (higiene) kubectl get pods -n online-boutique -o json
  (por cada caso) kubectl apply/patch/set/rollout segun receta
  python -B -m rca_exporter ...
exit=2

$ python3 -B -m ejecutor restore
[dry-run] restore: se requiere --confirm-real para tocar el cluster.
Comandos que se ejecutarian:
  kubectl delete stresschaos inj-* -n online-boutique
  kubectl set resources deployment/currencyservice --limits=memory=128Mi
  kubectl patch deployment ... RollingUpdate
exit=2
```

## 3. Archivos creados (rutas absolutas)

Todo bajo `C:\Users\JPbau\OneDrive\Documents\Ultimo Semestre\Tesis\ejecutor_campana\`:

```
campana\checkoutservice_deployment.yaml          (copia de _inputs)
campana\currencyservice_deployment.yaml          (copia de _inputs)
campana\productcatalogservice_deployment.yaml    (copia de _inputs)
campana\parametros-campana.json                  (copia de _inputs)
infra\smoke-cpu-checkout.yaml                    (copia de _inputs)
infra\smoke-mem-checkout.yaml                    (copia de _inputs)

ejecutor\__init__.py
ejecutor\__main__.py
ejecutor\baseline.py
ejecutor\cli.py
ejecutor\clock.py
ejecutor\commandlog.py
ejecutor\console.py
ejecutor\contamination.py
ejecutor\exporter.py
ejecutor\hygiene.py
ejecutor\kubeclient.py
ejecutor\plan.py
ejecutor\privatelog.py
ejecutor\recipes.py
ejecutor\runner.py
ejecutor\state.py
ejecutor\tinject.py
ejecutor\yamlmini.py

tests\__init__.py
tests\test_cli_confirm_real.py
tests\test_console.py
tests\test_contamination.py
tests\test_exporter.py
tests\test_hygiene.py
tests\test_kubeclient_allowlist.py
tests\test_plan.py
tests\test_recipes.py
tests\test_runner_integration.py
tests\test_state.py
tests\test_tinject.py
tests\test_yamlmini.py

README.md
CHANGELOG.md
INFORME_FINAL.md          (este archivo)
_test_run_output.txt      (log íntegro de la corrida de pruebas citada arriba)
```

No se creó ni se modificó nada fuera de `ejecutor_campana\` (ni en
`evaluador\`, `agentes\`, `rca_blind_runs\`, `.env`, ni en `exportador\`
más allá de leer su README/ayuda, que ya estaban copiados a `_inputs\`).

## 4. Supuestos NO verificados contra un clúster real

Esta es la lista honesta de lo que el código asume sobre la forma de las
respuestas de `kubectl` y que **no pudo comprobarse** porque no hay
clúster disponible en este entorno:

1. **`kubectl get rs -l app=<servicio> -n online-boutique -o json`**: se
   asume que devuelve un objeto `List` con `items[]`, cada uno con
   `metadata.creationTimestamp` en RFC3339 UTC (`...Z`). Esto es el
   formato estándar documentado de la API de Kubernetes, pero no se
   ejecutó contra un `apps/v1.ReplicaSetList` real.
2. **`kubectl get stresschaos <nombre> -n online-boutique -o json`**: se
   asume la misma forma de objeto único con `metadata.creationTimestamp`,
   propia de cualquier CRD de Kubernetes. No se probó contra una
   instalación real de Chaos Mesh.
3. **`kubectl get pods -n online-boutique -o json`**: se asume
   `items[].status.phase`, `items[].status.conditions[]` (con
   `type: Ready`, `status: "True"/"False"`),
   `items[].status.containerStatuses[].restartCount` y
   `items[].metadata.labels.app`. Es la forma estándar documentada, pero
   tampoco se verificó contra un clúster real ni contra las particularidades
   de Docker Desktop Kubernetes.
4. **Consulta a Prometheus** para `container_memory_working_set_bytes` en
   la regla de higiene de `currencyservice`: el ejecutor solo define la
   interfaz (`prometheus_query: Callable[[str], float | None]`); la
   consulta HTTP real a `/api/v1/query` **no se implementó** (se dejó como
   responsabilidad de quien conecte el programa a un Prometheus real). Es
   una brecha explícita, no solo un supuesto.
5. **Camino real de `run --confirm-real` y `restore --confirm-real`**: el
   CLI reconoce la bandera y bloquea sin ella (probado), pero el cableado
   completo que construiría un `Campaign` real con `KubectlRunner` usando
   `SubprocessExecutor`, cargaría el plan, y llamaría a
   `rca_exporter` de verdad **no se implementó**; `cmd_run`/`cmd_restore`
   en `ejecutor/cli.py` son stubs que informan que esa rama no está
   soportada en este entorno. Esta es la brecha más importante del
   proyecto: todo el *motor* (`Campaign`, recetas, higiene, contaminación,
   exportador) está construido y probado, pero la CLI no lo invoca todavía
   con parámetros reales de producción.
6. **Guarda de Jaeger propia del ejecutor** (antes de iniciar un caso): no
   implementada (ver tabla de la sección 1); se delega enteramente al
   exportador.
7. **Formato exacto de salida de `kubectl patch`/`kubectl set env`/`kubectl
   set resources`/`kubectl rollout status`**: el código no parsea su
   salida (solo le importa el código de retorno para `rollout status`),
   así que el riesgo aquí es menor, pero tampoco se ejecutaron nunca estos
   comandos contra un clúster real.

## 5. Resumen de lo NO HECHO o PARCIAL

* Camino real de `run`/`restore` con `--confirm-real` (CLI → `Campaign`
  con ejecutores reales): **NO HECHO**, solo stub.
* Consulta HTTP real a Prometheus para la regla de higiene de
  `currencyservice`: **NO HECHO** (solo la interfaz).
* Guarda de Jaeger propia del ejecutor antes de iniciar un caso: **NO
  HECHO** (se delega al exportador).
* Espera activa/reintento cuando la higiene no está limpia: **NO HECHO**
  (se aborta con `HygieneNotClean` en vez de esperar en bucle).
* Cálculo real de "settle_after_ready_seconds desde que todos los pods
  están Ready": **PARCIAL** (se aproximó con una espera fija antes de cada
  inyección).
* Un tercer archivo de "registro de ejecución" explícitamente separado del
  registro privado y del log de comandos: **PARCIAL** (se consideró
  cubierto por `estado_campana.json` + el log de comandos, pero no hay un
  archivo adicional con ese nombre/propósito exacto).
* Todos los supuestos de forma de JSON de `kubectl` listados en la
  sección 4: **NO VERIFICADOS** contra un clúster real.
