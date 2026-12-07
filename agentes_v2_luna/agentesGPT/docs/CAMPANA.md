# Ejecutor de campaña B1/P1 (29 casos)

Estado: **ejecutada el 15-nov-2026** para B1 y P1 sobre los 29 casos (`case-2001`..`case-2029`), una vez
cada método. Resultado: 29 aceptados por método. Registros por método en `RessultadosB1/` y `ResultadosP1/`
(ver *Resultados y registros*). Las políticas de B1 y P1 quedaron habilitadas para campaña
(`approval_scope` `b1_campaign_29` y `p1_campaign_29`, 32 hashes cada una: 3 de desarrollo y 29 del lock).

Código: [scripts/campaign.py](../scripts/campaign.py). Datos: `campaign/` (`config.json`,
`cases.lock.json`, `plan.json`, y al ejecutar `state.jsonl` y `runs/`). Pruebas:
`tests/test_campaign.py` (16, con corredor guionado; no invocan Codex).

El ejecutor está **fuera de `src/rca_gpt`** a propósito. B1 y P1 hashean `src/rca_gpt/*.py` y
`src/rca_gpt/p1/*.py` en cada preparación; un archivo nuevo ahí cambiaría la identidad de las corridas.

## Qué hace

| Comando | Consumo | Función |
| --- | --- | --- |
| `verify-cases` | ninguno | Comprueba los 29 casos: existe `manifest.json`, la proyección autorizada es válida y saneada, no hay manifiestos repetidos. Escribe `cases.lock.json` con el hash de cada manifiesto. |
| `plan` | ninguno | Orden aleatorio con semilla `20261115`; cada caso aparece con B1 y P1 consecutivos, en orden de método aleatorio. 58 trabajos. Se escribe una sola vez y lleva su hash. |
| `status`, `summary [--csv]` | ninguno | Estado por trabajo; ranking, tipo, tokens medidos, llamadas, tiempo y roles forzados. |
| `check-release` | ninguno | Solo lectura: lista qué falta en las políticas para habilitar la campaña. |
| `run --allow-model-request [--limit N] [--only b1\|p1] [--results-dir DIR] [--retry-infra]` | **cuota** | Ejecuta los trabajos pendientes en el orden del plan y reanuda donde se quedó. Con `--results-dir` (exige `--only`) guarda estado y registros por caso en `DIR`. Con `--retry-infra` reanuda también los fallos de infraestructura e interrumpidos (máx. 3 intentos por trabajo). Se detiene tras 2 fallos de infraestructura seguidos (posible cuota agotada). |
| `retry JOB --allow-model-request [--results-dir DIR] [--allow-quality-retry]` | **cuota** | Repite un trabajo en carpeta nueva (`-a2`). `--allow-quality-retry` es la excepción explícita para repetir un fallo de calidad. |

Cada trabajo ejecuta los mismos comandos que las corridas de calibración, como subproceso:
B1 `prepare → stage-launch → verify-isolation → run`; P1 `prepare → run`. Cada intento vive en
`campaign/runs/<método>-<caso>-a<n>`. El estado se guarda en `campaign/state.jsonl`, o en
`<results-dir>/estado.jsonl` si se usa `--results-dir` (solo se añade), así que un corte se reanuda sin
repetir nada. Tras cada trabajo se regeneran `casos/<caso>/registro.json`, `resumen.json` y `resumen.csv`.

## Reglas de repetición (decisiones 4 y 9 de DECISIONES_P1.md)

La clasificación sale de los artefactos en disco y no juzga el diagnóstico.

| Estado | Significado | ¿Se repite? |
| --- | --- | --- |
| `accepted` | hay `completed.json`; en P1, sin rol forzado o forzado solo por calidad | no |
| `accepted_degraded` | P1 aceptado con un rol forzado por causa de infraestructura | sí, con `retry` |
| `quality_failure` | el modelo entregó salida y el finalizador o el contrato la rechazó | solo una vez y por decisión explícita (`--allow-quality-retry`) |
| `infra_failure` | no hubo salida del modelo (CLI, cuota, sellado, aislamiento, plazo) | sí, con `retry` o `run --retry-infra` |
| `interrupted` | el controlador se cortó con la corrida abierta | sí, con `retry` o `run --retry-infra` |

Una repetición no se lanza sola: `run` deja el trabajo marcado y `retry` (o `--retry-infra`) la ordena de
forma explícita. El estado de un trabajo es el de su último intento; los anteriores quedan en el historial.
Los casos P1 con rol forzado salen con su lista en `summary` para presentarlos aparte.

## Antes de lanzar: cambios hechos

1. **Fixtures corregidos.** El usuario corrigió errores internos de 9 casos el 15-nov-2026 (`case-2006`,
   `2008`, `2009`, `2019`, `2021`, `2022`, `2027`, `2028`, `2029`) después de la primera verificación. La
   guarda del ejecutor detectó el cambio de manifiesto y se detuvo sin consumir cuota. Se archivó el lock y
   el plan anteriores en `campaign/archivo-lock-previo/`, se reverificaron los 29 casos y se regeneró el plan
   (misma semilla, mismo orden). **Todas las corridas de la campaña usan los datos corregidos.**
