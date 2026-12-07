"""Perfil único y reglas de evidencia; no realiza E/S."""

import hashlib
import json


RULES_PROFILE = {
    "type_names": {"oom": "oom_killed", "crashloop": "crash_loop",
                   "memory": "memory", "cpu": "cpu"},
    "precedence": ["oom", "crashloop", "memory", "cpu"],
    "oom_reasons": ["OOMKilled"],
    "crashloop_waiting_reasons": ["CrashLoopBackOff"],
    "metric_signal_to_type": {"mem": "memory", "cpu": "cpu"},
    "metric_rules": {"mem": "V2.LA.NATIVE_SHIFT[mem]",
                     "cpu": "V2.LA.NATIVE_SHIFT[cpu]"},
    "k8s_rules": ["K1", "K2", "K3", "K4", "K5"],
    "triggered_status": "triggered",
    "effect_decimal_places": 6,
    "evidence_fields": {
        "K1": ["restarts_pre", "restarts_post", "pods"],
        "K2": ["terminations"], "K3": ["waiting"],
        "K4": ["unready_pre", "unready_post", "samples_pre", "samples_post"],
        "K5": ["events"],
    },
    "evidence_item_fields": {
        "terminations": ["pod", "container", "reason", "exit_code"],
        "waiting": ["pod", "container", "reason"],
        "events": ["reason", "count"],
    },
    "templates": {
        "diagnosed": "Causa raíz: {service} — {type}. Evidencia: {rules}.",
        "localized_only": "Servicio localizado: {service}; tipo no determinable con la evidencia disponible.",
        "tie": "Sin causa raíz única: {n} servicios empatados en la banda superior ({services}).",
        "empty": "Sin candidatos: ninguna regla se activó.",
    },
    "caveats": [
        "La localización no es prueba de causa.",
        "Un servicio con anomalía puede ser síntoma.",
        "Sin trazas ni red.",
        "La ausencia de evidencia no es salud.",
    ],
    "forbidden_output_fragments": ["Chaos", "ground", "truth"],
}


def profile_sha256():
    encoded = json.dumps(RULES_PROFILE, sort_keys=True, separators=(",", ":"),
                         ensure_ascii=False, allow_nan=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def service_name(entity):
    return entity["candidate_service"]["raw_names"][0]


def entities(ranking_decision):
    return ranking_decision["frozen_contract_view"]["analytical"]["complete_observed_entities"]


def finding_records(findings_doc):
    return findings_doc["frozen_contract_view"]["findings"]


def type_evidence(service, ranking_decision, findings_doc, k8s):
    """Evalúa todas las entidades elegibles y aplica precedencia, sin desempatar servicios."""
    profile = RULES_PROFILE
    evidence = {key: [] for key in profile["precedence"]}
    rules = k8s.get("services", {}).get(service, {})

    def triggered(rule):
        return rules.get(rule, {}).get("status") == profile["triggered_status"]

    terminations = rules.get("K2", {}).get("evidence", {}).get("terminations", [])
    if triggered("K2"):
        if any(t.get("reason") in profile["oom_reasons"] for t in terminations):
            evidence["oom"].append("K2")
        if any(t.get("reason") not in profile["oom_reasons"] for t in terminations):
            evidence["crashloop"].append("K2")
    for rule in ("K1", "K3"):
        if triggered(rule):
            evidence["crashloop"].append(rule)
    evidence["crashloop"].sort()

    active = {f["finding_id"] for f in finding_records(findings_doc)
              if f.get("entity") == service and f.get("status") == profile["triggered_status"]}
    for entity in entities(ranking_decision):
        if service_name(entity) != service or not entity.get("eligible", False):
            continue
        for observation in entity.get("local_observations", []):
            if not active.intersection(observation.get("finding_refs", [])):
                continue
            for signal in observation.get("signals", []):
                if signal in profile["metric_signal_to_type"]:
                    kind = profile["metric_signal_to_type"][signal]
                    citation = profile["metric_rules"][signal]
                    if citation not in evidence[kind]:
                        evidence[kind].append(citation)
    kinds = [key for key in profile["precedence"] if evidence[key]]
    return {
        "type_evidence": {profile["type_names"][key]: evidence[key] for key in kinds},
        "type": profile["type_names"][kinds[0]] if kinds else None,
        "secondary_types": [profile["type_names"][key] for key in kinds[1:]],
    }
