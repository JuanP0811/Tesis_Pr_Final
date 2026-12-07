# Changelog

## 1.0.0 — 2026-11-16

- Congelado canónico create-only de fuentes, recursos, perfiles y versiones.
- Verificación con diferencias por clave y códigos 0/2.
- Driver secuencial con autorizaciones fijas, conjunto cerrado de campaña,
  congelado previo, aislamiento por subprocesos y timeout de 1800 segundos.
- Continuación tras fallos sin reintentos ni eliminación de parciales;
  reanudación conservadora y agregado create-only.
- Bitácora con duración y stderr redactado; resumen sin relojes ni rutas.
- Pruebas unittest sintéticas con paquetes reales y auditoría de fuentes.
- Procedimientos de desarrollo/campaña y registro de limitaciones observadas.
