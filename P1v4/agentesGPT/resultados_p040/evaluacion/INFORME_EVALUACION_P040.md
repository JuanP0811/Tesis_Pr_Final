# Evaluación F8: B1 contra P1 v4 (p1-0.4.0) en el holdout RCAEval

- Preregistro: `docs/PREREGISTRO_P040.md`. Congelamiento `CONGELAMIENTO_p1-0.4.0.json` (bf6d5811…), sello de campaña
  `CONGELAMIENTO_p1-0.4.0-campana.json` (c44ee17e…).
- La verdad del holdout (`reps_egt_rcaeval/_privado/case_registry_24_holdout.json`) se abrió el 2026-12-05, con
  autorización del usuario y con las dos repeticiones terminadas.
- Script: `analisis/evaluar_p040.py`. Tablas completas en `tablas.txt`; datos en `por_corrida.csv`, `consultas.csv`
  y `costo_por_fase.csv`; gráficas `topk.png` y `estabilidad.png`.
- Comparación con p1-0.3.2: `analisis/datos/por_corrida_holdout_p032.csv`, copia idéntica (sha256 efa8d525…) del
  archivo de la evaluación archivada.

## P-1: exactitud (48 corridas por método; rechazo = fallo)

| Métrica | B1 | P1 v4 | B1 por rep | P1 v4 por rep | B1 − P1 v4 [IC95 bootstrap por caso] |
|---|---|---|---|---|---|
| Top-1 | 0,896 | 0,458 | 0,833 / 0,958 | 0,583 / 0,333 | +0,44 [+0,25; +0,63] |
| Top-3 | 0,896 | 0,854 | 0,833 / 0,958 | 0,917 / 0,792 | +0,04 [−0,06; +0,15] |
| MRR | 0,896 | 0,656 | | | +0,24 [+0,09; +0,38] |
| Top-1 sin contar rechazos (salida cruda) | 0,979 | 0,583 | | | +0,40 [+0,23; +0,56] |
| Aceptadas | 0,896 | 0,875 | | | +0,02 [−0,08; +0,13] |

- Estabilidad por caso (aciertos Top-1 de 2): B1 19 casos 2/2, 5 casos 1/2 y ninguno 0/2. P1 v4 7, 8 y 9.
- Por servicio raíz, Top-1:
  - checkoutservice: B1 0,81 y P1 v4 0,81;
  - currencyservice: B1 1,00 y P1 v4 0,06;
  - productcatalogservice: B1 0,88 y P1 v4 0,50.
- Confusión de P1 v4:
  - con currencyservice como verdad, elige checkoutservice en 13 de 16 corridas;
  - con productcatalogservice como verdad, elige recommendationservice en 6 de 16.
- Todas las pérdidas de B1 son rechazos del finalizador: B1 no elige nunca un servicio equivocado.
- Evidencia del primer puesto (aceptadas):
  - cita al servicio verdadero: B1 1,00 y P1 v4 0,88;
  - precisión de la evidencia: B1 0,77 y P1 v4 0,54.
- Tipo de falla: P1 v4 casi nunca lo emite (2 de 48), y B1 lo emite en 17 de 48 con 12 correctos.

## P-2: protocolo de consultas

**Uso.** 39 de las 42 corridas aceptadas consultaron, con 1,69 consultas por corrida en promedio. No hubo consultas
rechazadas, `rca_fallback` ni especialistas forzados. Se ejecutaron 39 controles.

**Transición del Top-1** en las 39 corridas con consultas y control:

| | Ronda 0 → final (P1 v4) | Ronda 0 → control (segunda pasada sin respuestas) |
|---|---|---|
| acierto → acierto | 18 | 23 |
| acierto → error | 7 | 2 |
| error → acierto | 1 | 4 |
| error → error | 13 | 10 |
| **Efecto neto** | **−6** | **+2** |

- La ronda 0 de P1 v4 tiene Top-1 0,69 sobre las 48 corridas, como p1-0.3.2 (0,67). Las respuestas lo bajan a 0,46.
- Una segunda pasada del rca sin respuestas no empeora el diagnóstico: el daño viene de las respuestas.

