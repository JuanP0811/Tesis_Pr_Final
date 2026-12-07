"""Deterministic source and environment fingerprint, with explicit allowlists."""

import hashlib
import importlib.metadata
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]


def canonical(value):
    return (json.dumps(value, sort_keys=True, indent=2, ensure_ascii=False,
                       allow_nan=False) + "\n").encode("utf-8")


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def snapshot(root=None):
    root = ROOT if root is None else Path(root)
    files = []
    for folder, suffixes in (
        ("core/src/rca_b0", {".py", ".json"}),
        ("rca_k8s", {".py"}), ("convert/case_to_b0", {".py"}),
        ("combine/b0_combine", {".py"}), ("drive/b0_drive", {".py"}),
    ):
        directory = root / folder
        if not directory.is_dir():
            raise ValueError("FREEZE_SOURCE_MISSING")
        files.extend(p for p in directory.rglob("*") if p.is_file() and p.suffix in suffixes)
    files.extend(p for p in (root / "core/frozen_inputs").glob("*") if p.is_file())
    files.extend(root / p for p in ("core/requirements-lock.txt", "REGLAS_EVALUACION_B0.md"))
    for path in files:
        if path.is_symlink() or not path.resolve().is_relative_to(root.resolve()):
            raise ValueError("FREEZE_UNSAFE_SOURCE")
    # Imported unchanged; no duplicate implementation of either profile.
    for location in (ROOT, ROOT / "combine"):
        if str(location) not in sys.path:
            sys.path.insert(0, str(location))
    import rca_k8s
    import b0_combine
    versions = {}
    for name in ("numpy", "pandas", "pyarrow", "jsonschema", "pytest"):
        try:
            versions[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            versions[name] = None
    return {
        "files": {p.relative_to(root).as_posix(): sha256(p) for p in sorted(files)},
        "profiles": {"rca_k8s": rca_k8s.profile_sha256(),
                     "b0_combine": b0_combine.profile_sha256()},
        "rules_version": rca_k8s.RULES_VERSION,
        "python": sys.version, "packages": versions,
    }


def create(out, *, root=None):
    payload = canonical(snapshot(root))
    with Path(out).open("xb") as stream:
        stream.write(payload)


def differences(expected, actual, prefix=""):
    if isinstance(expected, dict) and isinstance(actual, dict):
        result = []
        for key in sorted(expected.keys() | actual.keys()):
            label = prefix + key
            if key not in expected or key not in actual:
                result.append(label)
            else:
                result.extend(differences(expected[key], actual[key], label + "."))
        return result
    return [] if expected == actual else [prefix.rstrip(".")]


def verify(path, *, root=None):
    expected = json.loads(Path(path).read_bytes())
    changed = differences(expected, snapshot(root))
    return {"status": "MISMATCH", "differences": changed} if changed else {"status": "OK"}
