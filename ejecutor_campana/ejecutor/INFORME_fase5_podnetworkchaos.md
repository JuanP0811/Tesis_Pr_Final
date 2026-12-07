# Informe fase 5: PodNetworkChaos y restauración por reinicios

Fecha: 2026-12-04. Versión: **0.5.0** (anterior: 0.4.2).

## Cambios realizados

* `runner.py`: después de borrar NetworkChaos, `_restore_podnetworkchaos`
  toma los nombres de los pods actuales con `app == entry.service` y sondea
  el inventario inyectado `other_chaos_list_provider`. Por cada registro
  PodNetworkChaos espera que tcs, ipsets e iptables estén vacíos/ausentes,
  o que el objeto desaparezca. Los vacíos se borran explícitamente.
  No se elimina un registro con reglas activas. El timeout lanza una excepción
  que captura el mismo `_restore`: evento `error_restauracion`, retorno False
  y sin registrar la restauración como completada.
* `cli.py`: `--podnetworkchaos-wait-seconds`, default 120. Sondeo fijo cada
  5 segundos mediante `clock.sleep`, último paso recortado al presupuesto.
  Se eligieron 120 segundos como margen acotado para reconciliación asíncrona
  de Chaos Mesh, consistente con el timeout de rollout existente. No es una
  garantía medida en el clúster real; puede ajustarse por campaña. Un presupuesto
  cero permite una consulta inmediata y falla si persisten reglas.
* Se reutiliza el provider completo existente, sin otra puerta hacia kubectl
  ni cambiar `restore_networkchaos`. `build_campaign` ya lo conecta a
  `other_chaos_objects`. La ausencia del provider falla explícitamente al
  restaurar red, en lugar de asumir que no hay reglas.
* `kubeclient.py`: `delete_podnetworkchaos(name, service)` exige un servicio
  de la allowlist, formato de nombre limitado y coincidencia exacta con un
  pod vivo cuyo `app` sea ese servicio, consultado mediante el mismo runner.
  Borra solo ese objeto, en el namespace del runner, con ignore-not-found.
* `hygiene.py`: predicado compartido `podnetworkchaos_has_rules` y filtro
  específico `no_residual_other_chaos`. Solo PodNetworkChaos vacío deja de
  bloquear; StressChaos, NetworkChaos y los demás Chaos mantienen sus reglas.
* `runtime.py`: confirmado por lectura y prueba que el inventario conservaba
  el spec completo. Ahora también completa kind a partir del CRD si no viene
  en el item; no reduce el contenido del objeto.
* `runner.py`: conserva el snapshot de higiene del intento y compara los
  contadores agregados de contenedores por nombre de pod objetivo al restaurar.
  CPU/memory/delay/loss con aumento disparan rollout_restart y esperan
  rollout_status. OOM/crashloop no añaden ese reinicio. La llamada desde el
  finally sigue usando dos argumentos para compatibilidad con dobles existentes;
  el tercer argumento opcional permite aportar un snapshot explícito.
* `_wait_separation` no necesitó cambios: una prueba ejecuta un caso con
  reinicio durante la exportación, recrea el pod durante el rollout genérico,
  ejecuta un segundo caso y comprueba que PRE empieza al menos 600 segundos
  después de la creación del pod nuevo.
* `__init__.py` y `CHANGELOG.md`: actualización de versión e historial dentro
  de `ejecutor/`. Las pruebas nuevas están en el árbol existente `tests/`.

## Higiene y verificador

La prueba de caso completo con un PodNetworkChaos vacío verifica restauración
correcta, `b_cluster_ok == True` y `contaminado == False` en la verdad privada.
El verificador `scripts/verificar_limpieza.py`, revisado sin modificarlo, no
enumera CRD ni interpreta spec: verifica evidencia privada de b_cluster y
recalcula temporalidad/señal. Por ello no contiene una segunda regla de
presencia de PodNetworkChaos que haya que corregir. La corrección se aplica
en la higiene que produce dicha evidencia.

