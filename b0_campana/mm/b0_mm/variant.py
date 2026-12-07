"""Bandas sin desempate."""
from b0_combine.bands import make_bands


def make_variant(components):
    scores = {s: c["total"] for s, c in components.items() if c["A"] > 0 or c["F"] > 0}
    bands = make_bands(scores)
    selected = bands[0]["services"][0] if bands and len(bands[0]["services"]) == 1 else None
    return {"bands": bands, "unranked": sorted(set(components) - set(scores)),
            "n_services": len(components), "n_ranked": len(scores), "selected_service": selected,
            "abstention_reason": "NO_ELIGIBLE_CANDIDATE" if not bands else "TOP_PRIORITY_TIE" if selected is None else None}
