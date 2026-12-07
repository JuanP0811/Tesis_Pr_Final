# Adenda al preregistro EGT12 (2026-11-30, durante la campaña)

- Reglas de emparejamiento congeladas en `analisis/egt_matching.py`, sha256 `dc399c60f218ba187c45524f27d499b9e994ce6939eb03653b2fbeebb19ec10e`.
  Se escribieron antes de ver resultados, salvo una prueba con B1 case-0005. Se congelan cuando hay
  11 de 24 corridas terminadas y no se modifican después.
- Se añade una línea base de referencia, sin cambiar las métricas: la proporción de anotaciones Required o
  Supporting en la EGT de cada caso, es decir, la precisión que obtendría una cita elegida al azar entre las
  señales anotadas.
