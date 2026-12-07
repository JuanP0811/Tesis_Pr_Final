# p1-0.4.0: el rca consulta a los especialistas

Aprobado por el usuario el 2026-12-03. Trabajo en `Tesis/P1v4`, separado de p1-0.3.2 (congelada en
`agentes_v2_luna`, solo lectura). P1v4 tiene su propio Python (`agentesGPT/.venv-native`) y su propio Codex 0.167.2
(`P1v4/tools`), y `tests/test_separacion_p032.py` impide que se vuelva a apuntar a la versión congelada.

## Motivación

En los 28 errores Top-1 de P1 en la campaña p1-0.3.2, el rca tenía la evidencia del servicio verdadero y la citó,
pero eligió al llamador. B1, con el mismo modelo, acertó esos casos. La v4 permite al rca pedir a un especialista una
observación que distinga entre dos hipótesis, en vez de decidir solo con el pool de la ronda 0.

## Protocolo: rondas mediadas por el controlador

```
Ronda 0   especialistas (igual que p1-0.3.2) → pool v0 sellado
          rca → diagnóstico provisional + consultas (0–3)
              └─ 0 consultas → es el diagnóstico final
Ronda n   el controlador valida, ciega y agrupa las consultas por especialista
          <esp>.r<n>: UNA sesión nueva por especialista consultado, que responde todas sus preguntas
          respuestas validadas (citas contra la auditoría de ESA sesión) → pool v<n> sellado (v<n-1> intacto)
          rca.r<n>: lee el pool v<n> → diagnóstico (+ consultas si queda ronda)
Ronda 2   rca.r2 está obligado a diagnosticar
```

- **Topología centralizada.** Los especialistas no hablan entre sí; el controlador media, valida y registra cada
  mensaje. Kim et al. (2025) miden más amplificación de errores sin un punto central de verificación (≈17× frente a
  ≈4×, a nivel de traza).
- **Mensajes tipados y citas validadas.** La pregunta y la respuesta tienen esquema JSON cerrado. Equivale al Query
  Interaction Protocol de FIPA: `no_observable` cumple el papel de refuse/failure. Responde a los fallos de
  desalineamiento entre agentes de MAST (Cemri et al., 2025).
- **Dos hipótesis con predicciones.** Cada consulta trae `hipotesis_a`, `hipotesis_b`, `si_a_se_observaria`,
  `si_b_se_observaria` y `pregunta`. El controlador rechaza hipótesis iguales y predicciones iguales, porque una
  pregunta así no discrimina. Base: hipótesis en competencia de TopoEvo (2026) y preguntas por ganancia de
  información de Uncertainty of Thoughts (NeurIPS 2024).
- **Ciego.** El especialista ve las hipótesis como 1 y 2, en un orden barajado con una semilla determinista
  (caso, ronda, id de pregunta) que queda registrada. Nunca recibe el ranking ni la confianza del rca. Esto reduce la
  complacencia del especialista.
- **Sesiones nuevas, sin `codex exec resume`.** Cada respuesta es una instancia nueva (`logs.r1`) con su carpeta,
  servidor MCP, auditoría, etapa y sondas de aislamiento. Reutiliza el aislamiento ya probado: `exec resume` no
  acepta `--cd` ni `-s`. Además, evita que el especialista se ancle en sus conclusiones previas.
- **El rca siempre diagnostica.** El esquema de p1-0.3.2 se mantiene y se le añade `consultas` (máximo 3). Así
  cada caso deja un ranking antes y después de las respuestas, y el finalizador no cambia.
- **Propiedad de equivalencia.** Los prompts y esquemas de p1-0.3.2 no se modifican (ver
  `tests/test_p1_instancias.py`). Con 0 consultas, la ejecución es la de p1-0.3.2.

## Topes

| Parámetro | Valor |
|---|---|
| Rondas de consulta | 2 |
| Consultas por ronda | 3 |
| Sesión de respuesta | 60 llamadas, 600 s |

## Fases

