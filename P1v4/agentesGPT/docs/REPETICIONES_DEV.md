# Repeticiones de `dev0001` y `dev0003` (variabilidad del modelo)

> **Nota (15-nov-2026).** Estas repeticiones de P1 se hicieron con la variante A del correlacionador (el `rca`
> leía todos los registros crudos). La campaña de 29 casos usó la variante B (hallazgos más registros citados;
> decisión 7 de DECISIONES_P1.md), con otro controlador y otros prompts. Los consumos de P1 de este documento
> (1,8–4,8 M tokens) no son comparables con los de la campaña (0,49–0,89 M).

Fecha: 15 de noviembre de 2026. Autorizadas por el usuario. Fuera de la campaña: `dev0001` y `dev0003` no son
de los 29 casos. 3 repeticiones por caso y método, 12 corridas reales con `gpt-6-luna` (`model_verified=null`),
secuenciales y entrelazadas B1/P1, con prompts y código congelados tal como quedaron en la Etapa 7. Carpetas
`pilots/rep-<método>-<caso>-r<n>`. **No se consultó Ground Truth**: no hay exactitud, solo estabilidad.
Para `dev0003` se usa lo que dice `agentes/CHANGELOG.md` (control sin fallo real).

Las 12 corridas terminaron con código 0 y `completed.json`. Revisión mecánica de citas: 11 de 12 aprobadas;
la restante es la de P1 `dev0003` r1, que no es una cita rechazada: ver "Incidente" abajo.

## Resultados (las repeticiones, con la corrida de calibración de la Etapa 7 como cuarta observación)

### `dev0001`

| Método | Corrida | Top-1 (servicio / tipo / confianza) | 2.º y 3.º | Entrada | Reloj |
| --- | --- | --- | --- | --- | --- |
| B1 | cal | currencyservice / oom_killed / 0,96 | checkoutservice, frontend | 252.554 | 120 s |
| B1 | r1 | currencyservice / oom_killed / 0,94 | checkoutservice, frontend | 138.037 | 82 s |
| B1 | r2 | currencyservice / oom_killed / 0,94 | frontend, checkoutservice | 159.405 | 93 s |
| B1 | r3 | currencyservice / oom_killed / 0,96 | frontend, checkoutservice | 137.002 | 91 s |
| P1 | cal | currencyservice / **crash_loop** / 0,84 | frontend, checkoutservice | 1.833.792 | 393 s |
| P1 | r1 | currencyservice / **crash_loop** / 0,84 | checkoutservice, frontend | 1.841.914 | 375 s |
| P1 | r2 | currencyservice / oom_killed / 0,91 | checkoutservice, frontend | 2.492.967 | 396 s |
| P1 | r3 | currencyservice / oom_killed / 0,82 | checkoutservice, frontend | 2.229.808 | 446 s |

### `dev0003` (control)

| Método | Corrida | Resultado | Entrada | Reloj |
| --- | --- | --- | --- | --- |
| B1 | cal-b | checkoutservice / network_delay / 0,62 | 174.437 | 125 s |
| B1 | r1 | currencyservice / network_delay / 0,68 | 566.255 | 177 s |
| B1 | r2 | **abstención** | 186.648 | 83 s |
| B1 | r3 | checkoutservice / network_delay / 0,59 | 239.303 | 91 s |
| P1 | cal | **abstención** | 2.973.925 | 356 s |
| P1 | r1 | checkoutservice / unknown / 0,51 (rol `logs` forzado) | 2.451.291 | 436 s |
| P1 | r2 | **abstención** | 2.064.063 | 390 s |
| P1 | r3 | checkoutservice / unknown / 0,66 | 4.808.602 | 427 s |

## Lectura

1. **`dev0001`, servicio:** `currencyservice` es Top-1 en las 8 corridas. El Top-1 por servicio es estable.
2. **`dev0001`, tipo de fallo:** B1 dio `oom_killed` 4 de 4. P1 se partió: `crash_loop` 2 de 4, `oom_killed` 2 de 4,
   con la misma evidencia. La inestabilidad del tipo es de P1 en esta muestra; con 4 corridas por método no es
   concluyente.
3. **`dev0001`, posiciones 2 y 3:** `checkoutservice` y `frontend` se intercambian entre corridas en ambos
   métodos. Si el servicio correcto de algún caso quedara en 2.º o 3.º, MRR y Top-3 dependerían de esa
   alternancia. Top-1 y la pertenencia al Top-3 no cambian aquí.
4. **`dev0003`, abstención:** B1 se abstuvo 1 de 4 (más una abstención de la Etapa 7 que el finalizador
   rechazó por el defecto ya corregido). P1 se abstuvo 2 de 4. Ningún método es consistente en el control.
5. **`dev0003`, cuando diagnostican:** `checkoutservice` es Top-1 en 4 de los 5 diagnósticos (B1 en 2 de 3,
   P1 en 2 de 2); el otro es `currencyservice` en B1. B1 lo etiqueta `network_delay` con confianza 0,59–0,68;
   P1 lo etiqueta `unknown` con 0,51–0,66. Es el comportamiento de un control que el agente interpreta como
   fallo, no una diferencia de acierto, porque no hay Ground Truth.
6. **Confianza:** en `dev0001`, B1 0,94–0,96 y P1 0,82–0,91 sobre la misma evidencia. En `dev0003` la
   confianza de un diagnóstico sin fallo real llega a 0,68. No es una probabilidad calibrada.
7. **Consumo medido:** `dev0001`, B1 137–253 mil tokens de entrada y 82–120 s; P1 1,83–2,49 millones y
   375–446 s (unas 10 a 18 veces más entrada, 4 a 5 veces más tiempo). `dev0003`: B1 175–566 mil y P1
   2,06–4,81 millones. El mayor P1 (4,81 M) y el mayor B1 (566 mil) son valores atípicos del propio caso.

Consecuencia para la campaña: con una corrida por caso y método, diferencias de tipo de fallo entre B1 y P1,
y las de abstención en casos sin señal clara, no se pueden atribuir al método sin considerar este ruido.
El Top-1 por servicio sí fue estable en el único caso con fallo claro.

## Incidente de infraestructura: P1 `dev0003` r1, rol `logs` forzado

El rol `logs` terminó la sesión (`turn.completed`) pero Codex emitió `item.started` sin `item.completed` para una
llamada (`query_logs`, `adservice`, texto `failed`, ítem `item_28`), aunque el servidor MCP sí la respondió y
quedó en la auditoría: 78 llamadas auditadas frente a 77 completadas en los eventos. El sellado exige que
eventos y auditoría coincidan, así que rechazó el transporte y el controlador forzó el rol (opción A). No es un
defecto del controlador: faltó el evento de Codex y no hay forma de saber si el modelo recibió esa respuesta.

- Ocurrió 1 vez en las 30 sesiones de rol de estas repeticiones (6 corridas P1 × 5 roles).
- En la campaña ese caso se clasificaría `accepted_degraded` (infraestructura) y se podría repetir con `retry`.
- Aquí no se repitió: son corridas de calibración y se conserva tal cual.

## Estado de la política

`config/codex-release-p1.json` quedó otra vez con `model_execution_enabled=false`. Suite completa: 139 pruebas
pasan (126 anteriores más 13 del ejecutor de campaña).
