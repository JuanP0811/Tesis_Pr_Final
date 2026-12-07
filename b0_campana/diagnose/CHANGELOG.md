# Changelog

## 1.0.0

- Capa independiente de diagnóstico de servicio y tipo sobre la variante
  `b0_k8s`, con abstención explícita ante empate o ausencia de candidatos.
- Perfil único congelable, con precedencia OOM, crash loop, memoria y CPU;
  hallazgos estructurados y tipos secundarios sin explicaciones libres.
- Unión por `finding_id` de observaciones elegibles, soporte para entidades
  duplicadas y racionales convertidos con biblioteca estándar.
- CLI create-only, batch que registra fallos por caso y congelado de fuentes,
  perfil, localización y resúmenes opcionales del run.
- Scoring puro predefinido, independiente de la lectura de datos.
- 49 pruebas sintéticas verificadas con el comando oficial, incluyendo
  determinismo, contratos, congelado sobre copias e inspección de E/S.
