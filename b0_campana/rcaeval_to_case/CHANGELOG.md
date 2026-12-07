# Changelog

## 1.0.0 — 2026-11-18

- Implementación aislada de `build_case` y CLI `python -m rcaeval_to_case build`.
- Exportación de seis archivos con constantes literales, diez candidatos y
  representación explícita de fuentes históricas ausentes.
- Agregación de trazas por span, normalización exclusiva de trazas, índice por
  `(traceID, spanID)`, filtros y percentiles lineales sin NumPy.
- Escritura create-only, rollback y salida determinista con JSON estricto.
- Pruebas íntegramente sintéticas, incluidas las rutas de error y la CLI.
