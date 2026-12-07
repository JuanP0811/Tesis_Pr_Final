# CHANGELOG del ejecutor

## 0.5.0 (2026-12-04)

* Restauración delay/loss: sondea el inventario completo de PodNetworkChaos
  de los pods objetivo, espera reglas vacías y elimina los registros vacíos.
  `--podnetworkchaos-wait-seconds` configura el presupuesto (120 s; paso 5 s).
  Agotarlo con reglas activas usa el camino existente `error_restauracion`.
* Borrado de PodNetworkChaos limitado a un nombre DNS válido que corresponda
  a un pod vivo con etiqueta app del servicio objetivo, comprobado por kubectl.
* Higiene ignora solo PodNetworkChaos sin tcs/ipsets/iptables activos.
  Descubrimiento conserva spec completo y completa kind desde el CRD.
* CPU/memory/delay/loss recrean el pod mediante rollout si aumentó restartCount
  desde el snapshot inicial; esperan rollout_status. OOM/crashloop no duplican
  el reinicio. El piso de calentamiento de fase 4 conserva su lógica.
* Pruebas y resultados: `INFORME_fase5_podnetworkchaos.md`.

## 0.4.2 (2026-12-03)

* Señal (c): `mem` acepta valores finitos menores o iguales al techo de la
  banda, aunque estén por debajo del piso. CPU mantiene ambos límites.
  `band_from_baseline` conserva firma y cálculo; `in_band` añade `metric`
  opcional, solo por nombre, con comportamiento bilateral por defecto.
* La selección de métricas de `currencyservice` permanece intacta: solo CPU.
* `_wait_separation` incorpora al mismo máximo existente el candidato
  `creationTimestamp + 600 s + PRE` de cada pod objetivo del snapshot actual.
  Cubre restauración, higiene y cualquier otra recreación sin persistir causas.
* En modo estricto, un pod objetivo sin `creationTimestamp` impide calcular
  el piso. Los dobles antiguos no estrictos pueden omitirlo; si está presente,
  siempre se valida mediante `parse_utc` y se incorpora al piso.
* Trece pruebas nuevas en `tests/test_fase4.py`, con dobles y reloj virtual.
  Fixture CLI con pods iniciales de 20 min para evitar esperas reales de 10 min.
  Suite inicial: 175 pruebas OK (228.034 s); final: 188 pruebas OK (225.706 s).
  Resultados y limitaciones: `INFORME_fase4_memoria_unilateral_y_calentamiento.md`.

Este changelog de fase vive dentro de `ejecutor/` para cumplir la restricción
final de escritura de la tarea. El historial anterior está en `../CHANGELOG.md`.
