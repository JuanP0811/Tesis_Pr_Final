"""Standalone, deterministic Kubernetes evidence rules."""

__version__ = "1.0.0"

from .rules import RULES_VERSION, evaluate_case, f_flags, profile_sha256

__all__ = ["RULES_VERSION", "evaluate_case", "f_flags", "profile_sha256"]
