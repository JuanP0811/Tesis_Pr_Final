"""Local A/F evidence and deterministic T/D propagation."""

from .profile import DTF_PROFILE


def local_components(services, ranking_decision, k8s):
    entities = ranking_decision["frozen_contract_view"]["analytical"]["complete_observed_entities"]
    result = {}
    for service in sorted(services):
        grades = [entity.get("components", {}).get("A", {}).get("value") or 0
                  for entity in entities if entity.get("eligible")
                  and entity["candidate_service"]["raw_names"][0] == service]
        a = max(grades, default=0)
        f = min(DTF_PROFILE["caps"]["F"], k8s.get("services", {}).get(service, {}).get("f_flag", 0))
        result[service] = {"A": a, "F": f, "local_evidence": a > 0 or f == 1}
    return result


def compute_components(local, onsets, topology):
    result = {}
    for service in sorted(local):
        item = dict(local[service])
        onset = onsets.get(service)
        callers = [c for c in topology.callers(service)
                   if local.get(c, {}).get("local_evidence", False)]
        comparable = [c for c in callers if onsets.get(c) is not None]
        evidence = item["local_evidence"]
        item.update(onset=onset, callers_with_evidence=callers,
                    T=int(bool(evidence and onset is not None and comparable
                               and all(onset < onsets[c] for c in comparable))),
                    D=int(bool(evidence and callers)))
        for key in ("T", "D"):
            item[key] = min(DTF_PROFILE["caps"][key], item[key])
        item["total"] = sum(DTF_PROFILE["weights"][key] * item[key]
                            for key in DTF_PROFILE["weights"])
        result[service] = item
    return result
