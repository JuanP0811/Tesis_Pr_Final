"""Construcción pura de diagnósticos y hallazgos estructurados."""

from copy import deepcopy
from fractions import Fraction
import json

from . import DiagnoseError, __version__
from .rules import (RULES_PROFILE, entities, finding_records, profile_sha256,
                    service_name, type_evidence)


def rational_float(value):
    if value is None:
        return None
    return float(Fraction(value["numerator"]) / Fraction(value["denominator"]))


def service_findings(service, ranking_decision, findings_doc, k8s):
    signals = {}
    for entity in entities(ranking_decision):
        if service_name(entity) != service:
            continue
        for observation in entity.get("local_observations", []):
            for ref in observation.get("finding_refs", []):
                signals.setdefault(ref, set()).update(observation.get("signals", []))
    metrics = []
    for finding in finding_records(findings_doc):
        if finding.get("entity") != service or finding.get("status") != RULES_PROFILE["triggered_status"]:
            continue
        values = finding.get("derived_values", {})
        item = {"finding_id": finding["finding_id"], "rule_id": finding["rule_id"],
                "signals": sorted(signals.get(finding["finding_id"], set())),
                "reason_codes": deepcopy(finding.get("reason_codes", [])),
                "quality_flags": deepcopy(finding.get("quality_flags", []))}
        for key in ("direction", "grade", "effective_grade", "supporting_post_blocks", "zero_mad_fallback"):
            item[key] = values.get(key)
        for key in ("symmetric_effect", "reference", "analysis", "mad_ratio"):
            item[key] = rational_float(values.get(key))
        if item["symmetric_effect"] is not None:
            item["symmetric_effect"] = round(item["symmetric_effect"], RULES_PROFILE["effect_decimal_places"])
        metrics.append(item)
    metrics.sort(key=lambda item: (tuple(item["signals"]), item["finding_id"]))
    active, inactive = [], []
    service_rules = k8s.get("services", {}).get(service, {})
    for rule in RULES_PROFILE["k8s_rules"]:
        record = service_rules.get(rule)
        if record is None:
            continue
        if record.get("status") != RULES_PROFILE["triggered_status"]:
            inactive.append({"rule": rule, "status": record.get("status")})
            continue
        # Proyección del esquema de evidencia: excluye mensajes y otros textos libres.
        evidence = {}
        for key in RULES_PROFILE["evidence_fields"][rule]:
            if key not in record.get("evidence", {}):
                continue
            value = record["evidence"][key]
            if key in RULES_PROFILE["evidence_item_fields"]:
                fields = RULES_PROFILE["evidence_item_fields"][key]
                value = [{k: deepcopy(v) for k, v in row.items() if k in fields} for row in value]
            evidence[key] = deepcopy(value)
        active.append({"rule": rule, "reason_codes": deepcopy(record.get("reason_codes", [])),
                       "evidence": evidence})
    return {"metrics": metrics, "k8s": active, "k8s_not_triggered": inactive}


def diagnose_case(case_id, ranking_decision, findings_doc, k8s, prediction, inputs_sha256):
    variant = prediction["variants"]["b0_k8s"]
    bands = variant.get("bands", [])
    top = list(bands[0]["services"]) if bands else []
    known = set(k8s.get("services", {})) | {service_name(e) for e in entities(ranking_decision)}
    if any(service not in known for service in top):
        raise DiagnoseError("INPUT_INCONSISTENT")
    result = {
        "diagnosis_version": __version__, "case_id": case_id,
        "profile_sha256": profile_sha256(),
        "k8s_rules_version": k8s.get("rules_version"),
        "k8s_profile_sha256": k8s.get("profile_sha256"),
        "prediction_profile_sha256": prediction.get("profile_sha256"),
        "inputs_sha256": deepcopy(inputs_sha256),
        "caveats": list(RULES_PROFILE["caveats"]),
        "top_band_services": top,
        "alternatives": [{"service": service, "score": band["score"],
                          "rank_min": band["rank_min"], "rank_max": band["rank_max"]}
                         for band in bands[1:] for service in band["services"]],
        "unranked_services": deepcopy(variant.get("unranked", [])),
        "root_cause": None, "candidates": [], "abstention_reason": None,
    }
    templates = RULES_PROFILE["templates"]

    def details(service):
        evidence = type_evidence(service, ranking_decision, findings_doc, k8s)
        return evidence, {"service": service, "type": evidence["type"],
                          "secondary_types": evidence["secondary_types"],
                          "findings": service_findings(service, ranking_decision, findings_doc, k8s)}

    if not top:
        result.update(status="abstained", abstention_reason="NO_ELIGIBLE_CANDIDATE",
                      statement=templates["empty"])
    elif len(top) > 1:
        result.update(status="abstained", abstention_reason="TOP_BAND_TIE",
                      statement=templates["tie"].format(n=len(top), services=", ".join(top)))
        for service in top:
            _, candidate = details(service)
            candidate["score"] = bands[0]["score"]
            result["candidates"].append(candidate)
    else:
        evidence, root = details(top[0])
        root["type_basis"] = evidence["type_evidence"].get(root["type"], [])
        result["root_cause"] = root
        if root["type"] is None:
            result.update(status="localized_only", abstention_reason="NO_TYPE_EVIDENCE",
                          statement=templates["localized_only"].format(service=top[0]))
        else:
            result.update(status="diagnosed", statement=templates["diagnosed"].format(
                service=top[0], type=root["type"], rules=", ".join(root["type_basis"])))
    # También garantiza que valores no finitos nunca alcancen un archivo de salida.
    encoded = json.dumps(result, ensure_ascii=False, allow_nan=False).casefold()
    if any(word.casefold() in encoded for word in RULES_PROFILE["forbidden_output_fragments"]):
        raise DiagnoseError("INPUT_INCONSISTENT")
    return result