## Pruebas nuevas por nombre

Todas en `tests/test_fase5.py`, clase `NetworkRestore`; subcasos no se cuentan
como pruebas independientes:

1. `test_active_rules_empty_after_polls_are_deleted_for_loss_and_delay`
2. `test_active_rules_timeout_uses_existing_error_path`
3. `test_empty_object_deleted_immediately`
4. `test_absent_object_does_not_fail_or_delete`
5. `test_multiple_target_pods_and_foreign_objects`
6. `test_delete_allowlist_checks_live_pod_and_target_label`
7. `test_delete_failure_is_restore_failure`
8. `test_hygiene_empty_passes_active_and_other_kinds_block`
9. `test_discovery_keeps_full_spec_and_supplies_missing_kind`
10. `test_empty_internal_object_allows_case_and_clean_cluster_evidence`
11. `test_target_restart_rolls_out_only_four_fault_types`
12. `test_no_increase_or_only_foreign_restart_does_not_roll_out`
13. `test_failed_restart_rollout_is_restore_failure`
14. `test_generic_rollout_new_pod_warms_up_in_next_case`

## Ejecuciones y resultado real

Comando de suite completa: `python -B -m unittest discover -s tests -q`.

| Ejecución | Resultado |
|---|---|
| Inicial completa, antes de editar | 188 pruebas, OK, 222.225 s |
| Dirigida inicial fase 5 | 13 pruebas, OK, 0.316 s |
| Dirigida fase 5 + fase 2, con prueba adicional | 40 pruebas, OK, 2.353 s |
| Primera completa tras cambios | 202 pruebas, 1 error de compatibilidad, 206.811 s |
| Completa definitiva tras corregir llamada | **202 pruebas, OK, 203.905 s** |

Una primera ejecución inicial con `-v` agotó el límite externo de 120 s;
no se contó como suite completa y se repitió con límite de 300 s.

El error intermedio fue en
`tests/test_oom_requests.py::TestOomRequests.test_printed_recovery_patch_restores_both_snapshot_fields`:
su lambda de `_restore` acepta dos argumentos. Se corrigió la llamada del
ejecutor, no la prueba. **No se modificó ninguna de las 188 pruebas existentes**
ni fue necesario cambiar una expectativa del comportamiento anterior.

Todas las ejecuciones usaron dobles: FakeExecutor, FakeClock y los ejecutables
falsos de la suite existente. No se ejecutó kubectl real ni una campaña real.

## Decisiones y limitaciones

* La excepción es exclusiva de PodNetworkChaos. PodIOChaos y PodHttpChaos
  siguen bloqueando por presencia: no hay evidencia en esta tarea sobre qué
  campos vacíos garantizan la ausencia de efectos para esos tipos. Las pruebas
  cubren explícitamente que no se generalice el permiso.
* La restauración inspecciona los pods actuales del servicio, como solicita la
  tarea. No borra registros de pods ajenos ni intenta adivinar identidades
  antiguas. Si el pod desaparece entre el sondeo y la validación del borrado,
  la allowlist rechaza la mutación y se informa fallo por el camino existente.
* El presupuesto limita las esperas de sondeo, no la duración de cada comando
  kubectl (el ejecutor de procesos mantiene su timeout existente).
* El contador es el agregado existente por nombre de pod. Un pod nuevo con
  contador mayor que cero también activa el reinicio conservador. No se puede
  reconstruir con el snapshot el historial de reinicios de pods ya eliminados.
* La semántica de vacío sigue exactamente los tres campos pedidos: campos
  ausentes, null o colecciones vacías no representan reglas activas; contenido
  no vacío sí bloquea. No se interpreta un esquema adicional de Chaos Mesh.
* No se comprobó contra un clúster real, conforme al alcance de la tarea.
