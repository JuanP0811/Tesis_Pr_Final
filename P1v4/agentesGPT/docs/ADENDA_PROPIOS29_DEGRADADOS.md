# Adenda al preregistro de los 29 casos propios: corridas de P1 v4 con un especialista forzado

Escrita el 2026-12-06, con la repetición 1 de P1 v4 en curso (18 de 29 corridas) y después de ver 2 corridas degradadas.
No se había abierto ninguna verdad.

## Contexto
El preregistro dice que un P1 aceptado con un especialista forzado se reporta aparte y solo se repite si la causa fue
la cuota. Al ver dos casos (case-2017: tiempo agotado en el especialista de trazas; case-2029: transporte incompleto
en el de logs), el usuario decidió repetir los degradados, como se hizo en campañas anteriores.

## Regla (sustituye a la del preregistro solo en este punto)
- Toda corrida de P1 v4 en `accepted_degraded` se repite en una carpeta nueva después de terminar la campaña, hasta
  3 intentos en total por trabajo.
- Cuenta el **último intento**. Los anteriores quedan en `state.jsonl` y se reportan: si un reintento termina en
  fallo de calidad, ese es el resultado del trabajo.
- Si tras 3 intentos sigue degradada, se conserva como degradada y se reporta aparte.
- En el análisis se reporta además la sensibilidad con el primer intento.
- El control se vuelve a ejecutar en el reintento, con la misma regla.
- Se decidió después de ver 2 de 18 corridas; no hay otro cambio. p1-0.3.2 no tiene corridas degradadas.

## Ejecución
`campana_propios29/reintentar_degradados.py` espera a que termine el lanzador principal, y solo si terminó con
`FIN CAMPAÑA`. Después repite los degradados de `campaign_p040_propios29_r1` y `_r2`, esperando la cuota igual que el
lanzador.
