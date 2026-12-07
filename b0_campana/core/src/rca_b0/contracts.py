"""Closed neutral input contract. No discovery of private metadata or case labels."""
from __future__ import annotations

import copy
from dataclasses import dataclass
from importlib.resources import files
import json
import re
from typing import Any

from jsonschema import Draft202012Validator
from .errors import BundleError

MAX_MANIFEST_BYTES = 1_048_576
PRIVATE_TEXT = re.compile(
    r"re2ob_[a-z0-9_-]+|evaluator_private|rca_blind_runs|"
    r"\b(?:ground_truth|inject_time|injection_time|root_cause_service|target_service|case_gt|egt_label|expected_fault|expected_service|fault_family|fault_description)\b|"
    r'''["']fault["']\s*[:=]''',
    re.IGNORECASE,
)
PRIVATE_KEYS = re.compile(
    r"^(?:egt(?:_.*)?|ground_?truth|case_gt|root_cause(?:_.*)?|target_service|"
    r"inject(?:ion)?_time|fault(?:_.*)?|expected(?:_.*)?|labels?|scor(?:e|ing)(?:_.*)?|diagnosis)$",
    re.IGNORECASE,
)
ALLOWED_MAPS = {
    "metrics_wide_v1": {"timestamp"},
    "metrics_long_v1": {"timestamp", "entity", "signal", "value"},
    "logs_table_v1": {"timestamp", "entity", "message"},
    "traces_table_v1": {"timestamp", "entity", "trace_id", "span_id", "parent_span_id", "operation", "duration", "status"},
}
AVAILABILITY_REASONS = {
    "available": "CAPTURED",
    "partial": "PARTIAL_CAPTURE",
    "unavailable": "MISSING_CAPTURE",
    "not_collected": "NOT_COLLECTED",
    "unknown": "NOT_VERIFIED",
}
ROLE_TYPES = {
    "timestamp": {"int64"},
    "entity": {"string", "large_string"},
    "message": {"string", "large_string"},
    "signal": {"string", "large_string"},
    "value": {"int64", "float64"},
    "trace_id": {"string", "large_string"},
    "span_id": {"string", "large_string"},
    "parent_span_id": {"string", "large_string"},
    "operation": {"string", "large_string"},
    "duration": {"int64", "float64"},
    "status": {"int64"},
}
SCHEMA = json.loads(files("rca_b0").joinpath("resources/run-manifest.schema.json").read_text(encoding="utf-8"))
VALIDATOR = Draft202012Validator(SCHEMA)


@dataclass(frozen=True)
class Window:
    start: int
    end_exclusive: int


@dataclass(frozen=True)
class RunManifest:
    data: dict[str, Any]
    reference: Window
    analysis: Window


def reject_private_metadata(obj: Any) -> None:
    if isinstance(obj, dict):
        for key, value in obj.items():
            normalized = str(key).replace("-", "_")
            if PRIVATE_KEYS.fullmatch(normalized):
                raise BundleError("PRIVATE_METADATA")
            reject_private_metadata(value)
    elif isinstance(obj, list):
        for value in obj:
            reject_private_metadata(value)
    elif isinstance(obj, str) and PRIVATE_TEXT.search(obj):
        raise BundleError("REVEALING_METADATA")


def strict_json(raw: bytes) -> dict[str, Any]:
    if len(raw) > MAX_MANIFEST_BYTES:
        raise BundleError("MANIFEST_TOO_LARGE")

    def pairs(values):
        result = {}
        for key, value in values:
            if key in result:
                raise BundleError("DUPLICATE_JSON_KEY")
            result[key] = value
        return result

    def constant(_):
        raise BundleError("NONFINITE_JSON")

    try:
        obj = json.loads(raw.decode("utf-8"), object_pairs_hook=pairs, parse_constant=constant)
    except (UnicodeError, json.JSONDecodeError, RecursionError) as exc:
        raise BundleError("INVALID_JSON") from exc
    if not isinstance(obj, dict):
        raise BundleError("INVALID_MANIFEST")
    return obj


