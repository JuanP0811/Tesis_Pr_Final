# Changelog

## 0.3.1

### Corregido

- Loki distingue cero streams (`missing` en `missing_signals.json`, volumen no
  exacto) de una fase sin lineas con streams en el rango total (cero exacto).
  Filtrar por una etiqueta `service` ausente podia aparentar ceros legitimos.
- La paginacion conserva todas las entradas en fronteras con igual nanosegundo,
  deduplica por timestamp, labels y contenido, y no avanza saltando datos.

### Añadido

- `LokiCollector.collect_selector`: solo logs con selector arbitrario y ventana
  exacta; comparte paginacion, recorte, whitelist de campos y saneamiento de
  metadatos experimentales con `collect_service`. Permite selectores historicos
  sin cambiar el selector `service` usado en exportaciones normales.
- Helpers compartidos de volumen y ausencias; pruebas HTTP sinteticas.

## 0.3.0

### Añadido

- `--other-intervals`, con prioridad sobre instantes, y evaluación `v2-intervalos`
  por intersección con fallas ajenas y cola configurable `--window-margin-seconds`
  (120 s). Tocar sin cruzarse es limpio.
- Restauración desconocida: duración asumida `--assumed-fault-duration-seconds`
  (360 s) más dos márgenes; se conserva la suposición y el fin efectivo.
- `criterio_version` en manifiesto/detalle, segundos de solape total y por fase.
- `--require-clean-window`: manifiesto false persistido y código 4 con motivo
  en stderr. Sin el flag sigue permitiéndose exportar una ventana sucia con 0.
- Pruebas sintéticas de bordes, regresión, parsing, prioridad y códigos CLI.

### Cambiado

- Preflight pasa del código 4 al **6** para reservar 4 al nuevo bloqueo.
  Help, README y DECISIONES describen todos los códigos y esta migración.
- `--other-injections` mantiene su regla original con versión `v1-instantes`.
- Versión del paquete y del exportador en manifiestos: 0.3.0.

## 0.2.0

### Añadido

- Protección de memoria previa a cualquier consulta HTTP Jaeger, con umbral configurable
  `--jaeger-memory-guard` (0.7 a priori), medidas recientes y razones explícitas.
- Snapshots antes/después de Jaeger mediante el wrapper de solo lectura; registro de
  reinicios, terminaciones y reemplazos, con agregados parciales y no confiables.
- Volumen de logs por servicio/fase en `metrics.json.log_volume`, incluidos ceros y
  campo `exacto`.
- Pruebas sintéticas de protecciones y medidas, y control automático de anonimato con
  prueba deliberada de sensibilidad revertida.

### Cambiado

- Sondeo Jaeger posterior a la protección; memoria desconocida usa 30 s / 300 trazas.
- Se deja de generar `no_lines_in_phase` como señal ausente.
- Temporales de pruebas dentro del proyecto y errores de endpoints totalmente sintéticos.
- Documentación de límites, esquemas y significado de ausencia de trazas y logs.

Los casos históricos de desarrollo no se regeneran.