| Fase | Contenido | Estado |
|---|---|---|
| F0 | Versión `p1-0.4.0`. Campaña bloqueada en B1 y P1. Ejecución de P1 bloqueada hasta F5. | hecho 2026-12-03 |
| F1 | `src/rca_gpt/p1/consultas.py`: esquemas, validación, ciego, agrupación y validación de respuestas. | hecho 2026-12-03 |
| F2 | Instancias `rol.r<n>`: `prepare_instance` y `load_instance`; etapa, especificación, sesión, servidor y CLI por instancia; test de equivalencia. | hecho 2026-12-03 |
| F3 | Plantillas nuevas `rca-consultas.md`, `rca-ronda.md` y `specialist-answer.md`; las de 0.3.2 no cambian. | hecho 2026-12-03 |
| F4 | Bucle de rondas en `run_p1`, pool por versiones (`pool-r<n>`, encadenado por sello), bitácora `rondas.json` que se publica como `artifacts/consultas.json`, finalizador y libro de fases con instancias, `P1Config.max_rondas`/`answer_*`. | hecho 2026-12-03 |
| F5 | Inspección del catálogo nativo (`scripts/inspeccion_p040.py`): 5 roles más `traces.r1` y `rca.r1`, en case-0001 y case-2001, todo aprobado con una sola política. Esquemas de generación conformes a la salida estricta. Sondas reales de aislamiento de instancias (`scripts/sondas_p040.py`) correctas. `model_execution_enabled=true`, campaña bloqueada. | hecho 2026-12-03 |
| F6 | Piloto 1 (`scripts/piloto_p040.py`, `analisis/piloto_p040.py`): 5 casos EGT12 × 1. Resultado abajo. Pendiente: ajuste del disparador de consultas y piloto 2. | en curso |

### Piloto 1 (2026-12-03/04, gpt-6-luna high)

Los casos se fijaron antes de correr: 0002, 0009 y 0004, donde P1 0.3.2 acertó 1/3, 1/3 y 0/3, y 0005 y 0011,
donde acertó 3/3.

| Caso | Verdad | Top-1 por ronda | Consultas |
|---|---|---|---|
| 0002 | currencyservice | currency ✓ → currency ✓ (control: currency ✓) | 1 a logs, veredicto `ninguna` |
| 0009 | currencyservice | currency ✓ | 0 |
| 0004 | productcatalogservice | recommendationservice ✗ (catálogo 2.º, 0,43) | 0 |
| 0005 | checkoutservice | checkout ✓ | 0 |
| 0011 | productcatalogservice | productcatalog ✓ | 0 |

