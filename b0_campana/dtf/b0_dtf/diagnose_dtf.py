"""Read only the declared per-case inputs and adapt the sibling diagnosis."""

from copy import deepcopy
import hashlib
import json
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from . import DtfError, __version__
from .components import compute_components, local_components
from .freeze import canonical_json, reject_constant
from .onset import service_onset
from .profile import DTF_PROFILE, profile_sha256
from .topology import load_topology
from .variant import make_variant, service_universe, setup_siblings

setup_siblings()
from b0_diagnose import diagnose as sibling_diagnose  # noqa: E402


def validate_case_id(case_id):
    if (not case_id or case_id in (".", "..")
            or any(c in case_id for c in ("/", "\\", ":", "\x00"))):
        raise DtfError("CASE_ID_INVALID")
    canonical_json({"case_id": case_id})


def _diagnose_with_components(run_dir, case_id):
    validate_case_id(case_id)
    run = Path(run_dir)
    case = run / "convert" / "inputs" / case_id
    paths = {
        "ranking_decision_v2": run / "pilot" / case_id / "ranking_decision_v2.json",
        "heuristic_findings_v2": run / "pilot" / case_id / "heuristic_findings_v2.json",
        "k8s": run / "k8s" / (case_id + ".json"),
        "prediction": run / "predictions" / (case_id + ".prediction.json"),
        "metrics": case / (case_id + "_metrics.parquet"),
        "experiment_manifest": case / (case_id + "_experiment_manifest.json"),
    }
    raw = {name: path.read_bytes() for name, path in paths.items()}
    hashes = {name: hashlib.sha256(value).hexdigest() for name, value in raw.items()}
    docs = {name: json.loads(value.decode("utf-8"), parse_constant=reject_constant)
            for name, value in raw.items() if name != "metrics"}
    topology = load_topology()
    # Hash the same immutable topology bytes checked by load_topology.
    hashes["topology"] = DTF_PROFILE["topology"]["sha256"]
    table = pq.read_table(pa.BufferReader(raw["metrics"]))
    prediction = docs["prediction"]
    services = service_universe(prediction)
    # Callers outside the prediction universe still supply evidence and onset.
    evidence_services = set(services) | set(DTF_PROFILE["topology"]["candidate_services"])
    local = local_components(evidence_services, docs["ranking_decision_v2"], docs["k8s"])
    onsets = {s: service_onset(s, table, docs["experiment_manifest"]["temporal_policy"],
                               docs["ranking_decision_v2"], docs["heuristic_findings_v2"])
              for s in sorted(evidence_services)}
    all_components = compute_components(local, onsets, topology)
    breakdown = {s: all_components[s] for s in services}
    variant = make_variant(breakdown, services)
    prediction_dtf = deepcopy(prediction)
    prediction_dtf["variants"]["b0_k8s"] = variant
    original_hashes = {k: hashes[k] for k in
                       ("ranking_decision_v2", "heuristic_findings_v2", "k8s", "prediction")}
    diagnosis = sibling_diagnose.diagnose_case(
        case_id, docs["ranking_decision_v2"], docs["heuristic_findings_v2"],
        docs["k8s"], prediction_dtf, original_hashes)
    included = [c["service"] for c in diagnosis["candidates"]]
    if diagnosis["root_cause"]:
        included.append(diagnosis["root_cause"]["service"])
    diagnosis.update(
        diagnosis_variant="b0_dtf", dtf_version=__version__, dtf_profile_sha256=profile_sha256(),
        dtf_inputs_sha256=hashes,
        score_breakdown={s: dict(breakdown[s], weights=deepcopy(DTF_PROFILE["weights"]))
                         for s in sorted(included)},
    )
    templates = DTF_PROFILE["templates"]
    top = variant["bands"][0] if variant["bands"] else None
    if top is None:
        statement = templates["empty"]
    elif len(top["services"]) > 1:
        statement = templates["tie"].format(services=", ".join(top["services"]), total=top["score"])
    else:
        service = top["services"][0]
        statement = templates["diagnosed"].format(service=service, **breakdown[service])
    diagnosis["statement_dtf"] = statement
    canonical_json(diagnosis)
    return diagnosis, all_components


def diagnose_case_dtf(run_dir, case_id):
    return _diagnose_with_components(run_dir, case_id)[0]
