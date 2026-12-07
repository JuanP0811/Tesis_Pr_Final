# Evaluación: B1, P1 0.3.2 y P1 v4 en los 29 casos propios (2 repeticiones)

- Preregistro: `P1v4/agentesGPT/docs/PREREGISTRO_PROPIOS29.md` y adenda de degradados.
- La verdad (`privado_propios_v2/registro_fusionado_v4`) se abrió el 2026-12-06 con autorización del usuario, con las
  tres campañas terminadas.
- Script: `campana_propios29/evaluar_propios29.py`. Tablas completas: `tablas.txt`; datos: `por_corrida.csv`,
  `consultas.csv`, `senal_observable.csv`; gráficas `topk.png` y `estabilidad.png`.
- Cuenta el último intento de cada trabajo. Rechazo del finalizador = error. 58 corridas por método.

## P-1: exactitud

| | B1 | P1 0.3.2 | P1 v4 |
|---|---|---|---|
| Top-1 | 0,879 | 0,845 | 0,828 |
| Top-3 | 0,879 | 0,862 | 0,931 |
| MRR | 0,879 | 0,851 | 0,876 |
| Top-1 sin contar rechazos (salida cruda) | 0,966 | 0,983 | 0,897 |
| Corridas aceptadas | 0,914 | 0,862 | 0,931 |

- **Ninguna diferencia es significativa** (bootstrap por caso, IC95 incluye 0): B1 − P1 0.3.2 en Top-1 +0,03
  [−0,07; +0,14]; B1 − P1 v4 +0,05 [−0,09; +0,19]; P1 v4 − P1 0.3.2 −0,02 [−0,16; +0,12].
- La diferencia de Top-1 viene sobre todo de los rechazos del finalizador (B1 5, P1 0.3.2 8, P1 v4 4 de 58), no de
  elegir mal el servicio. Con la salida cruda, B1 y P1 0.3.2 aciertan casi siempre (0,97 y 0,98).
- P1 v4 con la salida cruda baja a 0,90 (−0,086 frente a 0.3.2, IC [−0,19; 0,00]), porque las consultas empeoran
  diagnósticos que eran correctos (ver P-2).
- Estratos fijados de antemano: sin los 7 casos de despliegue (22): 0,84 / 0,82 / 0,80; los 7 aparte: 1,00 / 0,93 / 0,93.
  Misma conclusión.
- Estabilidad (casos con 2/2 aciertos de 29): B1 22, P1 0.3.2 21, P1 v4 21.
- Por servicio (Top-1): checkoutservice 0,86 / 0,77 / 1,00; currencyservice 0,89 / 0,89 / 0,78;
  productcatalogservice 0,89 / 0,89 / 0,67.
- Evidencia citada (aceptadas): cita la verdad en 0,96 / 0,98 / 0,96; precisión de la evidencia 0,92 / 0,92 / 0,81.
- Tipo de falla: B1 lo emite en 37 de 58 (33 correctos), P1 0.3.2 en 23 (23), P1 v4 en 19 (18).

## P-2: consultas de P1 v4
- Consultó en 48 de 54 corridas aceptadas, con 1,67 consultas por corrida; se ejecutaron 48 controles.
- La ronda 0 ya acierta en el 100 % de esas corridas: las consultas solo podían empeorar. Resultado: 6 aciertos
  pasan a error (control: 1) y ningún error pasa a acierto. Efecto neto −6 frente a −1.
- Top-1 con consultas: ronda 0 1,00; final 0,875; control 0,98.
- Los 6 cambios están en case-2003, 2010, 2015 y 2022, el rca final elige `frontend` o `checkoutservice`.
- Fiabilidad de los veredictos A/B: k8s 14 de 14, metrics 17 de 17, logs 2 de 2, **traces 10 de 18 (0,56)**. Traces
  además responde "no observable" en 23 de 45 consultas. El rca sigue el veredicto en el 91 % de los casos.
- El problema es el mismo que en el holdout: la fuente de trazas apoya con frecuencia a la hipótesis falsa y el rca
  la sigue.

## Calidad de las fuentes (revisado con la verdad)
- La falla deja señal en alguna fuente en 28 de 29 casos (métricas, trazas o caída de llamadas). El único sin
  señal clara es case-2021 (pérdida de red en currencyservice): sin cambio de CPU, memoria ni de las llamadas, y con un
  aumento de latencia de 1,5 veces, bajo el umbral usado.
- **Eventos de Kubernetes:** en 19 de 29 casos hay un evento `Unhealthy` y **en los 19 apunta al servicio verdadero**.
  Los 7 casos de despliegue están entre ellos. En los otros 10 casos no hay ese atajo.
- Top-1 con evento / sin evento: B1 0,89 / 0,85; P1 0.3.2 0,87 / 0,80; P1 v4 0,95 / 0,60.
  Sin evento, P1 v4 baja más, y ahí es donde se concentran las equivocaciones.
- Reserva R2 del preregistro resuelta: los eventos con historia anterior a la ventana apuntaban al servicio verdadero.

## Costo (mediana de aceptadas)
| | B1 | P1 0.3.2 | P1 v4 |
|---|---|---|---|
| Tokens de entrada | 226 k | 850 k | 1 658 k |
| Llamadas a herramientas | 50 | 122 | 165 |
| Segundos | 82 | 452 | 745 |

## Sensibilidad (adenda)
- Con el primer intento de los 2 trabajos repetidos de v4 (case-2017 y 2029, ambos degradados): Top-1 0,845 y
  Top-3 0,948, frente a 0,828 y 0,931 con el último.

## Lectura
1. En estos casos limpios **no hay diferencia demostrable entre B1 y P1**, ni entre P1 0.3.2 y v4. A diferencia del
   holdout RCAEval, P1 0.3.2 no pierde frente a B1.
2. La mayor parte de la diferencia observada es **de formato** (rechazos del finalizador), no de diagnóstico.
3. Las consultas de v4 **no mejoran** el diagnóstico: aquí lo empeoran en 6 de 48 corridas, sobre todo sin evento
   de Kubernetes y por culpa de las trazas.
4. **La muestra es pequeña** (29 casos, 3 servicios, 2 repeticiones): los intervalos son amplios.
5. El conjunto resulta fácil por la fuente de Kubernetes: en 19 casos un evento señala al servicio. Conviene
   presentar siempre el estrato sin evento (10 casos).
