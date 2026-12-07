# Reglas de evaluación de B0 (fijadas antes de ejecutar los casos)

Fecha de fijación: 2026-11-16, antes de convertir o ejecutar cualquier caso. Si alguna regla cambia después de ver resultados, el cambio debe
declararse como tal y los resultados anteriores se reportan junto a los nuevos.

## Qué es B0 en la campaña
Baseline determinista y descriptivo. Parámetros del detector congelados (`B0-v2-heuristic-freeze-1`): no se calibran con casos ni etiquetas. B0 no desempata:
si varios servicios tienen la misma puntuación forman una banda y B0 se abstiene de elegir uno (`selected_service = null`, `TOP_PRIORITY_TIE`).

## Variantes que se reportan siempre juntas
- **b0_core**: núcleo congelado (métricas `cpu`/`mem` por servicio, logs como contexto; sin trazas, sin Kubernetes).
- **b0_k8s**: b0_core + capa de reglas K8s (K1–K4 dan F=1; peso 3, tope 1; K5 solo corrobora). Esta variante es la que se compara con B1 y P1;
  b0_core queda como ablación.

## Métricas
Nativas de B0 (primarias para B0):
- `top_band_hit`: el servicio inyectado pertenece a la banda 1. `top_band_size`: tamaño de la banda 1.
- Tasa de empate y de abstención (con denominador), y cobertura: casos con al menos un servicio elegible.
Comparables con B1/P1 (con regla de empate fijada):
- `top1_strict`: acierto solo si la banda 1 tiene exactamente 1 servicio y es el inyectado (pesimista).
- `top3_optimistic` (rank_min ≤ 3) y `top3_pessimistic` (rank_max ≤ 3).
- `expected_rank = (rank_min + rank_max)/2`; no ranqueado: `(n_ranked + 1 + n_services)/2`. `mrr_expected = 1/expected_rank`.
Solo servicio: B0 no declara tipo de falla (`fault_family_hypothesis = unknown`), por lo que se compara con la variante "solo servicio" del evaluador, nunca con la estricta.
Incertidumbre: recuento k/n y bootstrap por casos (misma semilla y remuestreos que el evaluador online), sin p-valores.

## Qué se declara en la tesis
- B0 corrió sin trazas (solo agregados exportados), mientras B1/P1 sí las tienen.
- Desviaciones del freeze (no son calibración): ventanas de 300 s (campaña) / 120+240–280 s (dev) en lugar de 720 s; adaptador de datos; colapso de pods por suma por marca de tiempo;
  señales `cpu` y `mem` solamente; descarte de filas de log con patrones privados (conteo en la auditoría); capa K8s.
- Perfil K8s (`K8S-RULES-1.0.0`, sha256 del perfil en cada salida) y perfil del combinador, congelados antes de ejecutar los 29 casos.
- Los casos dev 0001–0003 se usan solo para validar el flujo y la no degeneración; no para ajustar umbrales.
- Contaminación de ventanas: `ventana_limpia=false` en los 29 casos; se reporta el análisis de sensibilidad sin los casos contaminados que marque la verdad, igual que en B1/P1.
