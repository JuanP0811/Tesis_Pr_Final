"""Contrato acotado para hallazgos; usa el mismo validador local de citas."""

import json
from .diagnosis import _validate, ValidationError, normalize_fields


def findings_schema(policy, maxima):
    text = {"type": "string", "minLength": 1, "maxLength": maxima["text_chars"]}
    ids = {"type": "array", "maxItems": maxima["evidence_ids"], "uniqueItems": True,
           "items": {"type": "string", "minLength": 1}}
    service = {"type": "string", "enum": list(policy.allowed_services)}
    def objects(properties, maximum):
        return {"type": "array", "maxItems": maximum, "items": {
            "type": "object", "additionalProperties": False,
            "required": list(properties), "properties": properties}}
    return {"type": "object", "additionalProperties": False,
            "required": ["observations", "suspects", "missing_signals"], "properties": {
                "observations": objects({"service": service, "signal": text,
                    "direction": {"type": "string", "enum": ["increase", "decrease", "no_change", "unavailable"]},
                    "statement": text, "evidence_ids": ids}, maxima["observations"]),
                "suspects": objects({"service": service, "rationale": text, "evidence_ids": ids}, maxima["suspects"]),
                "missing_signals": {"type": "array", "maxItems": maxima["missing_signals"], "items": text}}}


def validate_findings(value, observed, policy, maxima, *, ignore_unknown_fields=True, ignored_fields=None):
    value = normalize_fields(value, findings_schema(policy, maxima), ignore_unknown_fields, ignored_fields)
    _validate(value, findings_schema(policy, maxima))
    for item in value["observations"] + value["suspects"]:
        unobserved = set(item["evidence_ids"]) - observed
        if unobserved:
            raise ValidationError(("evidence_ids: unobserved=" + json.dumps(sorted(unobserved)))[:480])
    return value
