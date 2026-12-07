"""Deterministic B0 and Kubernetes prediction combination."""

import hashlib
import json

__version__ = "1.0.0"

RULES_PROFILE = {
    "weights": {"A": 10, "F": 3, "T": 2, "D": 1},
    "f_cap": 1,
    "tie_margin": 0,
}


class CombineError(ValueError):
    """Invalid input or inconsistent ranking contract."""


def canonical_json(value):
    """Serialize without timestamps, paths, or platform-dependent whitespace."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, allow_nan=False)


def profile_sha256():
    return hashlib.sha256(canonical_json(RULES_PROFILE).encode("utf-8")).hexdigest()
