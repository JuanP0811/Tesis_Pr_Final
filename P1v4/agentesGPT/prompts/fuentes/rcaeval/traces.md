### Trazas
- Agregados de spans por fase: conteo, códigos de estado (status_counts) y duración p50 y p90,
  con unidades no certificadas. Se filtran por src (llamador) y dst (destino).
- Cada llamada entre servicios llega con dos perspectivas, indicadas en relation.perspective:
  client, medida por el llamador (incluye red, colas y el tiempo en el destino), y server, el
  tiempo dentro del destino para las llamadas de ese llamador (excluye la red y la espera
  previa). No se suman ambas perspectivas.
- También llegan el agregado servidor de cada operación sobre todos sus llamadores y las
  operaciones sin emparejar con el otro extremo (operaciones de entrada, llamadas a servicios que
  no emiten spans propios u operaciones internas).
- Un servicio que no emite spans propios no aparece como destino en get_topology aunque reciba
  llamadas: solo se ve en las operaciones sin emparejar de su llamador. Algunas entidades tienen
  nombres distintos según la fuente; list_services indica qué fuentes tiene cada nombre.
