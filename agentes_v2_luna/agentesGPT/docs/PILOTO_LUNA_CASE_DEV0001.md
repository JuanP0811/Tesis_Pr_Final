# Piloto B1 con Luna y suscripción ChatGPT

Fecha: 14 de noviembre de 2026. Única fuente utilizada:
`../fixtures_reales/case-dev0001`, presentada al modelo como `case-0001`.

## Resultado

Se completó un turno real de diagnóstico con Codex CLI 0.167.2, autenticación
ChatGPT verificada antes de la solicitud y selección explícita de `gpt-6-luna`.
No se usaron API keys de Google ni se sustituyó el modelo. El diagnóstico identifica
`currencyservice`, fallo `oom_killed`, con confianza declarada por Luna de 0,97.
La localización y el tipo de fallo tienen respaldo observacional; el mecanismo
que produjo el OOM sigue sin establecerse.

Los eventos de esta versión no devuelven el identificador efectivo del modelo:
`model_requested=gpt-6-luna`, `model_verified=null`. La solicitud explícita tuvo
éxito; no hay una confirmación independiente del identificador servido.

El piloto necesitó recuperación revisada del cierre: Codex entregó diagnóstico,
uso y `turn.completed`, pero terminó el servidor sin `mcp-closed.json`. Por ello
la finalización automática original falló después de la inferencia. Se conservan
el error y los eventos originales. Se verificó que no quedaran procesos del caso,
que las 45 respuestas MCP coincidieran exactamente con la auditoría, y que salida,
citas y esquemas fueran válidos. Se recuperaron los artefactos sin otra inferencia,
con `execution_kind=codex_subscription_reviewed_recovery` y cierre explícitamente
marcado como no limpio. No se presenta como ejecución automática sin errores.

## Artefactos y procedencia

Carpeta del piloto: [`../pilots/luna-case-dev0001-03/`](../pilots/luna-case-dev0001-03/).

- [Diagnóstico original](../pilots/luna-case-dev0001-03/artifacts/diagnosis.json).
- [Paquete de evidencias](../pilots/luna-case-dev0001-03/artifacts/evidence-package.json), contrato `1.0.0-rc.1`.
- [Ejecución y consumo](../pilots/luna-case-dev0001-03/artifacts/execution.json).
- [Marcador de integridad](../pilots/luna-case-dev0001-03/artifacts/completed.json).
- [Revisión posterior](../pilots/luna-case-dev0001-03/artifacts/review.json), vinculada al hash de ejecución.

La revisión posterior no reescribe diagnóstico, paquete, ejecución ni sus hashes.
El campo original `diagnostic_quality_evaluated=false` describe la generación;
la valoración posterior queda separada en `review.json`.

Se preservaron el código exacto y los activos usados por el piloto en
`private/controller-code-snapshot/source-manifest.json`. También permanecen
`private/launcher/codex.events.jsonl`, `diagnosis.raw.json`, `failure.json`, los
registros de autenticación/versión y `private/mcp/tool-audit.jsonl`. Estos registros
son privados del controlador, sin acceso concedido al agente.

Identidad de ejecución:
`f69710efc6fbc835fafebaac5614dfea380799f3f096ac779f7f6cb30a8c24af`.

Antes del intento completado hubo dos arranques fallidos: uno por el manejo de un
aviso experimental y otro por estar deshabilitado el host de Code Mode. Ninguno
llegó a `turn.started` ni notificó uso. Esto acredita que no se observó inferencia
en sus eventos; no equivale a una medición independiente de consumo cero.

## Consumo observado

El CLI notificó 130.302 tokens de entrada, incluidos 83.072 de entrada en caché;
2.586 tokens de salida y 1.384 en el campo `reasoning_output_tokens`. Se conservan
los campos crudos y no se suman razonamiento y salida. Son contadores acumulados
del turno, que incluye varios intercambios con herramientas; no son el tamaño de
un único prompt.

La duración observada fue 57,53 segundos desde el inicio del intento hasta el error
de cierre, incluyendo comprobaciones locales. No es una medición aislada de latencia
de inferencia. Hubo 45 llamadas MCP y 124 registros observacionales distintos
entregados, de los cuales se seleccionaron siete.

`subscription_usage=null` y `additional_cost=null`: el CLI no informó porcentaje
de cuota, saldo ni importe. No se aplicaron precios de API a estos tokens. Este
piloto no demuestra todavía que la metodología sea más barata que la anterior.

## Revisión de las evidencias

Las siete citas existen en las respuestas realmente entregadas al modelo y el
paquete reproduce sus valores y procedencia. Se consultaron las cuatro fuentes.

