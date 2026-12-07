"""`service_hit`: el servicio de `root_cause` coincide con el servicio verdadero (solo si status in {diagnosed, localized_only}). `type_hit`: además `type` coincide con el tipo verdadero. `strict_hit` = service_hit y type_hit y status == "diagnosed".
`abstained` = status == "abstained". `candidate_hit`: si abstained por TOP_BAND_TIE, el servicio verdadero está entre los candidatos; `candidate_type_hit`: y el tipo de ese candidato coincide. Los abstained NO cuentan como acierto estricto.
"""

from . import DiagnoseError


TRUTH_TO_AGENT_TYPE = {"oom": "oom_killed", "crashloop": "crash_loop",
                       "cpu": "cpu", "memory": "memory"}


def normalize_true_type(t):
    try:
        return TRUTH_TO_AGENT_TYPE[t]
    except (KeyError, TypeError):
        raise DiagnoseError("UNKNOWN_TRUE_TYPE") from None


def score_diagnosis(diagnosis, true_service, true_type):
    expected_type = normalize_true_type(true_type)
    status = diagnosis["status"]
    root = diagnosis.get("root_cause") or {}
    service_hit = status in {"diagnosed", "localized_only"} and root.get("service") == true_service
    type_hit = service_hit and root.get("type") == expected_type
    tied = status == "abstained" and diagnosis.get("abstention_reason") == "TOP_BAND_TIE"
    candidates = diagnosis.get("candidates", []) if tied else []
    return {"status": status, "service_hit": service_hit, "type_hit": type_hit,
            "strict_hit": service_hit and type_hit and status == "diagnosed",
            "abstained": status == "abstained",
            "candidate_hit": any(c.get("service") == true_service for c in candidates),
            "candidate_type_hit": any(c.get("service") == true_service and c.get("type") == expected_type
                                      for c in candidates)}
