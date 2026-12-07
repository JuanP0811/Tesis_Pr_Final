"""Constructores de envelopes sintéticos, sin dependencias de otros módulos."""

from copy import deepcopy
from pathlib import Path

from b0_diagnose.freeze import write_new


def entity(service, observations=(), eligible=True):
    return {"candidate_service": {"raw_names": [service]}, "eligible": eligible,
            "finding_refs": [ref for o in observations for ref in o["finding_refs"]],
            "local_observations": list(observations)}


def observation(signal, fid="finding-v2-1"):
    return {"finding_refs": [fid], "grade": 2, "signals": [signal],
            "series_key": "synthetic-series", "derived_refs": ["different-derived-id"]}


def ratio(n, d=1):
    return {"numerator": str(n), "denominator": str(d)}


def finding(service, fid="finding-v2-1", status="triggered"):
    return {"finding_id": fid, "entity": service, "status": status,
            "rule_id": "V2.LA.NATIVE_SHIFT", "reason_codes": ["SHIFT"], "quality_flags": [],
            "derived_values": {"direction": "increase", "grade": 2, "effective_grade": 2,
                               "symmetric_effect": ratio(2, 3), "reference": ratio(3, 2),
                               "analysis": ratio(9, 2), "delta": ratio(3),
                               "mad_ratio": ratio(7, 3), "supporting_post_blocks": 4,
                               "zero_mad_fallback": False}}


def case(services=("svc-z",), signals=(), active=None):
    ranking = {"frozen_contract_view": {"analytical": {"complete_observed_entities": []}}}
    findings = {"frozen_contract_view": {"findings": []}}
    k8s = {"rules_version": "synthetic-1", "profile_sha256": "c" * 64, "services": {}}
    for service in services:
        observations = []
        for i, signal in enumerate(signals):
            fid = "finding-v2-" + service + "-" + str(i)
            observations.append(observation(signal, fid))
            findings["frozen_contract_view"]["findings"].append(finding(service, fid))
        ranking["frozen_contract_view"]["analytical"]["complete_observed_entities"].append(
            entity(service, observations))
        rules = {"K" + str(i): {"status": "not_triggered", "reason_codes": [], "evidence": {}}
                 for i in range(1, 6)}
        rules.update(f_flag=0, f_status="not_triggered", corroborated_by_events=False)
        for rule, evidence in (active or {}).items():
            rules[rule] = {"status": "triggered", "reason_codes": ["SYNTHETIC"],
                           "evidence": deepcopy(evidence)}
            rules["f_flag"] = 1
        k8s["services"][service] = rules
    prediction = {"profile_sha256": "d" * 64, "variants": {
        "b0_core": {"bands": [{"services": ["wrong-core-only"]}]},
        "b0_k8s": {"bands": [{"rank_min": 1, "rank_max": len(services), "score": 3,
                                 "services": list(services)}] if services else [],
                    "unranked": [], "selected_service": None, "abstention_reason": None}}}
    return ranking, findings, k8s, prediction


def save_case(run, case_id, documents):
    run = Path(run)
    (run / "pilot" / case_id).mkdir(parents=True)
    (run / "k8s").mkdir(exist_ok=True)
    (run / "predictions").mkdir(exist_ok=True)
    ranking, findings, k8s, prediction = documents
    write_new(run / "pilot" / case_id / "ranking_decision_v2.json", ranking)
    write_new(run / "pilot" / case_id / "heuristic_findings_v2.json", findings)
    write_new(run / "k8s" / (case_id + ".json"), k8s)
    write_new(run / "predictions" / (case_id + ".prediction.json"), prediction)
