# Changelog

## 1.0.0 — 2026-11-18

- Paquete `case_to_pilot_rcaeval` con API `convert_case` y CLI `convert`.
- Validación offline de manifest y metadatos/esquemas Parquet con límites por
  fuente, autorización y alcance explícitos, rechazo de symlinks y preflight.
- Publicación exclusiva, copia byte-idéntica, manifest mínimo y hashes releídos.
- Permisos históricos compatibles con `PilotPermit`, unidades RCAEval s/s/us y
  auditoría canónica sin contenido de observaciones.
- Limpieza de escrituras parciales, preservación de contenedores compartidos y
  rechazo explícito de identificadores incompatibles con el piloto instalado.
- Suite de 24 pruebas sintéticas con aceptación real del permiso/proyección,
  CLI en proceso, determinismo y fallos de publicación.
