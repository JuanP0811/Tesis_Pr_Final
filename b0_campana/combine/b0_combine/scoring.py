"""`top_band_hit`: el servicio verdadero está en la banda 1 (rank_min == 1). `top_band_size`: tamaño de la banda 1 (0 si no hay). `top1_strict`: acierto solo si la banda 1 tiene exactamente 1 servicio y es el verdadero (criterio pesimista).
`top3_optimistic`: el servicio verdadero tiene `rank_min <= 3`. `top3_pessimistic`: tiene `rank_max <= 3`. `expected_rank`: `(rank_min + rank_max) / 2` si está en alguna banda; si no está ranqueado
`(n_ranked + 1 + n_services) / 2`. `mrr_expected` = 1 / expected_rank. `abstained` = (selected_service is None)."""

from . import CombineError


def score_variant(variant: dict, true_service: str) -> dict:
    bands = variant["bands"]
    band = next((b for b in bands if true_service in b["services"]), None)
    if band is None and true_service not in variant["unranked"]:
        raise CombineError("TRUE_SERVICE_NOT_IN_UNIVERSE")
    top = next((b for b in bands if b["rank_min"] == 1), None)
    size = len(top["services"]) if top else 0
    hit = band is not None and band["rank_min"] == 1
    rank = ((band["rank_min"] + band["rank_max"]) / 2 if band else
            (variant["n_ranked"] + 1 + variant["n_services"]) / 2)
    return {"top_band_hit": hit, "top_band_size": size,
            "top1_strict": hit and size == 1,
            "top3_optimistic": band is not None and band["rank_min"] <= 3,
            "top3_pessimistic": band is not None and band["rank_max"] <= 3,
            "expected_rank": rank, "mrr_expected": 1 / rank,
            "abstained": variant["selected_service"] is None}