**Fiabilidad de las respuestas.** Se cuentan las 76 preguntas en las que la verdad era el origen de exactamente una
de las dos hipótesis.

| Especialista | Preguntas | Apoya la verdad | Apoya la falsa | Ambas / ninguna |
|---|---|---|---|---|
| metrics | 33 | 28 | 1 | 4 |
| traces | 39 | 6 | 32 | 1 |
| logs | 4 | 0 | 0 | 4 |

- traces apoya la hipótesis falsa en 32 de 38 veredictos A/B: casi siempre la del llamador (checkoutservice frente a
  currencyservice; recommendationservice o frontend frente a productcatalogservice). Es el mismo patrón del piloto 2
  y coincide con la auditoría de infraestructura: los spans de cliente de esas llamadas no son visibles en las trazas.
- metrics acierta casi siempre (28 de 29), pero sus preguntas suelen enfrentar al primer puesto, ya correcto, con
  un servicio de abajo (shippingservice, cartservice), así que confirman más de lo que corrigen.
- Origen de cada hipótesis extraído del texto («El origen es X»); revisado a mano en una muestra, sin fallos ni
  hipótesis sin origen.

**Seguimiento.** En 61 de 71 veredictos A/B (86 %), el Top-1 del rca siguiente coincide con el servicio apoyado.
Cuando el veredicto apoya a un servicio distinto del Top-1 previo (19 casos), el rca cambia a él en 10. El rca
obedece las respuestas, y traces lo lleva al llamador.

**Rechazos de P1 v4 (6).** Ocurren en el rca de la ronda 1 o 2. En 5 de 6, la ronda 0 acertaba, y la salida cruda
final acertaba en los 6. Es un costo propio del protocolo: más rondas, más oportunidades de que el finalizador
rechace.

## P-3: costo (mediana de las aceptadas)

| | B1 | P1 v4 |
|---|---|---|
| Tokens de entrada | 226 k | 1 426 k (6,3×) |
| Tokens de entrada en caché | 159 k | 1 083 k |
| Tokens de salida | 4,7 k | 29,1 k |
| Llamadas a herramientas | 43 | 128 |
| Segundos | 100 | 738 |

- Por ronda en P1 v4 (media por corrida): ronda 0, 720 k tokens de entrada y 375 s; ronda 1, 388 k y 152 s; ronda 2,
  380 k y 151 s. La mayor parte de las rondas 1 y 2 es el rca, que vuelve a leer el pool completo.
- El control, que no entra en P-3, tuvo una mediana de 266 k tokens y 101 s.

## Comparación exploratoria con p1-0.3.2 (mismos 24 casos, 3 repeticiones)

| | p1-0.3.2 | p1-0.4.0 |
|---|---|---|
| B1 Top-1 | 0,958 | 0,896 |
| P1 Top-1 | 0,667 | 0,458 |
| B1 Top-3 | 0,972 | 0,896 |
| P1 Top-3 | 0,903 | 0,854 |

- El código de B1 es idéntico entre versiones; su caída se debe a 5 rechazos del finalizador (en 0.3.2 fueron 2 de
  72).
- En currencyservice, P1 0.3.2 acertaba 0,33, la ronda 0 de v4 acierta 0,31 y el final de v4 0,06.

## Conclusión

1. **P-1.** P1 v4 es peor que B1 en Top-1 por 0,44 [0,25; 0,63], y peor que p1-0.3.2. En Top-3 no hay diferencia
   clara.
2. **P-2.** El protocolo de consultas empeora el diagnóstico: efecto neto −6, frente a +2 del control. La causa
   principal es que traces responde a favor del llamador y que el rca sigue esos veredictos.
3. **P-3.** P1 v4 cuesta 6,3 veces los tokens de entrada de B1 y 7 veces su tiempo.
4. **Lectura.** El problema de P1 no se resuelve preguntando a los especialistas cuando la fuente que debería
   discriminar (traces) no ve el lado cliente de la llamada. Preguntar amplifica esa ceguera.
5. **Reserva preregistrada.** El holdout no es ciego para el diseño de v4. Aquí la reserva juega en contra de la
   hipótesis de mejora, así que el resultado negativo es conservador.
