"""Esquema público y validación estricta, implementada con biblioteca estándar."""

import json
import math
from copy import deepcopy
from dataclasses import dataclass
from typing import Any


DIAGNOSIS_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["ranking", "missing_signals", "confidence"],
    "properties": {
        "ranking": {"type": "array", "maxItems": 3, "items": {
            "type": "object", "additionalProperties": False,
            "required": ["service", "failure_type", "evidence_ids", "confidence"],
            "properties": {
                "service": {"type": "string", "minLength": 1},
                "failure_type": {"type": "string", "minLength": 1},
                "evidence_ids": {"type": "array", "uniqueItems": True,
                                 "items": {"type": "string", "minLength": 1}},
                "evidence_roles": {"type": "array", "items": {
                    "type": "object", "additionalProperties": False,
                    "required": ["evidence_id", "diagnostic_function"],
                    "properties": {
                        "evidence_id": {"type": "string", "minLength": 1},
                        "diagnostic_function": {"type": "array", "minItems": 1, "uniqueItems": True,
                            "items": {"type": "string", "enum": ["localization", "fault_identification", "exclusion", "impact", "context"]}},
                        "suspected_fault": {"type": "string", "minLength": 1}}}},
                "confidence": {"type": "number", "minimum": 0, "maximum": 1},
            },
        }},
        "missing_signals": {"type": "array", "uniqueItems": True,
                            "items": {"type": "string", "minLength": 1}},
        "confidence": {"type": "number", "minimum": 0, "maximum": 1},
    },
}


class ValidationError(ValueError):
    pass


@dataclass(frozen=True)
class DiagnosisPolicy:
    allowed_services: tuple[str, ...] = ()
    allowed_failure_types: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        for values in (self.allowed_services, self.allowed_failure_types):
            if not isinstance(values, tuple) or any(
                    not isinstance(value, str) or not value.strip() for value in values):
                raise ValueError("Diagnosis lists must be tuples of nonempty strings")


def diagnosis_schema(policy: DiagnosisPolicy | None = None) -> dict:
    schema = deepcopy(DIAGNOSIS_SCHEMA)
    if policy is not None:
        properties = schema["properties"]["ranking"]["items"]["properties"]
        properties["service"]["enum"] = list(policy.allowed_services)
        properties["failure_type"]["enum"] = list(policy.allowed_failure_types)
        properties["evidence_roles"]["items"]["properties"]["suspected_fault"]["enum"] = list(policy.allowed_failure_types)
    return schema


def parse_json(raw: str) -> Any:
    def pairs(items: list) -> dict:
        result = {}
        for key, value in items:
            if key in result:
                raise ValidationError("duplicate_json_key")
            result[key] = value
        return result

    def constant(_: str) -> None:
        raise ValidationError("nonfinite_json_number")

    try:
        return json.loads(raw, object_pairs_hook=pairs, parse_constant=constant)
    except (ValueError, TypeError, RecursionError):
        raise ValidationError("invalid_json") from None


def _validate(value: Any, schema: dict, field: str = "parameters") -> None:
    def fail(reason):
        raise ValidationError((field + ": " + reason)[:480])
    if "enum" in schema and value not in schema["enum"]:
        fail("not_allowed; allowed=" + json.dumps(schema["enum"], ensure_ascii=True))
    if "const" in schema and value != schema["const"]:
        fail("invalid_constant")
    kind = schema["type"]
    if kind == "object":
        if not isinstance(value, dict):
            fail("expected_object")
        missing = [key for key in schema.get("required", []) if key not in value]
        if missing:
            fail("faltan campos obligatorios: " + ", ".join(missing))
        if schema.get("additionalProperties") is False and set(value) - set(schema["properties"]):
            fail("invalid_fields; allowed=" + json.dumps(list(schema["properties"])))
        for key in value:
            if key in schema["properties"]:
                _validate(value[key], schema["properties"][key], field + "." + key)
    elif kind == "array":
        if not isinstance(value, list):
            fail("expected_array")
        if len(value) < schema.get("minItems", 0) or len(value) > schema.get("maxItems", float("inf")):
            fail("invalid_length; allowed=" + str([schema.get("minItems", 0), schema.get("maxItems")]))
        for index, item in enumerate(value):
            _validate(item, schema["items"], field + "[" + str(index) + "]")
        if schema.get("uniqueItems") and len(value) != len({json.dumps(x, sort_keys=True) for x in value}):
            fail("duplicate_items")
    elif kind == "string":
        if not isinstance(value, str) or (schema.get("minLength", 0) > 0 and not value.strip()) or len(value) < schema.get("minLength", 0) or len(value) > schema.get("maxLength", float("inf")):
            fail("invalid_string_length")
    elif kind in ("number", "integer"):
        if (type(value) not in ((int,) if kind == "integer" else (int, float)) or (type(value) is float and not math.isfinite(value))
                or not schema.get("minimum", -float("inf")) <= value <= schema.get("maximum", float("inf"))):
            fail("invalid_number; allowed=" + str([schema.get("minimum"), schema.get("maximum")]))


def validate_diagnosis(value: Any, evidence_ids: set[str],
                       policy: DiagnosisPolicy | None = None, *,
                       ignore_unknown_fields=True, ignored_fields=None) -> dict:
    value = normalize_fields(value, diagnosis_schema(policy), ignore_unknown_fields, ignored_fields)
    _validate(value, diagnosis_schema(policy))
    services = [entry["service"] for entry in value["ranking"]]
    if len(services) != len(set(services)):
        raise ValidationError("duplicate_candidate")
    for entry in value["ranking"]:
        if not set(entry["evidence_ids"]).issubset(evidence_ids):
            raise ValidationError(("evidence_ids: unobserved=" + json.dumps(sorted(set(entry["evidence_ids"]) - evidence_ids)))[:480])
        for role in entry.get("evidence_roles", []):
            if role["evidence_id"] not in entry["evidence_ids"]:
                raise ValidationError(("evidence_roles.evidence_id: not_in_evidence_ids=" + role["evidence_id"])[:480])
    return value


def structure_issues(value, schema, path="parameters"):
    """Todas las rutas desconocidas/ausentes, sin valores ni excepciones externas."""
    extras, missing = [], []
    if schema["type"] == "object" and isinstance(value, dict):
        properties = schema["properties"]
        extras = [path + "." + key for key in value if key not in properties]
        missing = [path + "." + key for key in schema.get("required", []) if key not in value]
        for key in value:
            if key in properties:
                extra, absent = structure_issues(value[key], properties[key], path + "." + key)
                extras.extend(extra)
                missing.extend(absent)
    elif schema["type"] == "array" and isinstance(value, list):
        for index, item in enumerate(value):
            extra, absent = structure_issues(item, schema["items"], path + "[" + str(index) + "]")
            extras.extend(extra)
            missing.extend(absent)
    return extras, missing


def normalize_fields(value, schema, ignore=True, ignored_fields=None, path="parameters"):
    if schema["type"] == "object" and isinstance(value, dict):
        result = {}
        for key, item in value.items():
            if key in schema["properties"]:
                result[key] = normalize_fields(item, schema["properties"][key], ignore,
                                               ignored_fields, path + "." + key)
            elif ignore:
                if ignored_fields is not None:
                    ignored_fields.append(path + "." + key)
            else:
                result[key] = deepcopy(item)
        return result
    if schema["type"] == "array" and isinstance(value, list):
        return [normalize_fields(item, schema["items"], ignore, ignored_fields,
                                 path + "[" + str(index) + "]") for index, item in enumerate(value)]
    return deepcopy(value)
