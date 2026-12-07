"""Conversión al Evidence Layer; jsonschema es opcional y exclusivamente local."""

from copy import deepcopy
import json
import math
from pathlib import Path
import re

from .online_tools import observational_core
from .persistence import write_json_group

ROOT = Path(__file__).resolve().parent.parent


def _manual_validate(value, schema, root, field="package"):
    if "$ref" in schema:
        target = root
        for key in schema["$ref"].removeprefix("#/").split("/"):
            target = target[key]
        return _manual_validate(value, target, root, field)
    def require(condition):
        if not condition:
            raise ValueError("Paquete inválido: " + field)
    kind = schema.get("type")
    if kind == "object":
        require(isinstance(value, dict))
        require(not set(schema.get("required", [])) - set(value))
        if schema.get("additionalProperties") is False:
            require(not set(value) - set(schema["properties"]))
        for key, item in value.items():
            if key in schema.get("properties", {}):
                _manual_validate(item, schema["properties"][key], root, field + "." + key)
    elif kind == "array":
        require(isinstance(value, list))
        require(len(value) >= schema.get("minItems", 0))
        if schema.get("uniqueItems"):
            require(len(value) == len({json.dumps(v, sort_keys=True) for v in value}))
        for item in value:
            _manual_validate(item, schema["items"], root, field + "[]")
    elif kind == "string":
        require(isinstance(value, str))
        require(len(value) >= schema.get("minLength", 0))
        if "pattern" in schema:
            require(re.search(schema["pattern"], value) is not None)
    elif kind in ("integer", "number"):
        require(type(value) in ((int,) if kind == "integer" else (int, float)))
        require((type(value) is int or math.isfinite(value)) and value >= schema.get("minimum", -float("inf")))
    if "enum" in schema:
        require(value in schema["enum"])
    if "const" in schema:
        require(value == schema["const"])


def validate_package(package, *, force_manual=False):
    schema = json.loads((ROOT / "schemas/evidence-package.schema.json").read_text(encoding="utf-8"))
    if not force_manual:
        try:
            import jsonschema
        except ImportError:
            pass
        else:
            jsonschema.Draft202012Validator(schema).validate(package)
            return "jsonschema"
    _manual_validate(package, schema, schema)
    return "manual"


def to_evidence_package(result, out_path, *, tracker=None):
    path = Path(out_path).resolve()
    if not path.is_relative_to(ROOT):
        raise ValueError("Salida fuera de agentes")
    records = {r["evidence_id"]: r for r in result["evidence_records"]}
    selected = {}
    for entry in result["diagnosis"]["ranking"]:
        ids = entry["evidence_ids"]
        for role in entry.get("evidence_roles", []):
            if role["evidence_id"] not in ids:
                raise ValueError("evidence_role sin cita")
        for eid in ids:
            if eid not in records:
                raise ValueError("Cita sin registro: " + eid)
            if eid not in selected:
                selected[eid] = observational_core(records[eid])
                selected[eid]["interpretation"] = {
                    "inference_level": result.get("inference_level", "direct"),
                    "diagnostic_function": [], "localization": entry["service"]}
            interpretation = selected[eid]["interpretation"]
            for role in entry.get("evidence_roles", []):
                if role["evidence_id"] != eid:
                    continue
                for function in role["diagnostic_function"]:
                    if function not in interpretation["diagnostic_function"]:
                        interpretation["diagnostic_function"].append(function)
                if "suspected_fault" in role:
                    interpretation.setdefault("suspected_fault", role["suspected_fault"])
    for record in selected.values():
        if not record["interpretation"]["diagnostic_function"]:
            record["interpretation"]["diagnostic_function"] = ["context"]
    availability = [{"source": source, "entity": {"type": result.get("entity_types", {}).get(service, "service"), "name": service},
                     "status": item["status"], "reason": item["reason"]}
                    for service, sources in result["signal_availability"].items()
                    for source, item in sources.items()]
    package = {"schema_version": "1.0.0-rc.1", "evidences": list(selected.values()),
               "signal_availability": deepcopy(availability)}
    validator = validate_package(package)
    write_json_group([path], package, tracker)
    return validator