def validate_manifest(obj: dict[str, Any]) -> RunManifest:
    obj = copy.deepcopy(obj)
    reject_private_metadata(obj)
    if list(VALIDATOR.iter_errors(obj)):
        raise BundleError("MANIFEST_SCHEMA")
    w = obj["observation_windows"]
    for value in w.values():
        if not (type(value['start']) is int and type(value['end_exclusive']) is int and
                60 <= value["end_exclusive"] - value["start"] <= 3600):
            raise BundleError("WINDOW_DURATION")
    if w["reference"]["end_exclusive"] != w["analysis"]["start"]:
        raise BundleError("WINDOW_CONTIGUITY")
    sources = obj["sources"]
    if {s["source"] for s in sources} != {"metrics", "logs", "traces", "kubernetes"}:
        raise BundleError("SOURCE_SET")
    if len({s["alias"] for s in sources}) != len(sources):
        raise BundleError("DUPLICATE_ALIAS")
    paths = [s["relative_path"] for s in sources if s["relative_path"] is not None]
    if len(paths) != len(set(paths)):
        raise BundleError("DUPLICATE_PATH")
    expected_adapter = {"metrics": {"metrics_wide_v1", "metrics_long_v1"}, "logs": {"logs_table_v1"}, "traces": {"traces_table_v1"}, "kubernetes": set()}
    for source in sources:
        availability = source["availability"]
        if availability["reason_code"] != AVAILABILITY_REASONS[availability["status"]]:
            raise BundleError("AVAILABILITY_REASON")
        present = source["availability"]["status"] in {"available", "partial"}
        if not present:
            if any(source[k] is not None for k in ["relative_path", "sha256", "format", "adapter_id", "timestamp"]) or any(source[k] for k in ["schema_columns", "column_map", "units", "semantics"]):
                raise BundleError("UNAVAILABLE_SOURCE_HAS_PAYLOAD")
            continue
        if source["format"] != "parquet" or source["sha256"] is None or source["timestamp"] is None:
            raise BundleError("INCOMPLETE_SOURCE")
        if source["relative_path"] != f"data/{source['alias']}.parquet":
            raise BundleError("SOURCE_PATH")
        if source["adapter_id"] not in expected_adapter[source["source"]]:
            raise BundleError("ADAPTER_MISMATCH")
        names = [c["name"] for c in source["schema_columns"]]
        for name in names:
            reject_private_metadata({name: None})
        if not names or len(names) != len(set(names)):
            raise BundleError("COLUMN_DECLARATION")
        mapping = source["column_map"]
        if set(mapping) != ALLOWED_MAPS[source["adapter_id"]] or not set(mapping.values()) <= set(names):
            raise BundleError("COLUMN_MAP")
        if len(set(mapping.values())) != len(mapping):
            raise BundleError("COLUMN_MAP_ALIAS")
        columns = {c["name"]: c for c in source["schema_columns"]}
        for role, name in mapping.items():
            if columns[name]["role"] != role:
                raise BundleError("COLUMN_ROLE")
            if columns[name]["logical_type"] not in ROLE_TYPES[role]:
                raise BundleError("COLUMN_ROLE_TYPE")
        for name, column in columns.items():
            if name in mapping.values():
                continue
            fallback = "measurement" if source["adapter_id"] == "metrics_wide_v1" else "auxiliary"
            if column["role"] != fallback:
                raise BundleError("UNMAPPED_COLUMN_ROLE")
            if fallback == "measurement" and column["logical_type"] not in {"int64", "float64"}:
                raise BundleError("MEASUREMENT_TYPE")
        if source["timestamp"]["column"] != mapping["timestamp"]:
            raise BundleError("TIMESTAMP_COLUMN")
        dtype = next(c["logical_type"] for c in source["schema_columns"] if c["name"] == mapping["timestamp"])
        if dtype != "int64":
            raise BundleError("TIMESTAMP_TYPE")
        units = source["units"]
        if len({u["field"] for u in units}) != len(units) or not {u["field"] for u in units} <= set(names):
            raise BundleError("UNIT_FIELD")
        for u in units:
            if (u["unit"] == "unknown") != (u["status"] == "unknown"):
                raise BundleError("UNIT_STATUS")
            if u["native_identity"] != "field-" + u["field"]:
                raise BundleError("UNIT_IDENTITY")
        temporal_units = [u for u in units if u["field"] == mapping["timestamp"]]
        if len(temporal_units) != 1:
            raise BundleError("TIMESTAMP_UNIT_DECLARATION")
        if temporal_units[0]["status"] != "documented" or temporal_units[0]["unit"] != source["timestamp"]["unit"]:
            raise BundleError("TIMESTAMP_UNIT_MISMATCH")
    return RunManifest(obj, Window(**w["reference"]), Window(**w["analysis"]))
