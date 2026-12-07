"""Pure combination and prediction construction."""

from . import CombineError, RULES_PROFILE, __version__, profile_sha256
from .bands import make_bands, unranked


def _analytical(ranking):
    if "frozen_contract_view" in ranking:
        return ranking["frozen_contract_view"]["analytical"]
    return ranking.get("analytical", ranking)


def _name(entity):
    return entity["candidate_service"]["raw_names"][0]


def _candidate_id(entity):
    return entity.get("candidate_id", entity["candidate_service"].get("candidate_id"))


def _flags(k8s):
    flags = {}
    for name, service in k8s["services"].items():
        flag = service["f_flag"]
        if type(flag) is not int or flag not in (0, 1):
            raise CombineError("INVALID_F_FLAG")
        status = service["f_status"]
        if status not in ("evidence", "no_evidence", "not_assessable"):
            raise CombineError("INVALID_F_STATUS")
        flags[name] = {"f_flag": min(RULES_PROFILE["f_cap"], flag),
                       "f_status": status}
    return flags


def _original_bands(analytical, entities):
    """Reconstruct the complete original ranking, including lower tie groups."""
    grouped = {}
    by_id = {_candidate_id(e): e for e in entities}
    if analytical.get("tie_groups"):
        for group in analytical["tie_groups"]:
            key = (group["rank_min"], group["rank_max"], group["anchor_score"])
            names = grouped.setdefault(key, [])
            for ref in group["candidate_refs"]:
                entity = by_id.get(ref)
                if entity is None or not entity["eligible"]:
                    raise CombineError("CORE_CONSISTENCY")
                names.append(_name(entity))
    else:
        for entity in analytical.get("ranked_candidates", []):
            key = (entity["rank_min"], entity["rank_max"], entity["heuristic_score"])
            grouped.setdefault(key, []).append(_name(entity))
    return [{"rank_min": lo, "rank_max": hi, "score": score,
             "services": sorted(names)}
            for (lo, hi, score), names in sorted(grouped.items())]


def _variant(scores):
    bands = make_bands(scores)
    selected = None
    reason = "NO_ELIGIBLE_CANDIDATE"
    if bands:
        if len(bands[0]["services"]) == 1:
            selected = bands[0]["services"][0]
            reason = None
        else:
            reason = "TOP_PRIORITY_TIE"
    return {"bands": bands, "unranked": unranked(scores),
            "n_services": len(scores), "n_ranked": sum(s > 0 for s in scores.values()),
            "selected_service": selected, "abstention_reason": reason}


def combine(ranking_decision: dict, k8s_result: dict) -> dict:
    analytical = _analytical(ranking_decision)
    entities = analytical["complete_observed_entities"]
    flags = _flags(k8s_result)
    universe = set(flags) | {_name(e) for e in entities}
    scores = dict.fromkeys(sorted(universe), 0)
    counts = {}
    for entity in entities:
        if entity["eligible"]:
            name = _name(entity)
            counts[name] = counts.get(name, 0) + 1
            scores[name] = max(scores[name], entity["heuristic_score"])
    duplicates = sorted(name for name, count in counts.items() if count > 1)
    core = _variant(scores)
    if not duplicates and core["bands"] != _original_bands(analytical, entities):
        raise CombineError("CORE_CONSISTENCY")
    enhanced = {name: score + RULES_PROFILE["weights"]["F"] *
                min(RULES_PROFILE["f_cap"], flags.get(name, {}).get("f_flag", 0))
                for name, score in scores.items()}
    return {"b0_core": core, "b0_k8s": _variant(enhanced),
            "duplicate_eligible_names": duplicates}


def build_prediction(case_id, ranking_decision, k8s_result, inputs_sha256) -> dict:
    combined = combine(ranking_decision, k8s_result)
    flags = _flags(k8s_result)
    universe = set(combined["b0_core"]["unranked"])
    for band in combined["b0_core"]["bands"]:
        universe.update(band["services"])
    return {"prediction_version": __version__, "case_id": case_id,
            "profile_sha256": profile_sha256(),
            "k8s_rules_version": k8s_result["rules_version"],
            "k8s_profile_sha256": k8s_result["profile_sha256"],
            "variants": {key: combined[key] for key in ("b0_core", "b0_k8s")},
            "duplicate_eligible_names": combined["duplicate_eligible_names"],
            "f_flags": {name: flags.get(name, {"f_flag": 0,
                                               "f_status": "not_assessable"})
                        for name in sorted(universe)},
            "fault_family_hypothesis": "unknown",
            "mechanism_claim_status": "not_established",
            "inputs_sha256": inputs_sha256}
