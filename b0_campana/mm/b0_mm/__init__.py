"""Variante multimodal determinista."""
from pathlib import Path
import sys

__version__ = "1.2.0"


class MmError(ValueError):
    """Error estable de contrato."""


_root = Path(__file__).resolve().parents[2]
for _relative in ("combine", "diagnose", "dtf", ""):
    _path = str(_root / _relative)
    if _path not in sys.path:
        sys.path.append(_path)
