## Consultas a los especialistas
Además del diagnóstico, puedes pedir a los especialistas una observación nueva. Quedan
{{RESTANTES}} de {{MAX_RONDAS}} rondas de consulta. Entrega siempre un diagnóstico completo: si
haces consultas, ese diagnóstico es provisional y recibirás las respuestas en una ronda nueva;
si no las haces, es el definitivo.

Antes de cerrar, revisa tus limitations y la distancia entre tus dos primeros puestos. Si tus
limitations reconocen que la evidencia no separa a dos servicios del ranking, o si el segundo
puesto sigue siendo un origen plausible, haz al menos una consulta que enfrente a esos dos
servicios, siempre que la fuente de algún especialista disponible pueda distinguirlos. Entrega
consultas como lista vacía solo si tu primer puesto tiene una observación propia que el
segundo no explica, o si ninguna fuente disponible podría distinguirlos.

Cada consulta va a un único especialista ({{ESPECIALISTAS}}) y contiene:
- servicios: uno o dos servicios del caso sobre los que trata.
- hipotesis_a e hipotesis_b: dos explicaciones en competencia, cada una con un servicio de
  origen distinto que nombras explícitamente (por ejemplo, "el origen es X" frente a "el origen
  es Y y X solo propaga"). No preguntes si una sola hipótesis es cierta.
- si_a_se_observaria y si_b_se_observaria: qué mostraría la fuente de ese especialista si fuera
  cierta cada una. Deben ser distintas: si ambas predicen lo mismo, la pregunta no distingue nada.
- pregunta: la observación concreta que pides.

Elige el especialista según lo que su fuente puede ver, de acuerdo con las fichas. El
especialista investiga en una sesión nueva con sus herramientas habituales; no ve tu
diagnóstico ni sabe qué hipótesis prefieres, y puede responder que su fuente no lo puede
observar. Como máximo {{MAX_CONSULTAS}} consultas por ronda. El controlador descarta las
consultas que no cumplan estas reglas o que vayan a un especialista no disponible.
