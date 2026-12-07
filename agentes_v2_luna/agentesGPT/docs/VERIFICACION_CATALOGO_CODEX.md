# Inspección del catálogo nativo de Codex — 14 de noviembre de 2026

## Estado vigente: auxiliares acotados aprobados

Se aprueba una política explícita de **siete consultas observacionales y tres
auxiliares sin I/O directo**: `functions.exec`, `functions.wait` y `clock.sleep`.
No se afirma que solo existan siete nombres: `strict_seven_tools_only=false`.

La inspección inicial detectó APIs nativas anidadas de parches, recursos y reloj.
Se retiraron del ejecutor mediante:

```json
{
  "features.code_mode": {
    "enabled": true,
    "excluded_tool_namespaces": ["functions", "clock"]
  },
  "features.code_mode_host": {
    "enabled": true,
    "disable_in_process_fallback": true
  }
}
```

El renderizado final declara ausencia de Node, sistema de archivos y red directa
en la VM y ya no contiene APIs nativas anidadas: `helper_api_declarations=[]`.
Permanecen las siete consultas MCP. El host V8 se busca junto al binario Codex
aprobado para evitar mezclar versiones instaladas. No se depende de hooks para
aislamiento. Siguen desactivados shell, web, colaboración, preguntas al usuario,
apps, plugins, memoria, navegador y computer use.

Informe aprobado:
[report.json](../local-validation/case-dev0001-host-approved/private/launcher/native-inspection/report.json).

- Estado: `approved_bounded_auxiliaries`.
- SHA-256 del informe: `88d5bd05a2558244444899a5c89ae4402bf976b159761c5664952e854064d9bb`.
- SHA-256 del binario: `6f65c42e3769209976cce097a400720b5d877e1d24ec8bb6272bf0f02d5e0fd7`.
- SHA-256 de la política: `7f2629f6f913a428da8d198fd93f79ae460efe8772e69d0c61fd39eb05882890`.

`inspect_native_catalog.py` ahora devuelve éxito si se cumplen los controles de
esta política. No solicita inferencia ni altera credenciales. El lanzador exige
hash del informe, binario y política aprobados. También se fijan hashes de código,
backend, contratos y activos al preparar cada ejecución. El operador local sigue
siendo parte confiable del sistema.

La inspección no verifica por sí sola el login ni el acceso al modelo. Después se
completó un piloto real con ChatGPT y selección explícita de Luna: 45 consultas MCP
coincidieron con la auditoría. Diagnóstico, consumo, recuperación del cierre y límites
están en [PILOTO_LUNA_CASE_DEV0001.md](PILOTO_LUNA_CASE_DEV0001.md).

Pasaron 47 pruebas locales y 14 sondas concretas de lectura, escritura y red local
en los perfiles MXC, además del recorrido de las siete consultas y el rechazo de
un argumento de ruta fuera del contrato. El JSONL permite auditar consultas MCP,
pero no captura independientemente el interior de cada celda JavaScript. El límite
del ejecutor se sustenta en su contrato renderizado, exclusión de APIs y controles
preventivos; no es una demostración exhaustiva de su VM ni de ausencia de canales
laterales o fuga semántica.

La red del servidor y de las herramientas está bloqueada. El cliente Codex conserva
la conexión necesaria para enviar al proveedor el prompt y las evidencias consultadas.
Usar la suscripción no convierte la inferencia en un proceso local.

La política permite únicamente Luna y el hash de `case-dev0001`, con
`approval_scope=development_pilot_only` y `campaign_enabled=false`.

## Registro histórico de la inspección inicial

Las secciones siguientes conservan el hallazgo inicial. Las afirmaciones sobre
bloqueo, APIs todavía presentes y piloto pendiente describen aquella etapa y quedan
actualizadas por el estado vigente anterior.

## Resultado

**No se aprueba todavía el contrato literal de solo siete herramientas.**
Se comprobó la configuración con Codex 0.167.2 y se renderizó el contexto visible
al modelo, sin ejecutar un turno de inferencia ni un diagnóstico. Se utilizó
exclusivamente `fixtures_reales/case-dev0001`, con alias `case-0001`.

El servidor MCP anuncia las siete capacidades esperadas:
`list_services`, `get_topology`, `query_metrics`, `query_logs`, `query_traces`,
`get_k8s_state` y `resolve_ip`.

El renderizado de Codex conserva tres auxiliares propios del harness:

- `functions.exec`: ejecución de JavaScript del harness y acceso a herramientas
  anidadas. No debe confundirse automáticamente con un shell libre; tampoco puede
  considerarse una de las siete consultas observacionales.
- `functions.wait`: espera de celdas del harness.
- `clock.sleep`: espera temporal.

