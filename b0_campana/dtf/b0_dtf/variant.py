"""Use the sibling band builder without modifying its rules."""

from pathlib import Path
import sys


def setup_siblings():
    root = Path(__file__).resolve().parents[2]
    for path in (root / "combine", root / "diagnose", root):
        text = str(path)
        if text not in sys.path:
            sys.path.insert(0, text)


setup_siblings()
from b0_combine.bands import make_bands  # noqa: E402


def service_universe(prediction):
    variant = prediction["variants"]["b0_k8s"]
    return sorted(set(variant.get("unranked", [])) |
                  {s for band in variant.get("bands", []) for s in band["services"]})


def make_variant(breakdown, services):
    scores = {service: breakdown[service]["total"] for service in services}
    bands = make_bands(scores)
    top = bands[0]["services"] if bands else []
    return {
        "bands": bands, "unranked": sorted(s for s, score in scores.items() if score == 0),
        "n_services": len(scores), "n_ranked": sum(len(b["services"]) for b in bands),
        "selected_service": top[0] if len(top) == 1 else None,
        "abstention_reason": ("NO_ELIGIBLE_CANDIDATE" if not top else
                              "TOP_PRIORITY_TIE" if len(top) > 1 else None),
    }
