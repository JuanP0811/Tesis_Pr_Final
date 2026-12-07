"""Frozen rules: all scoring and onset parameters live here."""

import hashlib
import json


DTF_PROFILE = {
    "weights": {"A": 10, "F": 3, "T": 2, "D": 1},
    "caps": {"F": 1, "T": 1, "D": 1},
    "onset": {
        "signals": ["cpu", "mem"], "mad_multiplier": 3,
        "consecutive_samples": 2, "min_pre_samples": 3,
        "zero_mad_min_effect": {"numerator": 1, "denominator": 5},
    },
    "topology": {
        "file": "topology/topologia.txt",
        "sha256": "ad7b8bb492cdfb04e74491586c3d50da7a309fd017b7054b04819ef466c09f8f",
        "candidate_services": [
            "adservice", "cartservice", "checkoutservice", "currencyservice",
            "emailservice", "frontend", "paymentservice", "productcatalogservice",
            "recommendationservice", "shippingservice",
        ],
    },
    "templates": {
        "diagnosed": "Puntuación B0-DTF de {service}: 10×A({A}) + 3×F({F}) + 2×T({T}) + 1×D({D}) = {total}.",
        "tie": "Empate residual en la banda superior tras T y D: {services} (puntuación {total}).",
        "empty": "Sin candidatos: ninguna regla se activó.",
    },
}


def profile_sha256():
    raw = json.dumps(DTF_PROFILE, sort_keys=True, separators=(",", ":"),
                     ensure_ascii=False, allow_nan=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()
