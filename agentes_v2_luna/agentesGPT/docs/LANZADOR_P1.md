# Lanzador P1 y validación local por rol

Estado: implementado, validado localmente y usado en el piloto, las repeticiones de desarrollo y la campaña
de 29 casos (ver [CAMPANA.md](CAMPANA.md)). Desde el 15-nov-2026 `config/codex-release-p1.json` tiene
`model_execution_enabled=true`, `campaign_enabled=true` y `approval_scope=p1_campaign_29`; la política
solo autoriza a Luna y a los 32 hashes de caso listados.

## Flujo de una ejecución

`prepare` → (`stage-launch` por rol) → `run --allow-model-request`. Comando de entrada:
`python -B bootstrap_p1.py <comando>` con el entorno `.venv-native`.

`run` hace, en este orden y de forma secuencial: `metrics`, `logs`, `traces`, `k8s`; sella el
pool; prepara el correlacionador (`rca`) y lo ejecuta; finaliza. Antes de cada sesión prepara
la etapa del rol si falta y verifica el aislamiento (el informe caduca a los 30 minutos).

Cada sesión es un `codex exec` efímero y único, con su propio servidor MCP (`tesis_p1_<rol>`),
sus dos perfiles de permisos y su auditoría en `private/p1/<rol>/mcp`. El agente de un rol solo
lee `agents/<rol>`. El servidor solo escribe su propia carpeta `mcp`.

## Política de fallos

| Dónde falla | Qué pasa |
| --- | --- |
| Antes de lanzar Codex (política, aislamiento, versión, login, modelo o caso no autorizados) | Se aborta el caso entero. No se acepta nada. `phases.json` queda con `status=aborted`. |
| Un especialista, después de lanzar Codex | Rol forzado: sigue el caso con ese rol sin hallazgos y, desde la variante B, sin aportar registros al pool (sus registros entregados quedan en la auditoría). Su `usage` es `null` si no hubo `turn.completed`; nunca se convierte en cero. |
| Salida de un especialista inválida o con citas no recibidas | Igual: rol forzado, con la razón `findings_invalid`. |
| El correlacionador | El caso queda sin diagnóstico (`rca_failed`). No se generan artefactos. |

Nunca se reintenta automáticamente ni se sustituye el modelo. Las reglas para repetir casos
están en `DECISIONES_P1.md`.

## Controles

Los controles de Codex (`features.*`, `tools.*`, `agents.*`, modelo, proveedor, web, login) son
idénticos a los de B1: el digest de política auxiliar de los cinco roles coincide con el de B1
(prueba `test_exec_controls_are_identical_to_the_approved_b1_policy`). Los informes de catálogo
nativo de los cinco roles también tienen la misma `policy_sha256` y el mismo `codex_sha256`
que el informe aprobado de B1.

## Validación realizada (sin modelo)

- `local-validation/p1-case-dev0001-validation-01`: por rol, etapa + sondas MXC de agente y
  servidor (lecturas permitidas/denegadas, escritura, red local bloqueada, incluida la lectura
  del directorio de otro rol) + recorrido MCP real dentro del sandbox, con rechazo de parámetro
  de archivo ajeno y de herramienta de otro rol. 5/5 roles aprobados (10 perfiles).
- `local-validation/p1-case-dev0001-native-01`: inspección del catálogo renderizado por
  `codex debug prompt-input` para los cinco roles. 5/5 `approved_bounded_auxiliaries`.
- Suite local: 115 pruebas pasan (`local-tests-p1-etapa5.xml`). Incluye ejecuciones completas
  con un Codex guionado: orden fijo, rol forzado, fallo del correlacionador, aborto previo al
  lanzamiento, transporte alterado sin sellar y alteración posterior a la ejecución.

## Límites de esta validación

- Las sondas y el catálogo acreditan lo que prueban; no certifican aislamiento absoluto.
- El Codex guionado de las pruebas no es Codex real: la primera sesión real de cada rol, el cierre
  MCP real con cinco sesiones y los eventos reales de `read_findings` solo se observan en el piloto.
- El cierre sigue siendo `controller_job_shutdown` (`mcp_clean_close=false`) salvo que Codex deje
  `mcp-closed.json`. Con cinco sesiones por caso, un fallo de cierre en cada una es un riesgo:
  hay que observarlo en el piloto.
- El modelo efectivo no se puede verificar (`model_verified=null`); la cuota y el costo no los
  informa el CLI.

## Para habilitar el piloto real

Requiere autorización explícita del usuario. Pasos: poner `model_execution_enabled=true` en
`config/codex-release-p1.json`; preparar una carpeta nueva con `prepare`; ejecutar
`run --allow-model-request`. El piloto queda limitado a Luna y al hash de `case-dev0001`.
