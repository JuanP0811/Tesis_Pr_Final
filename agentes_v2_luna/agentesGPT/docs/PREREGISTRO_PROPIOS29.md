# Preregistro: B1, P1 p1-0.3.2 y P1 v4 (p1-0.4.0) en los 29 casos propios recolectados de nuevo

Escrito el 2026-12-05, antes de lanzar ninguna corrida sobre estos casos. El usuario ordenó la campaña ese día.
La verdad de estos casos **no se abre** hasta que terminen todas las corridas.

## Casos
- case-2001..2029, copia de `C:\rca_runs\export_propios_v4\` (`fixtures_propios_v4`). Exportador 0.3.0; ventanas de
  300 s antes y 300 s después; logs recuperados desde Loki (declarado en `manifest.logs_recuperados`).
- Mismo `cases.lock.json` (sha256 af5e0bf1…) en las cuatro carpetas de campaña.
- Auditoría ciega previa: `auditoria_propios_v4/AUDITORIA_export_propios_v4.md`.
- **Exposición que se declara:** quien prepara la campaña vio por accidente el servicio y la familia de falla de
  case-2007, 2008, 2018, 2019, 2024 y 2026 en un informe de recolección. Los agentes no tienen acceso, y ningún
  prompt, parámetro ni caso cambió después.

## Métodos, orden y repeticiones
| Paso | Versión | Métodos | Carpetas | Semillas |
|---|---|---|---|---|
| 1 | p1-0.3.2 (congelada) | B1 y P1, entrelazados | `campaign_p032_propios29_r1`, `_r2` | 20261207, 20261208 |
| 2 | p1-0.4.0 | solo P1 v4, con control | `campaign_p040_propios29_r1`, `_r2` | 20261217, 20261218 |

- Orden de ejecución: 0.3.2 r1, 0.3.2 r2, v4 r1, v4 r2. Una carpeta empieza solo si la anterior terminó.
- Modelo `gpt-6-luna`, razonamiento `high`, Codex 0.167.2; límites por sesión sin cambios.
- B1 no se repite con v4: su código es idéntico. P1 v4 se compara con ese B1; no están entrelazados en el tiempo.

## Cambios respecto de las versiones selladas (solo habilitación)
- `agent_runtime/case_source.py`: se acepta el exportador 0.3.0 (autorizado por el usuario).
- Políticas: se añaden los 29 hashes; alcances `p032_propios29_luna` y `p040_propios29_luna`; sus dos tests.
- Ningún prompt, esquema ni lógica de diagnóstico cambia.

## Reglas de ejecución
- Fallo de calidad: no se repite y cuenta como error.
- Cuota: el lanzador espera al reinicio de la ventana y reanuda el mismo trabajo en una carpeta nueva. Los intentos
  perdidos por cuota no cuentan para el tope.
- Otros fallos de infraestructura: hasta 3 intentos por trabajo.
- P1 aceptado con un especialista forzado se reporta aparte; se repite solo si la causa fue la cuota.
- En v4, una respuesta fallida queda `sin_respuesta` y un `rca.r<n>` fallido conserva el diagnóstico anterior.

## Evaluación (al terminar todo)
- Primarias: Top-1 y Top-3 del servicio raíz sobre las 58 corridas de cada método (rechazo = error), por
  repetición, aciertos por caso sobre 2, y diferencias B1 − P1 0.3.2, B1 − P1 v4 y P1 v4 − P1 0.3.2 con bootstrap
  por caso. `frontendservice` equivale a `frontend`.
- Secundarias: MRR, evidencia del primer puesto, tipo de falla, abstenciones, tokens, llamadas y tiempo.
- P1 v4: transición de la ronda 0 al final frente al control, fiabilidad de los veredictos y seguimiento.
- **Estratos fijados de antemano:** todos los casos; sin los 7 casos con despliegue visible (2002, 2004, 2009, 2011,
  2013, 2014, 2016); y esos 7 aparte.
- Antes de interpretar errores se revisa, con la verdad, si cada falla deja señal en alguna fuente. Ningún caso se
  excluye del análisis principal por ese motivo.

## Reservas de datos (iguales para los tres métodos)
- R1 despliegue visible en 7 casos; R2 eventos con historia anterior a la ventana (2018, 2019, 2021, 2022, 2023,
  2028, 2029); R3 un reinicio antiguo en 8 casos.
- R4 sin trazas en `adservice`, `cartservice` y `shippingservice`; `productcatalogservice` casi no escribe logs; las
  métricas no incluyen red, latencia ni errores.
- R5 la memoria de `paymentservice` crece a lo largo de la recolección.
- R6 las cifras no son comparables directamente con las campañas sobre los 29 casos antiguos.
