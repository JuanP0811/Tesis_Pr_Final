# Decisiones de arquitectura B1, v0.1.0

**Actualización v0.2.0:** los perfiles y el lanzador descritos como pendientes en
este diseño inicial ya se implementaron, pero todavía no se ejecutaron ni validaron.
La ejecución con modelo permanece bloqueada. El diseño actualizado y sus límites
están en [`LANZADOR_B1.md`](LANZADOR_B1.md). Este documento conserva las decisiones
de la primera arquitectura como referencia.

## Alcance de esta entrega

Crear una base operativa sobre casos exportados de Online Boutique, con herramientas
compartibles posteriormente con P1. Se implementan preparación, consultas, transporte
MCP, auditoría y validación. El controlador todavía no lanza Codex: la integración
es un plan inspeccionable y la ejecución real permanece deshabilitada. No se promete
aislamiento de archivos por el mero hecho de colocar los datos en otra carpeta.

## Separación de responsabilidades

1. **Controlador confiable:** lee la exportación, verifica hashes y define el caso.
   Puede conocer el instante de inyección para construir las ventanas. Nunca lo
   entrega como metadato al agente ni copia el manifiesto privado.
2. **Servidor de herramientas confiable:** opera sobre una copia saneada en memoria,
   con caso, rol y ventanas fijados al arrancar. Registra respuestas y rechazos.
3. **Agente B1:** una sola sesión con Luna; posteriormente la misma condición con
   Terra. Investiga exclusivamente a través de las herramientas autorizadas.
4. **Finalizador confiable:** valida la entrega y construye los archivos evaluables.
5. **Evaluador separado:** compara resultados contra Ground Truth/EGT. No se integra
   en el contexto del agente ni del servidor de herramientas.

No existe un modelo adicional que corrija o evalúe al agente dentro de B1.
No se inician subagentes. El futuro lanzador tendrá que verificar esa restricción
en el catálogo efectivo, además de configurarla.

## Reutilización del código existente

Se usan `OnlineCaseSource`, `CaseSource`, `OnlineToolBackend` y `observational_core`
del paquete hermano `agent_runtime`, exclusivamente para adaptar y consultar datos.
La API pública actual permite recuperar registros verificables sin activar su bucle
LLM. Importar el paquete carga sus definiciones de proveedor, pero no las instancia
ni hace solicitudes. No se ejecutan campañas, no se leen API keys y no se carga `.env`.

Se registran hashes de los módulos Python del paquete de referencia y de su lista
de roles. Una ejecución ya preparada falla si esas dependencias cambian.
El nuevo prompt elimina la obligación histórica de rellenar tres candidatos aunque
no haya sustento. Esa es una decisión metodológica nueva y debe declararse cuando
se compare con resultados históricos. P1 deberá usar el mismo criterio de ranking.

## Contrato de herramientas

| Capacidad | Parámetros principales | Fuente |
| --- | --- | --- |
| `list_services` | ninguno | contexto de servicios y disponibilidad |
| `get_topology` | ninguno | topología declarada; contexto |
| `query_metrics` | servicio y métricas permitidas | metrics |
| `query_logs` | servicio, PRE/POST y filtros acotados | logs |
| `query_traces` | origen/destino opcionales | traces |
| `get_k8s_state` | servicio | kubernetes |
| `resolve_ip` | dirección IP válida | mapeo Kubernetes congelado |

No hay argumentos `role`, `case_id`, rutas, consultas SQL, PromQL/LogQL arbitrarias,
URLs ni comandos de sistema. No se permiten parámetros adicionales. Las ventanas
se fijan en el snapshot. `citable_ids` contiene únicamente IDs incluidos en la
respuesta observacional efectivamente entregada al transporte. Los servicios y la
topología no autorizan citas. Si una respuesta está truncada se conservan sus avisos;
los registros omitidos no entran a la lista autorizada.

`max_tool_calls` cuenta también consultas rechazadas. El tiempo se comprueba antes
de cada consulta y al terminar consultas observacionales. **No es todavía un timeout
del proceso Codex ni un límite de tokens:** ambos pertenecen al futuro lanzador.
El backend aplica el límite de tamaño de sus respuestas observacionales; los datos
de contexto dependen del inventario congelado. La versión inicial no incluye paginación
nueva: se conservan los filtros y avisos de truncamiento del backend anterior.

## Datos privados y prevención de fugas

El snapshot normalizado conserva todas las observaciones autorizadas para B1, pero
no el manifiesto, los identificadores originales, los parámetros de Chaos Mesh ni
su ubicación de origen. La sección `window` duplicada por el exportador en Kubernetes
se excluye explícitamente. Los límites públicos de referencia/análisis son intervalos
de observación legítimos; no se presentan como `inject_time`.