En la descripción del ejecutor se anuncian también APIs auxiliares como
`apply_patch`, consultas de recursos MCP y lectura del reloj. La presencia de una
declaración no acredita que se haya ejecutado con éxito, que evada el sandbox ni
que exista una fuga. Es un motivo para no declarar cumplimiento estricto sin
comprobar la superficie anidada.

## Ajustes realizados y comprobados

Se añadió `agents.enabled=false`: el ajuste anterior
`features.multi_agent=false` no retiraba por sí solo las herramientas de colaboración
del renderizado. Con el control nuevo desapareció el namespace de colaboración,
incluido `spawn_agent`.

Se añadió `tools.experimental_request_user_input.enabled=false`, que retiró las
herramientas de consultas al usuario del renderizado. También se desactivaron
explícitamente `tools.update_plan.enabled` y `features.goals`, para evitar variaciones
en el protocolo experimental, y se fijó `model` en la configuración además del
argumento de lanzamiento.

La configuración final fue aceptada por
`codex app-server --strict-config --print-startup-config`. Los controles inspeccionados
incluyen desactivación de shell, web, apps, plugins, hooks, memoria, navegador,
computer use y delegación. El contexto renderizado describe sandbox de solo lectura
y red restringida. Esas opciones no se interpretan como eliminación demostrada de
todo auxiliar interno del harness.

Después de los cambios pasaron **39 pruebas de código** en 14.59 segundos. Además,
se repitieron y aprobaron las 14 sondas concretas de lectura, escritura y red local
de los perfiles de agente y servidor con el mismo caso.

## Evidencia de la inspección final

Carpeta:
`local-validation/case-dev0001-native-reviewed-02/`.

Archivos principales:

- `private/launcher/native-inspection/report.json`: resultado y límites de la inspección.
- `private/launcher/native-inspection/rendered-input.json`: contexto renderizado privado.
- `private/launcher/native-inspection/startup.json`: validación estricta de arranque.
- `private/launcher/isolation-report.json`: sondas de los dos perfiles.
- `private/mcp/mcp-ready.json`: catálogo MCP de esta preparación.

El informe conserva `strict_seven_tools_only=false`, `model_called=false`,
`model_access_verified=false` y `auth_verified=false`.

## Método y límites

La herramienta oficial `codex debug prompt-input` renderiza el contexto sin solicitar
una respuesta al modelo. Se ejecutó con el mismo modelo y opciones de B1, usando
un directorio de configuración de inspección vacío para excluir configuración
personal, skills y credenciales, en correspondencia con la intención de
`exec --ignore-user-config`. **No se copiaron tokens ni se cambió el login original.**

Esta inspección no es una ejecución autenticada de `codex exec`. No prueba acceso
a Luna mediante la suscripción, inferencia, éxito de herramientas anidadas ni
comportamiento del modelo. La diferencia entre `debug` y `exec` queda registrada;
no se presenta el renderizado como una prueba completa de ejecución.

`debug prompt-input` puede finalizar sus conexiones sin escribir el marcador de
cierre limpio del servidor. El informe registra si ese marcador existe; no lo
fabrica ni elimina su exigencia en el lanzador de diagnósticos. El supervisor cierra
el árbol del proceso de inspección. No se aceptó un diagnóstico de esta sesión.

El script reproducible está en `scripts/inspect_native_catalog.py`. Se invoca sobre
una ejecución preparada y sin uso previo:

```powershell
agentes/agentesGPT/.venv-native/Scripts/python.exe -B agentes/agentesGPT/scripts/inspect_native_catalog.py RUTA_DE_PREPARACION_NUEVA
```

El script devuelve un código no exitoso cuando el catálogo no cumple el contrato
estricto. No ejecuta `turn/start`, no genera un diagnóstico y no cambia la política
de habilitación.

## Estado de la ejecución con modelo

`config/codex-release.json` sigue con `model_execution_enabled=false` y
`native_tool_catalog_verified=false`. En este archivo, “verified” representa la
aprobación de la política, no simplemente que se haya inspeccionado un catálogo.

Antes del piloto debe delimitarse y comprobarse el ejecutor y las APIs auxiliares,
o definir explícitamente una política que distinga auxiliares del harness de
herramientas de observabilidad. No se ha adoptado silenciosamente esa excepción.
La prueba de acceso y calidad con Luna sigue pendiente.

## Referencias

- [Comando oficial debug prompt-input](https://learn.chatgpt.com/docs/developer-commands#codex-debug-prompt-input).
- [Control agents.enabled y otras opciones](https://learn.chatgpt.com/docs/config-file/config-reference).
- [Esquema oficial de configuración](https://learn.chatgpt.com/docs/config-schema.json).
