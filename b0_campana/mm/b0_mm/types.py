"""Tipos de recurso/contenedor y explicaciones de red residuales."""
from b0_diagnose.rules import entities, finding_records, service_name
from .profile import MM_PROFILE


def classify(service, ranking, findings, k8s, components):
    p = MM_PROFILE["types"]
    evidence = {kind: [] for kind in p["precedence"]}
    rules = k8s.get("services", {}).get(service, {})

    def active(rule):
        return rules.get(rule, {}).get("status") == MM_PROFILE["triggered_status"]

    if active("K2"):
        reasons = [t.get("reason") for t in rules["K2"].get("evidence", {}).get("terminations", [])]
        if any(r in p["oom_reasons"] for r in reasons):
            evidence["oom_killed"].append("K2")
        if any(r not in p["oom_reasons"] for r in reasons):
            evidence["crash_loop"].append("K2")
    for rule in ("K1", "K3"):
        if active(rule):
            evidence["crash_loop"].append(rule)
    evidence["crash_loop"].sort()
    refs = {f["finding_id"] for f in finding_records(findings)
            if f.get("entity") == service and f.get("status") == MM_PROFILE["triggered_status"]}
    for entity in entities(ranking):
        if not entity.get("eligible") or service_name(entity) != service:
            continue
        for obs in entity.get("local_observations", []):
            if not refs.intersection(obs.get("finding_refs", [])):
                continue
            for signal, kind in p["metric_signals"].items():
                if signal in obs.get("signals", []) and p["metric_rules"][signal] not in evidence[kind]:
                    evidence[kind].append(p["metric_rules"][signal])
    if not any(evidence[k] for k in p["precedence"][:4]):
        if components["F_trace"]:
            evidence["network_loss"].append("TR-ERR")
        elif components["T"]:
            evidence["network_delay"].append("TR-LAT")
    kinds = [kind for kind in p["precedence"] if evidence[kind]]
    return {"type_evidence": {k: evidence[k] for k in kinds},
            "type": kinds[0] if kinds else "unknown", "secondary_types": kinds[1:]}
