"""Lectura explícita del contrato y diagnóstico sin texto libre."""
import hashlib
import json
from pathlib import Path
import pyarrow
import pyarrow.parquet
from b0_diagnose.rules import entities, finding_records, service_name
from . import MmError, __version__
from .profile import MM_PROFILE, profile_sha256
from .topology import load_topology, topology_path
from .traces import analyze_traces, rational
from .components import compute_components
from .onset import service_onset
from .types import classify
from .variant import make_variant
from .tiebreak import resolve_variant_tie


def canonical(doc):
    return (json.dumps(doc, sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def check_output(doc):
    text = canonical(doc).decode("utf-8").casefold()
    if any(word.casefold() in text for word in MM_PROFILE["forbidden_fragments"]):
        raise MmError("INPUT_INCONSISTENT")
    return doc


def numeric(value):
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value
    if isinstance(value, bool) or value is None:
        return value
    try:
        return round(float(rational(value)), MM_PROFILE["decimals"])
    except (ValueError, TypeError, ArithmeticError):
        raise MmError("RATIONAL_INVALID") from None


def service_findings(service, ranking, findings, k8s, traces):
    refs = {}
    for entity in entities(ranking):
        if not entity.get("eligible") or service_name(entity) != service:
            continue
        for obs in entity.get("local_observations", []):
            for ref in obs.get("finding_refs", []):
                refs.setdefault(ref, set()).update(obs.get("signals", []))
    metrics = []
    for f in finding_records(findings):
        if f.get("entity") != service or f.get("status") != MM_PROFILE["triggered_status"] or f.get("finding_id") not in refs:
            continue
        # Solo identificadores estructurados y magnitudes; nunca mensajes ni códigos libres.
        metrics.append({"rule": f["rule_id"], "signals": sorted(refs[f["finding_id"]]),
                        "data": {key: numeric(f.get("derived_values", {}).get(key))
                                 for key in MM_PROFILE["metric_numeric_fields"]}})
    active, inactive = [], []
    rules = k8s.get("services", {}).get(service, {})

    def numbers(value):
        if isinstance(value, list):
            return [numbers(v) for v in value]
        if isinstance(value, dict):
            return {k: numbers(v) for k, v in sorted(value.items())
                    if k in MM_PROFILE["k8s_numeric_fields"] or isinstance(v, (list, dict))
                    and k in ("terminations", "waiting", "events")}
        return numeric(value)

    for rule in MM_PROFILE["k8s_rules"]:
        record = rules.get(rule)
        if record is None:
            continue
        if record.get("status") == MM_PROFILE["triggered_status"]:
            active.append({"rule": rule, "data": numbers(record.get("evidence", {}))})
        else:
            inactive.append({"rule": rule, "status": record.get("status") if record.get("status") in
                             ("not_triggered", "not_assessable", "unavailable", "no_data") else None})
    return {"metrics": sorted(metrics, key=lambda x: canonical(x)), "k8s": active,
            "traces": [f for f in traces["findings"] if f["service"] == service], "k8s_not_triggered": inactive}


def diagnose_case_mm(run_dir, cases_dir, case_id):
    if not isinstance(case_id, str) or Path(case_id).name != case_id or case_id in (".", "..") or "\\" in case_id:
        raise MmError("CASE_ID")
    run, case = Path(run_dir), Path(cases_dir) / case_id
    paths = {"ranking": run / "pilot" / case_id / "ranking_decision_v2.json",
             "findings": run / "pilot" / case_id / "heuristic_findings_v2.json",
             "k8s": run / "k8s" / (case_id + ".json"),
             "prediction": run / "predictions" / (case_id + ".prediction.json"),
             "traces_agg": case / "traces_agg.json", "missing_signals": case / "missing_signals.json"}
    topology = load_topology(case / "manifest.json")
    documents, hashes = {}, {}
    for key, path in paths.items():
        raw = path.read_bytes()
        hashes[key] = hashlib.sha256(raw).hexdigest()
        documents[key] = json.loads(raw)
    hashes["topology"] = sha256(topology_path())
    hashes["manifest"] = sha256(case / "manifest.json")
    ranking, findings, k8s = (documents[k] for k in ("ranking", "findings", "k8s"))
    prediction = documents["prediction"]["variants"]["b0_k8s"]
    services = set(prediction.get("unranked", [])) | {s for b in prediction.get("bands", []) for s in b["services"]}
    if not services.issubset(MM_PROFILE["topology"]["candidate_services"]):
        raise MmError("INPUT_INCONSISTENT")
    traces = analyze_traces(documents["traces_agg"], services)
    inputs = run / "convert" / "inputs" / case_id
    onsets = {}
    try:
        metrics_raw = (inputs / (case_id + "_metrics.parquet")).read_bytes()
        manifest_raw = (inputs / (case_id + "_experiment_manifest.json")).read_bytes()
        table = pyarrow.parquet.read_table(pyarrow.BufferReader(metrics_raw))
        manifest = json.loads(manifest_raw)
        onsets = {s: service_onset(s, table, manifest["temporal_policy"], ranking, findings,
                                   MM_PROFILE["onset"])
                  for s in MM_PROFILE["topology"]["candidate_services"]}
    except (OSError, ValueError, TypeError, KeyError, ArithmeticError, pyarrow.ArrowException):
        # Entradas opcionales ausentes o ilegibles: las trazas siguen siendo utilizables.
        onsets = {}
    else:
        hashes["metrics"] = hashlib.sha256(metrics_raw).hexdigest()
        hashes["experiment_manifest"] = hashlib.sha256(manifest_raw).hexdigest()
    components = compute_components(services, ranking, k8s, traces, topology, onsets=onsets)
    variant, tie = resolve_variant_tie(make_variant(components), components, traces)
    details = {}
    for service in sorted(services):
        details[service] = dict(classify(service, ranking, findings, k8s, components[service]),
                                service=service, score=components[service]["total"],
                                score_breakdown=components[service],
                                findings=service_findings(service, ranking, findings, k8s, traces))
    bands = variant["bands"]
    top = bands[0]["services"] if bands else []
    result = {"case_id": case_id, "diagnosis_variant": "b0_mm", "mm_version": __version__,
              "mm_profile_sha256": profile_sha256(), "inputs_sha256": hashes,
              "caveats": MM_PROFILE["caveats"] + traces["caveats"], "variant": variant,
              "top_band_services": top, "root_cause": None, "candidates": [],
              "alternatives": [dict(service=s, score=b["score"], rank_min=b["rank_min"], rank_max=b["rank_max"])
                               for b in bands[1:] for s in b["services"]],
              "unranked_services": variant["unranked"], "abstention_reason": None,
              "score_breakdown": components, "trace_audit": traces["audit"], "service_details": details,
              "missing_signals": [{k: m.get(k) for k in ("source", "signal", "reason")}
                                  for m in documents["missing_signals"].get("missing", [])]}
    templates = MM_PROFILE["templates"]
    if not top:
        result.update(status="abstained", abstention_reason="NO_ELIGIBLE_CANDIDATE", statement_mm=templates["empty"])
    elif len(top) > 1:
        result.update(status="abstained", abstention_reason="TOP_BAND_TIE", candidates=[details[s] for s in top],
                      statement_mm=templates["tie"].format(services=", ".join(top)))
    else:
        root = details[top[0]]
        root["type_basis"] = root["type_evidence"].get(root["type"], [])
        status = "localized_only" if root["type"] == "unknown" else "diagnosed"
        result.update(status=status, root_cause=root,
                      abstention_reason="NO_TYPE_EVIDENCE" if status == "localized_only" else None,
                      statement_mm=templates[status].format(service=top[0], type=root["type"],
                          reglas=", ".join(root["type_basis"]), **components[top[0]]))
        if tie is not None:
            result["tie_break"] = tie
            result["caveats"] = result["caveats"] + ["TOP_BAND_TIE_BROKEN_BY_SECONDARY_EVIDENCE"]
            result["candidates"] = [details[s] for s in tie["tied_services"] if s != tie["winner"]]
    result["statement"] = result["statement_mm"]
    return check_output(result)
