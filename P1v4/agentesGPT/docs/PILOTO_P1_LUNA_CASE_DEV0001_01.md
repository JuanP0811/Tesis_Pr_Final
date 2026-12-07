# Primer piloto real de P1 (Luna, case-dev0001) — intento fallido por defectos del controlador

Fecha: 14 de noviembre de 2026. Carpeta: `pilots/p1-luna-case-dev0001-01/`. Resultado del lanzador:
`rca_failed`, `diagnostic_result_accepted=false`. **No hay artefactos finales aceptados.**
Los archivos del intento se conservan intactos.

## Qué ocurrió

Se ejecutaron las cinco sesiones reales, secuenciales, sin sustitución de modelo. `model_verified`
sigue sin poder confirmarse.

| Rol | Estado | Entrada (de la cual en caché) | Salida | Llamadas MCP | Motivo |
| --- | --- | --- | --- | --- | --- |
| metrics | completado, rol forzado | 123.803 (71.168) | 3.510 | 25 | `findings_invalid`: un texto de 319 caracteres excedía la cota de 240 |
| logs | fallido, rol forzado | 193.277 (143.104) | 3.932 | 75 | sellado: "llamada MCP incompleta" |
| traces | completado, rol forzado | 98.673 (71.808) | 2.860 | 22 | `findings_invalid`: textos de hasta 375 caracteres |
| k8s | completado, rol forzado | 78.217 (60.288) | 1.961 | 14 | `findings_invalid`: textos de hasta 327 caracteres |
| rca | fallido | 4.179.592 (4.004.352) | 6.310 | 49 (45 páginas de `read_findings`) | sellado: "llamada MCP incompleta" |

Total medido: 4.673.562 tokens de entrada (4.350.000 aprox. en caché) y 18.573 de salida; 450 s de reloj.
Cuota y costo: no informados por el CLI.

El correlacionador sí entregó un diagnóstico (`currencyservice / oom_killed`, confianza 0,96), pero
no se acepta: se produjo con un pool donde los cuatro especialistas estaban forzados por los
defectos de abajo, y su sesión no pudo sellarse. No se recupera manualmente.

## Defectos encontrados (del controlador, no del modelo)

1. **Sellado y llamadas rechazadas.** El modelo añadió un argumento ajeno (`case_id`) a
   `get_topology` y `list_services`. El servidor las rechazó correctamente y Codex las reportó con
   estado `failed` y el texto del rechazo. El sellado trataba cualquier estado distinto de
   `completed` como llamada incompleta, aunque coincidiera con la auditoría. Eso invalidó las
   sesiones de `logs` y `rca`. B1 tiene la misma lógica en `transport_seal.py`; no falló porque
   en sus pilotos el modelo no envió argumentos ajenos. No se modificó B1: queda anotado para
   corregirlo junto con los demás cambios de B1 antes de la campaña.
2. **Cota de texto de los hallazgos.** El esquema de generación quita las cotas (`maxLength`), así
   que el modelo no conocía el límite de 240 caracteres y lo superó. Tres especialistas con
   hallazgos válidos fueron forzados por longitud.
3. **Consumo del correlacionador.** 45 páginas de 12.000 caracteres sobre un pool de 284 unidades;
   cada llamada reenvía el contexto acumulado, de ahí los 4,2 millones de tokens de entrada, casi
   todos en caché. Es el costo de que el correlacionador lea todos los registros crudos.

## Correcciones (sin modelo; 76 pruebas de P1 pasan)

- El sellado acepta un ítem `failed` solo si trae resultado, no trae error de transporte y su texto
  coincide con una entrada `denied` de la auditoría. Pruebas: rechazo legítimo, texto alterado,
  ítem sin resultado.
- Cota de texto de hallazgos: 240 → 2.000 caracteres (los textos reales llegaron a ~500).
- `P1Config.findings_page_chars` (24.000 por defecto) para las páginas de `read_findings`. Es un
  mecanismo interno de P1: no cambia lo que devuelven las herramientas de observación. Hipótesis
  por confirmar en el próximo intento: que Codex no trunque respuestas MCP de ese tamaño. Si las
  truncara, el sellado fallaría por diferencia con la auditoría, no se aceptaría un resultado
  incompleto en silencio.

La política `config/codex-release-p1.json` quedó de nuevo con `model_execution_enabled=false`:
un segundo intento requiere nueva autorización.

---

# Segundo intento (`pilots/p1-luna-case-dev0001-02/`): completado

Con las correcciones anteriores, las cinco sesiones terminaron sin intervención manual: ningún rol
forzado, `validation=passed`, `usage_complete=true`, cierre `controller_job_shutdown`
(`mcp_clean_close=false`, como en B1) en las cinco. `model_verified=null`; cuota y costo no informados.

| Rol | Entrada (en caché) | Salida | Llamadas MCP | Duración |
| --- | --- | --- | --- | --- |
| metrics | 126.494 (89.856) | 2.298 | 27 | 50,8 s |
| logs | 241.691 (189.440) | 5.987 | 60 | 120,8 s |
| traces | 164.558 (136.704) | 3.273 | 32 | 69,5 s |
| k8s | 68.349 (51.200) | 1.787 | 14 | 41,2 s |
| rca | 1.768.698 (1.617.280) | 4.183 | 22 (páginas de 24.000 caracteres) | 96,4 s |
| **Total** | **2.369.790 (2.084.480)** | **17.528** | **155** | **407 s de reloj** |

Frente al primer intento, el `rca` bajó de 4,18 a 1,77 millones de tokens de entrada. Frente a B1
(130.302 y 213.193 de entrada en sus dos corridas sobre el mismo caso), P1 consumió unas 11 a 18
veces más entrada y tardó 407 s frente a 58 y 89 s. Son dos corridas de B1 y una de P1: indicativo.

Diagnóstico: `currencyservice / oom_killed`, confianza 0,84 (B1: 0,97 y 0,96), 8 evidencias citadas,
mismo servicio y tipo que B1. No se consultó Ground Truth, no se calcula exactitud y no se afirma
superioridad. La calidad de las citas de este intento no se ha revisado todavía.

La política P1 quedó de nuevo con `model_execution_enabled=false`.
