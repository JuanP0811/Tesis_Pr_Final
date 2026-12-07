### Trazas
- Agregados por arista (origen, destino y operación) y por fase: número de llamadas, número de
  errores y latencia p50 y p90 en milisegundos. Se filtran por src (origen) y dst (destino). Una
  arista con origen __root__ agrupa spans sin llamador identificado.
- Una misma llamada puede aparecer como arista cliente y como raíz servidor: no se suman ambas
  perspectivas.
- Solo hay trazas de los servicios que las reportan; la disponibilidad por servicio puede ser
  parcial o nula. Los agregados se exportaron por fase y no incluyen spans individuales.
