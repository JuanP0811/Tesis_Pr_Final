# Verificación de la arquitectura inicial

**Informe histórico de v0.1.0.** Después se implementó v0.2.0 con un lanzador y
perfiles de aislamiento. Por instrucción del usuario, esos cambios no se ejecutaron
ni probaron. Los resultados siguientes no acreditan la versión modificada.

Entrega local del 14 de noviembre de 2026. Todo el trabajo nuevo se encuentra
en `agentes/agentesGPT`.

## Evidencia obtenida

- Python 3.13.14, MCP 1.30.0, jsonschema 4.26.0 y pytest 9.2.0 en un entorno virtual propio.
- **21 pruebas aprobadas** con el código final de v0.1.0.
- Recorrido sin LLM sobre `../fixtures_reales/case-dev0001`, con alias `case-0001`,
  en `smoke-output/case-0001-final`.
- Siete llamadas: servicios, topología, métricas, logs, trazas, Kubernetes y resolución IP.
- Cinco registros observacionales entregados; la entrega final guionada se abstiene
  y selecciona cero evidencias. La prueba no atribuye una causa al caso.
- `diagnosis.json`, `evidence-package.json`, `execution.json` y `completed.json` generados.
- Transporte MCP stdio probado con cliente y servidor reales en procesos distintos.
- Copia del esquema Evidence Package idéntica al archivo proporcionado en la raíz
  de la tesis (SHA-256 `87b773de79495f93a1c03f868e7ee3fd6a088a7aa2364fe2c39e76a7d64ff1bf`).

## Comportamientos comprobados

Proyección sin manifiesto ni `t_inject`; preservación de observaciones OOMKilled y
CrashLoopBackOff; rechazo de marcadores conocidos de control experimental; detección
de cambios en archivos de origen y preparados; prohibición de sobrescrituras y mezcla
de sesiones; siete capacidades B1; consultas a las cuatro fuentes; rechazo de herramientas,
servicios, roles, casos, ventanas y rutas no admitidos por los contratos; límites de
llamadas y del tiempo de consultas; preservación de valores y procedencia; rechazo
de citas inventadas o tomadas de otra sesión; abstención explícita; parser JSON estricto;
rechazo de referencias de archivo que salgan de la ejecución; bloqueo del lanzamiento real.

El caso de exportación real se usa para comprobar integración. Los diagnósticos de
las pruebas son guionados y no se contrastan con Ground Truth. Las pruebas no concluyen
que B1 acierte, que Luna esté disponible o que Codex se encuentre aislado.

## Pendiente antes de una ejecución con modelo

El aislamiento del SO, del servidor y del catálogo efectivo de Codex; acceso a Luna
con la suscripción; compatibilidad del esquema de generación; captura de eventos/uso;
timeout del árbol de procesos; y evaluación causal del piloto. Los campos desconocidos
se mantienen `null`, y el plan devuelve `launch_enabled=false`.

La separación de carpetas, la detección de marcadores y la validación de citas son
controles útiles, pero no sustituyen una frontera de permisos del SO. No se presenta
esta entrega como una campaña experimental ya ejecutada.
