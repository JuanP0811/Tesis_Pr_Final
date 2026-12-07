"""Inicio de desviaciones métricas enlazadas a hallazgos locales elegibles."""
from fractions import Fraction
import math


def median(values):
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2


def signal_onset(times, values, temporal_policy, direction, rules):
    if direction not in ("increase", "decrease"):
        return None
    reference, analysis = temporal_policy["reference"], temporal_policy["analysis"]
    samples = sorted((int(t), Fraction(x)) for t, x in zip(times, values)
                     if x is not None and math.isfinite(x))
    pre = [x for t, x in samples if reference["start"] <= t < reference["end"]]
    if len(pre) < rules["min_pre_samples"]:
        return None
    m0 = median(pre)
    mad0 = median([abs(x - m0) for x in pre])
    effect = rules["zero_mad_min_effect"]
    threshold = Fraction(effect["numerator"], effect["denominator"])
    streak = []
    for t, x in samples:
        if not analysis["start"] <= t < analysis["end"]:
            continue
        diff = x - m0 if direction == "increase" else m0 - x
        if mad0 > 0:
            deviates = diff > rules["mad_multiplier"] * mad0
        else:
            denominator = abs(x) + abs(m0)
            deviates = diff > 0 and denominator != 0 and diff / denominator >= threshold
        if deviates:
            streak.append(t)
            if len(streak) == rules["consecutive_samples"]:
                return streak[0]
        else:
            streak.clear()
    return None


def finding_directions(service, ranking_decision, findings_doc, signals):
    """Une exclusivamente finding_refs locales elegibles, nunca derived_refs."""
    links = {}
    entities = ranking_decision["frozen_contract_view"]["analytical"]["complete_observed_entities"]
    for entity in entities:
        if not entity.get("eligible") or entity["candidate_service"]["raw_names"][0] != service:
            continue
        for observation in entity.get("local_observations", []):
            for ref in observation.get("finding_refs", []):
                links.setdefault(ref, set()).update(observation.get("signals", []))
    directions = {signal: set() for signal in signals}
    for finding in findings_doc["frozen_contract_view"]["findings"]:
        direction = finding.get("derived_values", {}).get("direction")
        if (finding.get("entity") != service or finding.get("status") != "triggered"
                or direction not in ("increase", "decrease")):
            continue
        for signal in links.get(finding["finding_id"], set()):
            if signal in directions:
                directions[signal].add(direction)
    return directions


def service_onset(service, table, temporal_policy, ranking_decision, findings_doc, onset_rules):
    times = table["time"].to_pylist()
    found = []
    directions_by_signal = finding_directions(service, ranking_decision, findings_doc, onset_rules["signals"])
    for signal, directions in directions_by_signal.items():
        column = service + "_" + signal
        if column not in table.column_names:
            continue
        for direction in sorted(directions):
            value = signal_onset(times, table[column].to_pylist(), temporal_policy, direction, onset_rules)
            if value is not None:
                found.append(value)
    return min(found) if found else None
