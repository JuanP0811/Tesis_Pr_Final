"""Proyección conservadora al contrato mínimo del evaluador."""
import hashlib
import json
from . import MmError, __version__
from .profile import MM_PROFILE
from .diagnose_mm import canonical, check_output


def agent_output(diagnosis):
    p = MM_PROFILE["agent_output"]
    ranking, records = [], {}
    for group, band in enumerate(diagnosis["variant"]["bands"], 1):
        for service in sorted(band["services"]):
            if len(ranking) >= p["max_ranking"]:
                break
            detail = diagnosis["service_details"][service]
            ids, roles = [], []
            for modality, items in detail["findings"].items():
                for item in items:
                    source = "metrics" if modality == "metrics" else "traces" if modality == "traces" else "kubernetes"
                    data = item.get("data", {k: item[k] for k in ("pre", "post", "effect", "grade") if k in item})
                    rule = item["rule"]
                    role = "context" if modality == "k8s_not_triggered" or rule in ("K4", "K5") else "support"
                    record = {"kind": None, "service": service,
                              "signal": item.get("signals") if source == "metrics" else None,
                              "source": source, "phase": "PRE→POST", "window": None,
                              "observation": MM_PROFILE["templates"]["evidence"].format(rule=rule, service=service,
                                  numbers=json.dumps(data, sort_keys=True, ensure_ascii=False, allow_nan=False)),
                              "comparisons": None, "relation": None, "data": data,
                              "caveats": diagnosis["caveats"],
                              "provenance": {"rule": rule, "mm_version": __version__,
                                             "mm_profile_sha256": diagnosis["mm_profile_sha256"]},
                              "entity": None, "truncated": None}
                    if source == "traces":
                        record["provenance"].update(source_service=item["source"], operation=item["operation"])
                    eid = "ev-" + hashlib.sha256(canonical(record)).hexdigest()[:p["evidence_hex_length"]]
                    record["evidence_id"] = eid
                    records[eid] = record
                    if eid not in ids:
                        ids.append(eid)
                        roles.append(role)
            ranking.append({"service": service, "failure_type": detail["type"],
                            "confidence": round(band["score"] / p["max_priority_score"], MM_PROFILE["decimals"]),
                            "evidence_ids": ids, "evidence_roles": roles,
                            "rank_min": band["rank_min"], "rank_max": band["rank_max"],
                            "tie_group": group if len(band["services"]) > 1 else None})
    result = {"method": p["method"], "case_id": diagnosis["case_id"], "repetition": p["repetition"],
              "config_hash": diagnosis["mm_profile_sha256"], "inference_level": p["inference_level"],
              "diagnosis": {"ranking": ranking, "confidence": ranking[0]["confidence"] if ranking and
                            diagnosis["variant"]["selected_service"] is not None else None,
                            "missing_signals": diagnosis["missing_signals"]},
              "evidence_records": [records[k] for k in sorted(records)], "agent_runs": {},
              "abstained": diagnosis["status"] == "abstained", "abstention_reason": diagnosis["abstention_reason"],
              "statement": diagnosis["statement_mm"], "b0_variant": "b0_mm", "tie_note": p["tie_note"]}
    validate_agent_shape(result)
    return check_output(result)


def validate_agent_shape(doc):
    def require(condition):
        if not condition:
            raise MmError("AGENT_SHAPE")
    require(isinstance(doc, dict))
    require(set(("method", "case_id", "repetition", "config_hash", "inference_level", "diagnosis", "evidence_records",
                 "abstained", "abstention_reason", "statement", "b0_variant", "tie_note", "agent_runs")).issubset(doc))
    require(isinstance(doc["agent_runs"], (dict, list)))
    require(isinstance(doc["diagnosis"], dict))
    require(set(("ranking", "confidence", "missing_signals")).issubset(doc["diagnosis"]))
    ranking = doc["diagnosis"]["ranking"]
    require(isinstance(ranking, list) and len(ranking) <= MM_PROFILE["agent_output"]["max_ranking"])
    records = doc["evidence_records"]
    require(isinstance(records, list))
    keys = {"evidence_id", "kind", "service", "signal", "source", "phase", "window", "observation", "comparisons",
            "relation", "data", "caveats", "provenance", "entity", "truncated"}
    for record in records:
        require(isinstance(record, dict) and keys.issubset(record))
        require(record["source"] in ("metrics", "kubernetes", "traces"))
    ids = {r["evidence_id"] for r in records}
    for c in ranking:
        require(isinstance(c, dict) and set(("service", "failure_type", "confidence", "evidence_ids", "evidence_roles",
                                           "rank_min", "rank_max", "tie_group")).issubset(c))
        require(isinstance(c["service"], str) and c["failure_type"] in MM_PROFILE["types"]["precedence"] + ["unknown"])
        require(isinstance(c["confidence"], (int, float)) and 0 <= c["confidence"] <= 1)
        require(len(c["evidence_ids"]) == len(c["evidence_roles"]) and set(c["evidence_ids"]).issubset(ids))
        require(all(role in ("support", "context") for role in c["evidence_roles"]))
    return True
