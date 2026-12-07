"""Read exactly the two case inputs; never inspect other case artifacts."""

from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path


class CaseFormatError(ValueError):
    """Invalid input, with a stable machine-readable ``code``."""

    def __init__(self, code):
        self.code = code
        super().__init__(code)


def _require(condition, code):
    if not condition:
        raise CaseFormatError(code)


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def _reject_constant(value):
    raise ValueError("Non-finite JSON number")


def _read_input(path):
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise CaseFormatError("INPUT_READ_ERROR") from exc
    try:
        data = json.loads(raw, parse_constant=_reject_constant)
    except (ValueError, UnicodeError) as exc:
        raise CaseFormatError("INVALID_JSON") from exc
    _require(isinstance(data, dict), "INVALID_ROOT")
    return data, hashlib.sha256(raw).hexdigest()


def _epoch(value):
    try:
        _require(isinstance(value, str), "INVALID_WINDOW")
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        _require(stamp.tzinfo is not None, "INVALID_WINDOW")
        _require(stamp.utcoffset() == timezone.utc.utcoffset(stamp), "INVALID_WINDOW")
        return stamp.astimezone(timezone.utc).timestamp()
    except (ValueError, OverflowError, OSError) as exc:
        raise CaseFormatError("INVALID_WINDOW") from exc


def _validate_services(services):
    _require(isinstance(services, dict), "INVALID_SERVICES")
    for name, service in services.items():
        _require(isinstance(name, str) and isinstance(service, dict), "INVALID_SERVICE")
        over_time = service.get("over_time", {})
        _require(isinstance(over_time, dict), "INVALID_OVER_TIME")
        for phases in over_time.values():
            _require(isinstance(phases, dict), "INVALID_OVER_TIME")
            for phase in ("PRE", "POST", "WINDOW"):
                entries = phases.get(phase, [])
                _require(isinstance(entries, list), "INVALID_OVER_TIME")
                for entry in entries:
                    _require(isinstance(entry, dict), "INVALID_OVER_TIME")
                    _require(_number(entry.get("value")), "INVALID_OVER_TIME")
                    labels = entry.get("labels", {})
                    _require(isinstance(labels, dict), "INVALID_LABELS")
                    _require(all(isinstance(v, str) for v in labels.values()), "INVALID_LABELS")
        series = service.get("series", {})
        _require(isinstance(series, dict), "INVALID_SERIES")
        ready = series.get("container_ready", [])
        _require(isinstance(ready, list), "INVALID_READY_SERIES")
        for entry in ready:
            _require(isinstance(entry, dict), "INVALID_READY_SERIES")
            points = entry.get("points", [])
            _require(isinstance(points, list), "INVALID_READY_SERIES")
            for point in points:
                _require(isinstance(point, list) and len(point) == 2, "INVALID_READY_POINT")
                _require(all(_number(v) for v in point), "INVALID_READY_POINT")


def load_case(case_dir):
    """Return parsed inputs, UTC epoch boundaries and hashes of original bytes."""
    directory = Path(case_dir)
    metrics, metrics_hash = _read_input(directory / "metrics.json")
    state, state_hash = _read_input(directory / "k8s_state.json")
    _require("window" in metrics, "MISSING_WINDOW")
    _require("services" in metrics, "MISSING_SERVICES")
    _require("events_grouped" in state, "MISSING_EVENTS_GROUPED")
    window = metrics["window"]
    _require(isinstance(window, dict), "INVALID_WINDOW")
    _require(all(key in window for key in ("start", "t_inject", "end")), "INVALID_WINDOW")
    epochs = {key: _epoch(window[key]) for key in ("start", "t_inject", "end")}
    _require(epochs["start"] <= epochs["t_inject"] <= epochs["end"], "INVALID_WINDOW")
    _validate_services(metrics["services"])
    _require(isinstance(state["events_grouped"], list), "INVALID_EVENTS_GROUPED")
    _require(all(isinstance(event, dict) for event in state["events_grouped"]), "INVALID_EVENT")
    return {
        "metrics": metrics,
        "k8s_state": state,
        "window_epoch": epochs,
        "inputs_sha256": {"metrics.json": metrics_hash, "k8s_state.json": state_hash},
    }
