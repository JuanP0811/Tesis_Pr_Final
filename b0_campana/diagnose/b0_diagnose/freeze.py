"""Manifiestos reproducibles de código y entradas; nunca modifica las entradas."""

import hashlib
import json
import os
from pathlib import Path

from . import DiagnoseError, __version__
from .rules import RULES_PROFILE, profile_sha256


def canonical_json(document):
    text = json.dumps(document, sort_keys=True, indent=2, ensure_ascii=False,
                      allow_nan=False) + "\n"
    if any(fragment.casefold() in text.casefold()
           for fragment in RULES_PROFILE["forbidden_output_fragments"]):
        raise DiagnoseError("INPUT_INCONSISTENT")
    return text


def read_json(path):
    # Rechaza NaN e Infinity, que json.loads admite por defecto.
    def invalid_constant(_):
        raise ValueError("non-finite JSON")
    return json.loads(Path(path).read_bytes().decode("utf-8"), parse_constant=invalid_constant)


def file_sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write_new(path, document):
    path = Path(path)
    if path.exists() or not path.parent.is_dir():
        raise DiagnoseError("OUTPUT_EXISTS_OR_PARENT_MISSING")
    text = canonical_json(document)
    try:
        with path.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
    except FileExistsError:
        raise DiagnoseError("OUTPUT_EXISTS_OR_PARENT_MISSING") from None


def _package_dir():
    return Path(__file__).resolve().parent


def _relative(path, base):
    return Path(os.path.relpath(Path(path).resolve(), base)).as_posix()


def build_freeze(out, localization_freeze, run_dir=None):
    base = Path(out).resolve().parent
    package = _package_dir()
    document = {
        "diagnosis_version": __version__,
        "python_sha256": {p.relative_to(package).as_posix(): file_sha256(p)
                          for p in sorted(package.rglob("*.py"))},
        "profile_sha256": profile_sha256(),
        "localization_freeze": {"path": _relative(localization_freeze, base),
                                "sha256": file_sha256(localization_freeze)},
        "run": None,
    }
    if run_dir is not None:
        run_dir = Path(run_dir)
        document["run"] = {
            "path": _relative(run_dir, base),
            "sha256": {name: file_sha256(run_dir / name)
                       for name in ("summary.json", "predictions_aggregate.json")},
        }
    return document


def create_freeze(out, localization_freeze, run_dir=None):
    out = Path(out)
    if out.exists() or not out.parent.is_dir():
        raise DiagnoseError("OUTPUT_EXISTS_OR_PARENT_MISSING")
    document = build_freeze(out, localization_freeze, run_dir)
    write_new(out, document)
    return document


def verify_freeze(freeze_path, localization_freeze=None, run_dir=None):
    """Compara nombres relativos, fuentes, perfil y bytes de entradas registradas."""
    freeze_path = Path(freeze_path)
    try:
        saved = read_json(freeze_path)
        base = freeze_path.resolve().parent
        localization_freeze = (Path(localization_freeze) if localization_freeze is not None
                               else base / saved["localization_freeze"]["path"])
        if saved["run"] is not None and run_dir is None:
            run_dir = base / saved["run"]["path"]
        # Un manifiesto sin run no fija sus resúmenes: batch puede verificarlo igualmente.
        current = build_freeze(freeze_path, localization_freeze,
                               run_dir if saved["run"] is not None else None)
        differences = _differences(saved, current)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        differences = ["UNREADABLE_OR_INVALID_FREEZE_INPUT"]
    return ({"status": "MISMATCH", "differences": differences} if differences
            else {"status": "OK"})


def _differences(saved, current, prefix=""):
    if isinstance(saved, dict) and isinstance(current, dict):
        differences = []
        for key in sorted(saved.keys() | current.keys()):
            label = prefix + "." + key if prefix else key
            if key not in saved or key not in current:
                differences.append(label)
            else:
                differences.extend(_differences(saved[key], current[key], label))
        return differences
    return [] if saved == current else [prefix]
