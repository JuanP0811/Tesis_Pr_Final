# Etapa 7: calibración sobre los casos de desarrollo

Fecha: 15 de noviembre de 2026. Casos `case-dev0001`, `case-dev0002`, `case-dev0003` presentados como
`case-0001..0003`. Modelo solicitado `gpt-6-luna`; `model_verified=null`. **No se consultó Ground
Truth**: no hay exactitud ni Top-k, solo comportamiento y trazabilidad. Los resultados de `dev0003`
se comentan con lo que dice `agentes/CHANGELOG.md` (control sin fallo real), que es un documento del
proyecto y no la etiqueta oficial.

Prompts: criterio de ranking nuevo (hasta tres candidatos con alternativas plausibles de baja
confianza, cada una con al menos una cita) más la regla de abstención (`evidence_interpretations=[]`).
Políticas B1 y P1 ampliadas a los tres casos de desarrollo, sin habilitar campañas.
Topes: 500 llamadas y 1800 s por sesión en ambos métodos (no son presupuesto).

## Resultados

| Caso | Método | Resultado | Ranking (servicio, tipo, confianza) | Entrada | Salida | Reloj |
| --- | --- | --- | --- | --- | --- | --- |
| dev0001 | B1 | válido | currencyservice oom_killed 0,96 · checkoutservice unknown 0,12 · frontend network_loss 0,07 | 252.554 | 5.973 | 120 s |
| dev0001 | P1 | válido | currencyservice **crash_loop** 0,84 · frontend unknown 0,19 · checkoutservice unknown 0,12 | 1.833.792 | 16.578 | 393 s |
| dev0002 | B1 | válido | checkoutservice crash_loop 0,96 · paymentservice unknown 0,16 · emailservice unknown 0,10 | 258.683 | 4.371 | 91 s |
| dev0002 | P1 | válido | checkoutservice crash_loop 0,90 · frontend network_loss 0,24 · currencyservice memory 0,08 | 1.589.127 | 12.816 | 313 s |
| dev0003 | B1 (1.ª) | **rechazado por el finalizador** | abstención correcta, con 4 interpretaciones | 262.318 | 5.486 | — |
| dev0003 | B1 (2.ª) | válido | checkoutservice network_delay 0,62 · frontend network_delay 0,24 · currencyservice network_delay 0,13 | 174.437 | 6.352 | 125 s |
| dev0003 | P1 | válido | abstención (`ranking=[]`) | 2.973.925 | 14.344 | 356 s |

Todas las ejecuciones válidas: cierre `controller_job_shutdown`, ningún rol forzado en P1, uso completo.
Comprobaciones mecánicas de citas (`scripts/review_citations.py`): 6 de 6 aprobadas.

## Hallazgos

1. **El nuevo criterio produce tres candidatos** en todos los diagnósticos, con alternativas de
   confianza baja (0,07–0,24). Top-3 y MRR dejan de depender de que el modelo decida ofrecer más.
2. **Defecto de contrato en la abstención (corregido).** B1 se abstuvo correctamente en `dev0003`
   pero listó interpretaciones sin citas; el finalizador exige que coincidan con las citas y rechazó
   la ejecución. Se aclaró el prompt (ranking vacío ⇒ interpretaciones vacías). P1 cumplió la regla
   en `dev0003`; en B1 no se ha vuelto a observar una abstención, así que la corrección está
   comprobada solo en P1.
3. **Variabilidad en el control.** En `dev0003` B1 se abstuvo en la primera corrida y diagnosticó
   `checkoutservice / network_delay` con 0,62 en la segunda; P1 se abstuvo. Con una corrida por
   caso y método, esa variabilidad no se puede separar de una diferencia entre métodos.
4. **Tipo de fallo inestable en `dev0001`.** El servicio es el mismo en todas las corridas
   (`currencyservice`), pero P1 eligió `crash_loop` esta vez y `oom_killed` en el piloto anterior,
   con la misma evidencia de OOMKilled. Si las métricas de la tesis incluyen el tipo de fallo, esto
   afecta a los resultados.
5. **Consumo.** P1 usó entre 6 y 17 veces más tokens de entrada que B1 y de 3 a 4 veces más tiempo.
   Cuota y costo no los informa el CLI.

## Estado de la campaña

Pendiente: congelar prompts, código y políticas; protocolo de campaña (orden aleatorizado con semilla
y entrelazado de B1 y P1, estado en disco, reanudación por caso); habilitar la campaña (decisión del
usuario); correr los 29 casos.
