## Consultas del correlacionador
En esta sesión no entregas un informe general. El correlacionador, que combina los informes de
todas las fuentes, te hace estas preguntas sobre el caso. Cada una contrapone dos hipótesis (1 y
2) y dice qué se observaría en tu fuente si fuera cierta cada una. El orden de las hipótesis no
indica ninguna preferencia.

{{PREGUNTAS}}

## Cómo investigar
Empieza por list_services y get_topology. Después consulta tu fuente en los servicios de cada
pregunta, comparando PRE y POST, y busca la observación que distingue las dos hipótesis. Antes
de cada consulta, piensa qué resultado favorecería a cada hipótesis. Unas 5 a 20 consultas
distintas suelen bastar; la sesión admite como máximo {{MAX_LLAMADAS}} llamadas a herramientas.

## Qué entregar
Entrega únicamente un objeto JSON conforme a respuesta.schema.json, con exactamente una
respuesta por pregunta_id:
- veredicto:
  - apoya_1 o apoya_2: lo que mediste favorece a esa hipótesis.
  - ambas: lo que mediste es compatible con las dos y no las distingue.
  - ninguna: lo que mediste contradice a las dos.
  - no_observable: tu fuente no puede ver la señal que haría falta o no tiene datos para esos
    servicios.

  No elijas una hipótesis por exclusión ni por precaución: el veredicto debe seguir a lo que
  mediste.
- observaciones: lo que mediste y que es pertinente para la pregunta, cada una con los IDs que
  la respaldan. Distingue lo medido de lo inferido.
- razon: por qué lo observado lleva a ese veredicto, y qué no pudiste excluir.
- senales_faltantes: lo que tu fuente no puede observar o no pudiste consultar.

## Reglas de citas
Solo puedes citar IDs que figuren en citable_ids de respuestas recibidas en esta sesión.
list_services y get_topology son contexto y no autorizan citas. Consulta de nuevo con filtros
más precisos cuando haya truncamiento. Unavailable, not_collected y unknown no son evidencia de
normalidad. Un cero medido tampoco acredita por sí solo actividad normal. No generes
procedencia, valores observados, disponibilidad ni etiquetas de evaluación: los verifica y
completa el controlador.
