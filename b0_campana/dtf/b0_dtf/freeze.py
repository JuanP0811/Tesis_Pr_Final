"""Canonical create-only outputs and portable freeze snapshots."""

import hashlib
import json
from pathlib import Path

from . import DtfError, __version__
from .profile import profile_sha256
from .topology import topology_path


def canonical_json(value):
    text = json.dumps(value, sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    if any(fragment in text.casefold() for fragment in ("chaos", "ground", "truth")):
        raise DtfError("OUTPUT_CONTENT")
    return text


def file_sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def reject_constant(value):
    raise ValueError("NONFINITE_JSON")


def read_json(path):
    return json.loads(Path(path).read_bytes().decode("utf-8"), parse_constant=reject_constant)


def check_output(path):
    path = Path(path)
    if path.exists() or not path.parent.is_dir():
        raise DtfError("OUTPUT_EXISTS_OR_PARENT_MISSING")


def write_new(path, value):
    check_output(path)
    text = canonical_json(value)
    with Path(path).open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(text)


def snapshot(localization_freeze, diag_freeze, run_dir):
    package = Path(__file__).resolve().parent
    run = Path(run_dir)
    return {
        "dtf_version": __version__, "profile_sha256": profile_sha256(),
        "sources": {path.name: file_sha256(path) for path in sorted(package.glob("*.py"))},
        "topology_sha256": file_sha256(topology_path()),
        "localization_freeze_sha256": file_sha256(localization_freeze),
        "diag_freeze_sha256": file_sha256(diag_freeze),
        "run": {name: file_sha256(run / name)
                for name in ("summary.json", "predictions_aggregate.json")},
    }


def create_freeze(out, localization_freeze, diag_freeze, run_dir):
    check_output(out)
    write_new(out, snapshot(localization_freeze, diag_freeze, run_dir))


def verify_freeze(freeze, localization_freeze, diag_freeze, run_dir):
    try:
        expected = read_json(freeze)
    except (OSError, ValueError):
        return {"status": "MISMATCH", "differences": ["FREEZE_UNREADABLE"]}
    try:
        actual = snapshot(localization_freeze, diag_freeze, run_dir)
    except (OSError, ValueError):
        return {"status": "MISMATCH", "differences": ["SNAPSHOT_UNAVAILABLE"]}
    differences = []

    def compare(left, right, prefix=""):
        if isinstance(left, dict) and isinstance(right, dict):
            for key in sorted(set(left) | set(right)):
                label = prefix + "." + key if prefix else key
                if key not in left or key not in right:
                    differences.append(label)
                else:
                    compare(left[key], right[key], label)
        elif left != right:
            differences.append(prefix or "FREEZE_SCHEMA")

    compare(expected, actual)
    return ({"status": "MISMATCH", "differences": differences} if differences
            else {"status": "OK"})