La preparación usa proyección de campos, saneamiento de rutas locales y rechazo
conservador de claves/marcadores experimentales conocidos. Un rechazo exige revisar
el caso con el controlador, sin pedir al agente que decida qué es información privada.
OOMKilled, exit code 137 y CrashLoopBackOff siguen disponibles como observaciones
operativas: no son etiquetas privadas por sí mismas.

La detección automática no demuestra que un texto no contenga pistas semánticas,
credenciales o un identificador de escenario desconocido. Se requiere revisar el
exportador y auditar las respuestas antes del piloto. El comportamiento del modelo
ante instrucciones dentro de logs debe evaluarse con casos adversariales adicionales.

## Aislamiento requerido para activar Codex

Debe protegerse tanto el proceso Codex como el proceso MCP. Sus permisos no son
equivalentes: las políticas del sandbox de comandos no restringen automáticamente
todos los servidores MCP o conectores.

- El agente solo lee activos de `agent/`; no lee `private/`, `artifacts/`, la tesis,
  OneDrive, historiales o resultados de otras ejecuciones.
- El servidor solo necesita el snapshot autorizado, las dependencias de lectura y
  escribir su auditoría. No necesita acceso al Ground Truth ni acceso de red.
- El controlador captura la salida; el agente no modifica auditoría, procedencia,
  configuración ni scripts.
- Se desactivan shell, delegación, web, apps, plugins, navegador, computer use,
  hooks, memoria e instrucciones ajenas al protocolo. Hay que inspeccionar el
  catálogo real y rechazar cualquier herramienta extra.
- La conexión de autenticación/modelo de Codex se conserva. No equivale a habilitar
  red para los comandos del agente ni para el servidor MCP.
- Los límites y privilegios no se amplían automáticamente si una herramienta falla.

En Windows se verificará la capacidad efectiva del sandbox instalado y sus reglas
de lectura. Si no permite los límites necesarios, se usará un entorno de ejecución
aislado que solo exponga los activos requeridos. Una carpeta o un worktree no es
una frontera de seguridad. La configuración actual de esta sesión de desarrollo
tiene acceso amplio: no debe confundirse con el perfil de los agentes experimentales.

## Salida y validación

El diagnóstico define hasta tres servicios distintos y admite abstención. Cada
candidato debe tener explicación y al menos una cita existente. Una interpretación
por evidencia evita reescribir su significado de forma contradictoria al exportarla.
La confianza se trata como juicio declarado, no como probabilidad calibrada.

El finalizador valida el esquema diagnóstico, los servicios candidatos, la existencia
de citas en esta auditoría y la cobertura de interpretaciones. Construye procedencia,
comparaciones y disponibilidad desde registros verificados, conserva valores y
limitaciones en un resumen observacional JSON, y valida el contrato de evidencias
entregado por el usuario, sin modificarlo.

No verifica automáticamente si una explicación causal es verdadera. Eso corresponde
a groundedness y a la evaluación contra EGT. El hash de auditoría permite identificar
el archivo usado; no es una firma ni protege de un proceso con permiso de reescritura.
El sistema asume un controlador confiable y necesita la protección del SO contra el
acceso del agente a archivos privados. Una salida sin `completed.json` es incompleta.

## Registro experimental y siguiente integración

Se registran configuración, hashes, herramientas, registros entregados, citas elegidas
y tipo de ejecución. Los campos no medidos se mantienen `null`; no se inventan tokens,
modelo utilizado, costo ni ahorro. Una prueba guionada nunca se etiqueta como ejecución
de Luna. El lanzador deberá capturar el modelo efectivo, versión de Codex, eventos,
tiempo total, tokens disponibles y errores/cuotas, agregando reintentos al mismo consumo.

Para la integración siguiente:

1. Verificar sandbox y servidor con archivos señuelo fuera de alcance.
2. Probar que los comandos, conectores, web y delegación no están disponibles.
3. Comprobar login ChatGPT y disponibilidad del modelo sin cambiarlo silenciosamente.
4. Adaptar el esquema de generación al subconjunto admitido por Codex si hace falta;
   mantener la validación final estricta y el contrato Evidence Package intacto.
5. Implementar captura JSONL, timeout del árbol de procesos y finalización segura.
6. Ejecutar un caso de desarrollo con Luna y evaluar calidad de evidencias antes de
   cualquier campaña. Las pruebas actuales no consumen cuota de diagnóstico.

Para P1 se reutilizarán contratos, datos y validación. Se necesitarán sesiones y
servidores con capacidades distintas por especialista; no basta con reutilizar el
servidor B1 y pedir por prompt que ignoren tres fuentes. No se implementa P1 en esta entrega.
