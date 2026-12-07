# Changelog de la copia de campaña

## 0.1.0+campana1

- Ventanas independientes de referencia/análisis, enteras, entre 60 y 3600 s y
  contiguas; ocupación por segundo y validación ligadas a cada fase.
- Permisos explícitos `development_integration` y `campaign_evaluation`, con
  scope único de 1..64 identificadores y exclusión de reservados coherente.
- Identificadores externos `case-devNNNN`, conservando los numéricos existentes
  y la convención de nombres de archivos.
- Etiquetas de campaña en reporte/envelopes, procedencia y digest de permiso;
  validación de publicación y schema de ambas variantes.
- Permiso legado de once claves y bytes de publicación 720/720 conservados bajo
  fixture determinista capturada antes de editar.
- Pruebas autocontenidas artificiales, regresión por hashes de código numérico
  protegido y herramienta de SHA-256 del árbol fuente y recursos JSON.
- Formato congelado `2.0.0-i5a`, políticas y parámetros sin cambios.

Los resultados reales y las dependencias heredadas ausentes se documentan en
`INFORME_core_campana.md`; esta versión no declara una suite completa verde.