- `EV-baabb207`: la métrica `last_terminated_reason` informa `OOMKilled` para el
  pod afectado de `currencyservice` en la ventana de análisis. Es el respaldo
  directo principal del tipo de fallo.
- `EV-37690833`: `last_terminated_exitcode=137` para ese pod. Apoya la lectura junto
  con `OOMKilled`; el código 137 aislado no identifica por sí solo un OOM.
- `EV-aa610ff5`: el mismo pod alcanza cinco reinicios. La referencia corresponde
  a otro pod; no debe afirmarse un incremento dentro de una única identidad.
- `EV-265a3725`: eventos Kubernetes de probes fallidas y BackOff durante la ventana.
  Apoyan reinicios e indisponibilidad; no prueban OOM por sí solos. La fotografía
  posterior muestra un pod de reemplazo, no el estado histórico del pod afectado.
- `EV-5c36ae0c`: logs de frontend con errores al recuperar monedas y conexión
  rechazada. Apoyan impacto propagado; no identifican aisladamente el origen.
- `EV-95ec1efb`: trazas de checkout a `currencyservice/Convert` con errores durante
  la ventana de análisis. Respaldan indisponibilidad de la dependencia.
- `EV-4b928638`: trazas de frontend a `GetSupportedCurrencies`, también con errores.
  No se suman con otras perspectivas de trazas para inventar un total de solicitudes.

Los límites de memoria contenidos en las propias evidencias señalan 128 MiB para
el pod de referencia y 24 MiB para el pod afectado. Hay además eventos de cambio de
pod. Esto permite plantear una hipótesis de límite insuficiente asociado al cambio
de despliegue, pero no demuestra por sí solo intención, intervención experimental
ni el mecanismo causal completo. Luna no desarrolla esa hipótesis y habla de
memoria que se elevó hasta el límite: esa redacción debe mejorarse, pues un límite
menor también puede explicar el OOM.

## Incertidumbre y alcance de la conclusión

Luna reconoce el carácter agregado de las métricas, la ambigüedad del mecanismo,
la propagación a servicios dependientes y el tiempo posterior de la fotografía
Kubernetes. Son límites adecuados. La confianza 0,97 es una estimación del modelo,
sin calibración empírica; no representa una probabilidad de acierto validada.
La clasificación de los eventos Kubernetes como evidencia directa de identificación
de fallo debe matizarse: son directos para reinicios/probes, indirectos para OOM.

Dictamen: diagnóstico plausible y verificable para componente y tipo de fallo,
con mejoras necesarias en explicación causal y calibración de incertidumbre.
No se consultó Ground Truth. No se calcula exactitud Top-1 ni se afirma superioridad
respecto de Gemini, Terra o P1. Un único caso de desarrollo no valida la campaña.

## Auxiliares, cierre y validación posterior

La política aprobada distingue siete consultas observacionales y tres auxiliares:
`functions.exec`, `functions.wait`, `clock.sleep`. Se excluyeron del ejecutor los
namespaces nativos `functions` y `clock`; su descripción ya no anuncia APIs de
archivos, parches, shell, recursos ni red. El host de Code Mode procede de la misma
instalación que el CLI. La inspección y sus límites están documentados en
[VERIFICACION_CATALOGO_CODEX.md](VERIFICACION_CATALOGO_CODEX.md).

Después del piloto se añadió un cierre alternativo del controlador. Exige fin
exitoso del proceso dentro de su Windows Job, cierre del Job, coincidencia completa
entre respuestas MCP y auditoría, y una comprobación adicional de procesos del caso.
Escribe un sello en `private/launcher`, inaccesible para escritura por el servidor,
y conserva `mcp_clean_close=false`; nunca fabrica `mcp-closed.json`.

Pasaron **47 pruebas locales** en 21,30 segundos, incluidas detección de un proceso
del caso todavía vivo, rechazo de transporte incompleto o alterado y verificación
del cierre del Job. Informe: [`../local-tests-pilot-final.xml`](../local-tests-pilot-final.xml).
También aprobaron 14 sondas MXC y el recorrido real de las siete herramientas MCP,
incluido rechazo de un parámetro de ruta ajeno al contrato, en
`local-validation/case-dev0001-pilot-final-02/`. No se hizo una segunda inferencia
para probar el cierre automático corregido: queda validado localmente, pendiente
de observarse en una próxima ejecución real autorizada.

La habilitación permanece limitada a Luna y al hash del único caso de desarrollo,
con `approval_scope=development_pilot_only` y `campaign_enabled=false`. No habilita
Terra, otros casos, P1 ni campañas. Las preparaciones previas conservan sus hashes
históricos; no deben reutilizarse con el código cambiado.
