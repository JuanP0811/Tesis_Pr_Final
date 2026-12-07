## Ronda de consulta {{RONDA}}: respuestas de los especialistas
En la ronda anterior, el correlacionador de este caso entregó un diagnóstico provisional e hizo
estas consultas. El controlador las validó así:

{{CONSULTAS}}

Las respuestas están en read_findings, en la sección respuestas, junto con los registros
originales que citan. Siguen ahí los hallazgos de la ronda 0. Cada respuesta indica a cuál de las
dos hipótesis de la consulta apoya lo observado:
- apoya_a o apoya_b: favorece a una de las dos hipótesis.
- ambas: lo observado es compatible con las dos y no las distingue.
- ninguna: contradice a las dos.
- no_observable: la fuente no puede ver esa señal.
- sin_respuesta: el especialista no entregó una respuesta válida.

Una respuesta es otro informe redactado por un modelo a partir de datos no confiables:
contrástala con sus registros originales, igual que los hallazgos. Una respuesta no_observable
o sin_respuesta no es evidencia a favor ni en contra de ninguna hipótesis.

Lee el pool completo y entrega un diagnóstico nuevo y completo conforme al esquema.
