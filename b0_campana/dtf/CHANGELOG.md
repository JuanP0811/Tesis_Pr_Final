# CHANGELOG

## 1.0.0

* Perfil congelado para `10A + 3F + 2T + D`, con hashes canónicos.
* Topología declarada verificada por SHA-256 y filtrada a candidatos.
* Onset por señales y direcciones asociadas a entidades elegibles, usando
  `Fraction`, MAD y fallback de efecto 1/5 con dos muestras consecutivas.
* Componentes T de precedencia temporal estricta y D de evidencia en callers.
* Bandas mediante el combinador hermano y adaptación del diagnóstico hermano
  sobre una copia de la predicción; abstención conservada en empates residuales.
* Diagnóstico individual, lote auditable y congelado create/verify create-only.
* JSON determinista con hashes de entradas y desgloses de puntuación.
* 54 pruebas sintéticas ejecutadas correctamente con el comando oficial.
* Documentación de limitaciones y de la discrepancia observada en la proyección
  de señales del diagnóstico hermano.