- La infraestructura funcionó: ninguna sesión falló, la ronda 1 se cerró bien en 0002 y el control se ejecutó.
- **El rca casi no consulta (1 de 5).** En 0004 y 0009 sus `limitations` dicen que la evidencia no separa a los
  dos primeros candidatos y aun así no preguntó. El disparador del prompt ("solo si la respuesta podría cambiar tu
  primer puesto") resulta demasiado restrictivo en la práctica.
- La única consulta discriminaba poco ("contribuye" frente a "la demora está en checkout o en la red").
- Los aciertos de 0002 y 0009 se dieron en la ronda 0, no gracias a una consulta. Con una sola repetición no se
  distinguen del ruido de muestreo: 0.3.2 acertó 1 de 3 en ambos.
- Costo: mediana de 0,92 M tokens de entrada y unos 9 min por caso (P1 0.3.2: 0,68 M y 7 min).

### Piloto 2 (2026-12-04): disparador objetivo

Solo cambia `prompts/p1/rca-consultas.md`:
- **Disparador objetivo.** Si las limitations del rca reconocen que la evidencia no separa a dos servicios del ranking,
  o si el segundo puesto sigue siendo un origen plausible, el rca debe hacer al menos una consulta que enfrente a
  esos dos servicios. La lista vacía queda solo para dos casos: el primer puesto tiene una observación propia que el
  segundo no explica, o ninguna fuente disponible puede distinguirlos.
- **Hipótesis con origen explícito.** Cada hipótesis nombra un servicio de origen distinto.

Mismos 5 casos, salida en `piloto_p040_v2/`, análisis con `analisis/piloto_p040.py piloto_p040_v2`. Estos 5 casos
quedan gastados como casos de desarrollo y no entran a ninguna evaluación final.

| Caso | Verdad | Top-1 r0 → r1 → r2 | Veredictos (pregunta → destino) | Control |
|---|---|---|---|---|
| 0002 | currency | checkout → checkout → checkout ✗ | metrics: apoya currency; traces: apoya checkout | checkout |
| 0009 | currency | checkout → currency ✓ → currency ✓ | traces: ninguna; traces: apoya currency | checkout |
| 0004 | productcatalog | catalog ✓ → ✓ → ✓ | traces: ninguna; logs: apoya recommendation | catalog ✓ |
| 0005 | checkout | ✓ → ✓ → ✓ | traces: apoya checkout; logs: ambas | checkout ✓ |
| 0011 | productcatalog | catalog ✓ → catalog ✓ → recommendation ✗ | metrics: apoya catalog; traces: apoya recommendation | recommendation |

- **El disparador funciona.** El rca consultó en 5 de 5 casos y usó las 2 rondas, con 1 pregunta por ronda. Todas
  las preguntas enfrentan "origen X" con "origen Y", que era lo buscado.
- **Precisión.** Top-1 final de 3/5 (piloto 1: 4/5). Hubo 2 cambios: 0009 pasó hacia la verdad y 0011 se alejó de
  ella. Saldo neto: 0.
- **El control muestra mucho ruido.** Una segunda pasada sin respuestas también cambia a recommendation en 0011. Ese
  cambio no puede atribuirse a la respuesta.
- **Las respuestas no son fiables a favor de la verdad.** De 10, 4 apoyan la verdad, 3 al llamador, 2 son
  `ninguna` y 1 es `ambas`. Las de traces apuntan al llamador en 0002 y 0011, lo que coincide con la auditoría de
  spans cliente ocultos.
- **El rca no siempre sigue la respuesta.** En 0002 metrics apoyó currency y el rca mantuvo checkout.
- **Costo.** Unos 1,7 M tokens de entrada (mediana) y unos 14 min por caso: alrededor de 1,85× el piloto 1 y 2,5× P1
  0.3.2.

**Decisión (usuario, 2026-12-04):** se congela la versión del piloto 2 sin más ajustes. F6 queda cerrada.

**F7 (2026-12-04).** Por orden del usuario, la campaña corre en el **holdout RCAEval** (24 casos, case-0013..0036),
no en los 29 propios, porque su nueva recolección no está terminada. Se hacen 2 repeticiones y control en todas las
corridas con consultas. Todo está en `docs/PREREGISTRO_P040.md`.
- Congelamiento: `CONGELAMIENTO_p1-0.4.0.json`, hash agregado `bf6d5811…`, 204 archivos. Se recongeló con la
  orquestación de campaña y la habilitación. El primero, `e527e606…`, no se usó en ninguna corrida.
- Sello de campaña: `CONGELAMIENTO_p1-0.4.0-campana.json`, `c44ee17e…`.
- Carpetas: `campaign_p040_holdout_r1` (semilla 20261205) y `campaign_p040_holdout_r2` (semilla 20261206).
- Lanzador: `scripts/lanzar_p040.ps1`. Hace r1, después un reintento de los fallos de infraestructura, y solo si
  todo quedó limpio pasa a r2. Bitácora en `campaign_p040_lanzador.log`.
- Lanzada el 2026-12-04 a las 15:00.
| F7 | `PREREGISTRO_P040.md` y campaña contra B1 en los 29 casos propios recolectados de nuevo. | pendiente |
| F8 | Análisis: preguntas, destinos, veredictos, cambios provisional→final (hacia la verdad o alejándose) y costo por ronda. | pendiente |

## Condición de control

En los casos con preguntas se reanuda el rca en una sesión nueva sin respuestas nuevas. Mide cuánto cambia el
ranking por una simple segunda pasada (inestabilidad del muestreo) y lo separa del efecto de la comunicación
("Not All Flips Are Conformity", 2026). Es obligatoria en el piloto, y en la campaña si la cuota alcanza.

## Decisiones de implementación (F3–F4)

- **El especialista que responde no recibe su informe de la ronda 0.** Investiga de nuevo, centrado en la
  pregunta. Así su respuesta es una observación independiente y no una defensa de lo que ya dijo. El costo es
  repetir algunas consultas, acotado a 60 llamadas por sesión.
- **El rca de la ronda n no recibe su ranking provisional.** Recibe las consultas que hizo (las aceptadas con su
  `pregunta_id` y las descartadas con su motivo) y relee el pool completo. Así se reduce el anclaje y su
  diagnóstico refleja toda la evidencia. El ranking provisional queda en la bitácora, para medir el cambio.
- **Destinos posibles.** Solo los especialistas con fuente recolectada y no forzados en la ronda 0. Volver a
  consultar a uno que falló sería un reintento, y la política de P1 no reintenta.
- **Fallos.** Si falla una sesión de respuesta, sus preguntas quedan `sin_respuesta` con una nota del controlador,
  y el caso sigue. Si falla `rca.r<n>`, se conserva el diagnóstico del rca anterior y se registra en
  `rca_fallback`.
- **Última ronda.** El prompt le pide a `rca.r2` que entregue `consultas` vacío. Si aun así trae consultas, se
  ignoran y se registran (`ultima_ronda_consultas_ignoradas`).
- **Citas del diagnóstico final.** Se validan contra la auditoría de la sesión rca final. Un registro que solo
  recibió un rca anterior no es citable.
- **`max_rondas=0`** reproduce el prompt y el esquema del rca de p1-0.3.2 (`tests/test_p1_rondas.py`).

## F8: evaluación de la campaña en el holdout (2026-12-05)
La verdad del holdout se abrió con autorización del usuario. Script `analisis/evaluar_p040.py`, informe
`resultados_p040/evaluacion/INFORME_EVALUACION_P040.md`.

- Top-1: B1 0,896 y P1 v4 0,458. B1 − P1 = +0,44 [+0,25; +0,63]. Top-3: 0,896 y 0,854.
- La ronda 0 de P1 v4 acierta 0,69, como p1-0.3.2. Las respuestas la bajan; efecto neto −6 frente a +2 del control.
- traces apoya la hipótesis falsa (el llamador) en 32 de 38 veredictos A/B; metrics acierta 28 de 29. El rca sigue
  el veredicto en el 86 % de los casos.
- Costo: 6,3 veces los tokens de entrada de B1.
- Conclusión: el protocolo de consultas no corrige el sesgo hacia el llamador; lo amplifica, porque la fuente que
  debería discriminar no ve el lado cliente de las llamadas.

## Referencias

- Cemri et al., *Why Do Multi-Agent LLM Systems Fail?*, NeurIPS 2025, arXiv:2503.13657.
- Kim et al., *Towards a Science of Scaling Agent Systems*, arXiv:2512.08296.
- Tian et al., *GALA*, arXiv:2508.12472. Mismo dataset RCAEval RE2-OB; tope de 6 iteraciones.
- Wang et al., *TopoEvo*, arXiv:2605.15611. Hipótesis en competencia contra el sesgo hacia el síntoma de abajo.
- Hu et al., *Uncertainty of Thoughts*, NeurIPS 2024, arXiv:2402.03271.
- Hong et al., *MetaGPT*, arXiv:2308.00352. Pool de mensajes compartido.
- FIPA Query Interaction Protocol (XC00027).
- Zhang et al., *mABC*, Findings of EMNLP 2024.
- Anthropic, *How we built our multi-agent research system* (2025). Costo en tokens de los sistemas multiagente.
- *Not All Flips Are Conformity*, arXiv:2606.00820.
- *The Cost of Consensus*, arXiv:2605.00914.
