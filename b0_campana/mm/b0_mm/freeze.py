"""Snapshot de código, perfil y entradas de procedencia explícitas."""
from pathlib import Path
from .diagnose_mm import sha256, canonical
from .profile import profile_sha256
from .topology import topology_path


def snapshot(run_dir, localization_freeze, diag_freeze, dtf_freeze, package_dir=None, topology_file=None):
    package = Path(package_dir) if package_dir else Path(__file__).resolve().parent
    run = Path(run_dir)
    return {"code_sha256": {p.name: sha256(p) for p in sorted(package.glob("*.py"))},
            "profile_sha256": profile_sha256(), "topology_sha256": sha256(topology_file or topology_path()),
            "localization_freeze_sha256": sha256(localization_freeze), "diag_freeze_sha256": sha256(diag_freeze),
            "dtf_freeze_sha256": sha256(dtf_freeze), "summary_sha256": sha256(run / "summary.json"),
            "predictions_aggregate_sha256": sha256(run / "predictions_aggregate.json")}


def verify(expected, actual):
    differences = [key for key in sorted(set(expected) | set(actual)) if expected.get(key) != actual.get(key)]
    return {"status": "MISMATCH", "differences": differences} if differences else {"status": "OK"}


def write_new(path, doc):
    with Path(path).open("xb") as stream:
        stream.write(canonical(doc))