2. **Políticas.** `config/codex-release.json` y `config/codex-release-p1.json`: `campaign_enabled=true`,
   `model_execution_enabled=true` y los 29 hashes del lock más los 3 de desarrollo.
3. **Código de P1.** `require_release_p1` (`src/rca_gpt/p1/runner.py`) ya no exige `campaign_enabled is False`;
   solo exige que sea booleano y sigue comprobando el hash del caso contra la lista autorizada. Junto con la
   variante B del `rca` (decisión 7), esto cambió archivos hasheados de P1: **las 12 repeticiones de
   desarrollo de P1 se hicieron con el controlador anterior** (el `rca` leía todo el crudo).
4. **Verificación previa.** Una corrida de P1 sobre `dev0001` con el flujo nuevo
   (`pilots/ver-p1b-dev0001`): 4 especialistas completos, sin roles forzados, diagnóstico validado,
   0,69 M tokens de entrada, 377 s.
5. **Autorización del usuario** para consumir cuota (B1 y P1), dada el 15-nov-2026.

## Resultados y registros

Cada carpeta de resultados contiene `estado.jsonl` (bitácora de intentos), `casos/<caso>/registro.json`
(estado e historial) con `diagnosis.json`, `evidence-package.json`, `execution.json` y `completed.json` de la
corrida aceptada, y `resumen.csv`/`resumen.json` con una fila por caso. Las carpetas completas de cada corrida
(eventos de Codex, auditoría MCP) están en `campaign/runs/<método>-<caso>-a<n>`.

| | B1 (`RessultadosB1/`) | P1 variante B (`ResultadosP1/`) |
| --- | --- | --- |
| Aceptados | 29 de 29 | 29 de 29 |
| Con diagnóstico / abstenciones | 28 / 1 (`case-2024`) | 26 / 3 (`case-2007`, `2008`, `2023`) |
| Casos con más de un intento | 2 (`case-2002`, `case-2017`) | 1 (`case-2021`) |
| Roles forzados | no aplica | 1 (`case-2002`, metrics: `findings_invalid`) |
| Tokens de entrada / salida | 5,70 M / 0,17 M (incluye los 2 reintentos) | 18,74 M / 0,44 M |
| Tiempo acumulado de ejecución | unos 58 min | unos 186 min |
| Por caso | 127–294 k entrada, 75–171 s | 490–890 k entrada, 316–538 s |

Notas para la memoria de tesis:

- **B1, `case-2002` y `case-2017`.** El primer intento fue `quality_failure`: el modelo citó un registro que sus
  herramientas no le habían devuelto ("Cita de evidencia no entregada en esta ejecución"). Por decisión
  del usuario se repitieron una vez (`-a2`) y ambos quedaron aceptados. Es una excepción a "una corrida por caso y
  método" y debe reportarse. El primer intento sigue en `campaign/runs/b1-<caso>-a1`.
- **P1, `case-2021`.** El primer intento (`-a1`) quedó interrumpido cuando venció el límite de 2 horas del
  proceso en segundo plano de la primera tanda (no fue cuota ni fallo del método) y consumió cuota parcial.
  Se reanudó con `run --retry-infra` y el segundo intento (`-a2`) fue aceptado. La primera tanda había aceptado
  18 casos; la reanudación ejecutó los 11 restantes sin repetir ninguno aceptado.
- **P1, `case-2002`.** El especialista de métricas citó un ID que no había recibido, su hallazgo se rechazó y el
  rol quedó forzado (reportar aparte, decisión 4). La corrida continuó con los otros tres.
- **Diseño distinto entre repeticiones y campaña.** Las repeticiones de desarrollo de P1 (`pilots/rep-p1-*`) usan la
  variante A; la campaña usa la B. No deben mezclarse en un mismo análisis de variabilidad.
- **Sin evaluación todavía.** Ningún resultado se ha comparado con el Ground Truth.

## Reanudar si se agota la cuota

El ejecutor se detiene tras 2 fallos de infraestructura seguidos. Para continuar sin repetir lo aceptado:

```
.venv-native/Scripts/python.exe -B scripts/campaign.py run --only <b1|p1> --results-dir <RessultadosB1|ResultadosP1> --allow-model-request --retry-infra
```

Los procesos en segundo plano tienen un límite de 2 horas: lanzar con el `timeout` máximo y reanudar si se corta.

## Qué no cubre

- Ninguna medida de exactitud: no se consulta Ground Truth.
- El ejecutor no impone presupuesto de tokens ni de llamadas (solo los topes de seguridad por sesión de
  500 llamadas y 1800 s, iguales en B1 y P1). Los tokens se reportan tal como los mide el CLI.
- Cuota y costo no los informa el CLI.
