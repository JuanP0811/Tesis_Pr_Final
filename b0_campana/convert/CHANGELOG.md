# Changelog

## 1.0.0

* Conversión local de `metrics.json` y `logs.jsonl` al formato de entrada B0.
* Suma de pods por timestamp, nulls tipados y ventanas semiabiertas asimétricas.
* Filtrado de logs mediante `PRIVATE_TEXT`, identidad por servicio y orden estable.
* Manifest RE2 mínimo, permisos `2.0.0-i5a` por propósito y auditoría canónica.
* Publicación create-only, hashes SHA-256 de archivos finales y Parquet Snappy
  determinista sin metadatos pandas.
* CLI con código 2 ante errores y colisiones.
* 21 pruebas sintéticas: contratos A1–A7, ambos propósitos, determinismo completo,
  protección contra sobrescritura y frontera real de un millón de logs.
