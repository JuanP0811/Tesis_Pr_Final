# Combinador B0 + K8s y extractor de predicciones

Versión 1.0.0. Solo biblioteca estándar, sin red ni clúster. Todas las pruebas
construyen datos sintéticos y sus archivos temporales dentro de `combine/`.

## Procedimiento

Desde `combine/`, con la carpeta padre de salida ya existente:

```bash
../.venv/Scripts/python.exe -B -m b0_combine combine --pilot-dir DIR --k8s-json FILE --case-id ID --out ID.prediction.json
../.venv/Scripts/python.exe -B -m b0_combine aggregate --predictions-dir DIR --expected-cases ID1,ID2 --out aggregate.json
../.venv/Scripts/python.exe -B -m unittest discover -s tests -t . -v
```

`combine` solo lee `DIR/ranking_decision_v2.json` y el JSON K8s indicado.
`aggregate` solo lee `DIR/*.prediction.json`, sin recursión. La salida tiene
`predictions` ordenadas por `case_id`, `missing_cases` y `extra_cases` ordenados.
Los faltantes no son error; los identificadores duplicados sí lo son.
Ambos comandos crean la salida exclusivamente (`xb`): una salida existente
produce código 2 antes de leer entradas. No crean directorios padre. Los errores
de entrada/salida o contrato producen código 2; el éxito, código 0.

La API pura `build_prediction(case_id, ranking_decision, k8s_result, inputs_sha256)`
conserva los hashes recibidos. El CLI calcula SHA-256 sobre los bytes de sus dos
entradas, con claves `ranking_decision_v2` y `k8s`. `canonical_json` genera UTF-8
sin salto final, claves ordenadas y separadores compactos. No hay relojes ni rutas
en la predicción. No se incorporan explicaciones, eventos ni contenido de logs.

## Perfil y combinación

`b0_combine.RULES_PROFILE` es el único dict de constantes: pesos A=10, F=3,
T=2, D=1, `f_cap=1`, `tie_margin=0`. `profile_sha256()` usa JSON canónico.

El universo une nombres crudos del ranking y nombres K8s. El núcleo toma el máximo
`heuristic_score` de entidades elegibles por nombre (cero si no hay). K8s suma
`weights.F * min(f_cap, f_flag)`. Solo se aceptan flags enteros 0/1; 2, negativos,
booleanos y otros tipos son entradas corruptas y producen `INVALID_F_FLAG`.
No se interpreta un 2 como un segundo incremento. Para un servicio ausente de K8s,
el documento explicita flag 0 y estado `not_assessable`.

Las bandas ordenan scores positivos de mayor a menor; los servicios dentro de
cada banda y los no ranqueados se ordenan alfabéticamente. Una primera banda
unitaria selecciona; una banda superior empatada produce `TOP_PRIORITY_TIE`;
sin bandas, `NO_ELIGIBLE_CANDIDATE`.

Se acepta el envelope `frozen_contract_view.analytical`, así como `analytical`
y el bloque analítico directo. La comprobación estricta reconstruye las bandas
completas mediante `tie_groups` y sus `candidate_refs`; cuando no hay grupos usa
`ranked_candidates`. Compara bandas, nombres, rangos y puntuaciones exactamente.
Un subconjunto truncado sin grupos completos no permite certificar consistencia
y falla con `CORE_CONSISTENCY`. Si hay nombres con varias entidades elegibles,
se informa `duplicate_eligible_names` y se omite la comprobación estricta.

`combine()` devuelve `b0_core`, `b0_k8s` y ese aviso. El documento de predicción
incluye ambas variantes bajo `variants`, metadatos de versiones/perfiles,
`f_flags`, hashes de entrada y el aviso; la hipótesis de familia permanece
`unknown` y el estado de mecanismo `not_established`.

## Regla de evaluación fijada antes de resultados

Las funciones son puras y reciben el nombre de referencia por argumento; no leen
archivos de etiquetas. Se calculan los siguientes **nueve** valores (el enunciado
los llama ocho, pero enumera nueve):

- `top_band_hit`: el servicio verdadero está en la banda 1 (`rank_min == 1`).
- `top_band_size`: tamaño de la banda 1 (0 si no hay).
- `top1_strict`: acierto solo si la banda 1 tiene exactamente 1 servicio y es el
  verdadero (criterio pesimista).
- `top3_optimistic`: el servicio verdadero tiene `rank_min <= 3`.
- `top3_pessimistic`: tiene `rank_max <= 3`.
- `expected_rank`: `(rank_min + rank_max) / 2` si está en alguna banda; si no está
  ranqueado, `(n_ranked + 1 + n_services) / 2`.
- `mrr_expected`: `1 / expected_rank`.
- `abstained`: `selected_service is None`.

Un servicio fuera de las bandas y de `unranked` produce
`TRUE_SERVICE_NOT_IN_UNIVERSE`. Ejemplos fijados: empate 1–3 → rango esperado 2,
MRR 1/2; empate 2–4 → rango 3, MRR 1/3; no ranqueado con 2 ranqueados y 4 servicios
→ rango 3.5, MRR 2/7. La docstring de `scoring.py` conserva la regla solicitada.
