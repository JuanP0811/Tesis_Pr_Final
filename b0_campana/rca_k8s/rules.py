"""K1–K5: Kubernetes semantics, aggregated uniformly by service."""

from copy import deepcopy
import hashlib
import json

from .loader import load_case

RULES_VERSION = "K8S-RULES-1.0.0"

RULES_PROFILE = {
    "terminated_reasons": ["OOMKilled", "Error", "ContainerCannotRun", "DeadlineExceeded"],
    "waiting_reasons": [
        "CrashLoopBackOff", "ImagePullBackOff", "ErrImagePull",
        "CreateContainerConfigError", "CreateContainerError", "InvalidImageName",
    ],
    "min_unready_samples": 3,
    "event_object_kinds": ["Pod"],
    "event_warning_reasons": [
        "BackOff", "Unhealthy", "Evicted", "FailedScheduling", "FailedMount",
        "OOMKilling", "Failed", "FailedCreatePodSandBox",
    ],
}

CAVEATS = (
    "k8s_state.pods es un snapshot, no se usa",
    "ausencia de evidencia no es salud",
    "las reglas describen lo observado, no el mecanismo",
)


def profile_sha256():
    canonical = json.dumps(RULES_PROFILE, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _result(status, code, evidence):
    return {"status": status, "reason_codes": [code], "evidence": evidence}


def _entries(service, name, phase):
    return service.get("over_time", {}).get(name, {}).get(phase, [])


def _has_post(service):
    return any(phases.get("POST", []) for phases in service.get("over_time", {}).values())


def _k1(service):
    pre = _entries(service, "restarts_increase", "PRE")
    post = _entries(service, "restarts_increase", "POST")
    s_pre = sum(entry["value"] for entry in pre if entry["value"] > 0)
    s_post = sum(entry["value"] for entry in post if entry["value"] > 0) if post else None
    pods = sorted({entry.get("labels", {}).get("pod", "") for entry in post
                   if entry["value"] > 0 and entry.get("labels", {}).get("pod")})
    evidence = {"restarts_pre": s_pre, "restarts_post": s_post, "pods": pods}
    if not post:
        return _result("not_assessable", "SERIES_MISSING_POST", evidence)
    if s_post > 0:
        if s_pre > 0:
            return _result("not_assessable", "RESTARTS_ALREADY_IN_PRE", evidence)
        return _result("triggered", "RESTARTS_NEW_IN_POST", evidence)
    return _result("not_triggered", "NO_RESTARTS_IN_POST", evidence)


def _reason_tuples(service, names, phase, allowed):
    return {
        (entry.get("labels", {}).get("pod", ""),
         entry.get("labels", {}).get("container", ""), entry["labels"]["reason"])
        for name in names for entry in _entries(service, name, phase)
        if entry["value"] > 0 and entry.get("labels", {}).get("reason") in allowed
    }


def _k2(service):
    names = ("terminated_reason_max", "last_terminated_reason")
    pre = _reason_tuples(service, names, "PRE", RULES_PROFILE["terminated_reasons"])
    post = _reason_tuples(service, names, "POST", RULES_PROFILE["terminated_reasons"])
    # Multiple observations of the same identity are reduced deterministically.
    exits = {}
    for entry in _entries(service, "last_terminated_exitcode", "POST"):
        labels = entry.get("labels", {})
        key = (labels.get("pod", ""), labels.get("container", ""))
        exits[key] = max(exits.get(key, entry["value"]), entry["value"])
    evidence = {"terminations": [
        {"pod": pod, "container": container, "reason": reason,
         "exit_code": exits.get((pod, container))}
        for pod, container, reason in sorted(post)
    ]}
    if not _has_post(service):
        return _result("not_assessable", "SERIES_MISSING_POST", evidence)
    if post - pre:
        return _result("triggered", "TERMINATED_NEW_IN_POST", evidence)
    if post:
        return _result("not_triggered", "TERMINATION_ALREADY_IN_PRE", evidence)
    return _result("not_triggered", "NO_TERMINATION_RECORDED_IN_POST", evidence)


def _k3(service):
    names = ("waiting_reason_max",)
    pre = _reason_tuples(service, names, "PRE", RULES_PROFILE["waiting_reasons"])
    post = _reason_tuples(service, names, "POST", RULES_PROFILE["waiting_reasons"])
    evidence = {"waiting": [
        {"pod": pod, "container": container, "reason": reason}
        for pod, container, reason in sorted(post)
    ]}
    if not _has_post(service):
        return _result("not_assessable", "SERIES_MISSING_POST", evidence)
    if post - pre:
        return _result("triggered", "WAITING_NEW_IN_POST", evidence)
    if post:
        return _result("not_triggered", "WAITING_ALREADY_IN_PRE", evidence)
    return _result("not_triggered", "NO_WAITING_REASON_IN_POST", evidence)


def _k4(service, window):
    availability = {}
    for series in service.get("series", {}).get("container_ready", []):
        for ts, value in series.get("points", []):
            if window["start"] <= ts <= window["end"]:
                availability[ts] = max(availability.get(ts, value), value)
    pre = [value for ts, value in availability.items() if ts < window["t_inject"]]
    post = [value for ts, value in availability.items() if ts >= window["t_inject"]]
    unready_pre = pre.count(0)
    unready_post = post.count(0)
    evidence = {"unready_pre": unready_pre, "unready_post": unready_post,
                "samples_pre": len(pre), "samples_post": len(post)}
    if not post:
        return _result("not_assessable", "SERIES_MISSING_POST", evidence)
    if unready_post >= RULES_PROFILE["min_unready_samples"]:
        if unready_pre > 0:
            return _result("not_assessable", "UNREADY_ALREADY_IN_PRE", evidence)
        return _result("triggered", "UNREADY_NEW_IN_POST", evidence)
    return _result("not_triggered", "READY_IN_POST", evidence)


def _k5(name, events):
    counts = {}
    for event in events:
        # Filter identity and kind first; never copy any event object into output.
        if event.get("service") != name:
            continue
        if event.get("object_kind") not in RULES_PROFILE["event_object_kinds"]:
            continue
        types = event.get("types", [])
        if not isinstance(types, list) or "Normal" in types or "Warning" not in types:
            continue
        reason = event.get("reason")
        if reason not in RULES_PROFILE["event_warning_reasons"] or event.get("first_phase") != "POST":
            continue
        count = event.get("count", 0)
        if type(count) is not int or count < 0:
            continue
        counts[reason] = counts.get(reason, 0) + count
    evidence = {"events": [{"reason": reason, "count": counts[reason]} for reason in sorted(counts)]}
    if counts:
        return _result("triggered", "WARNING_EVENTS_NEW_IN_POST", evidence)
    return _result("not_triggered", "NO_WARNING_EVENTS_NEW_IN_POST", evidence)


def evaluate_case(case_dir):
    """Evaluate the two case files without side effects or ranking integration."""
    loaded = load_case(case_dir)
    services = {}
    for name, service in sorted(loaded["metrics"]["services"].items()):
        rules = {"K1": _k1(service), "K2": _k2(service), "K3": _k3(service),
                 "K4": _k4(service, loaded["window_epoch"]),
                 "K5": _k5(name, loaded["k8s_state"]["events_grouped"])}
        statuses = [rules[key]["status"] for key in ("K1", "K2", "K3", "K4")]
        triggered = "triggered" in statuses
        rules["f_flag"] = int(triggered)
        rules["f_status"] = ("evidence" if triggered else "no_evidence"
                             if "not_triggered" in statuses else "not_assessable")
        rules["corroborated_by_events"] = rules["K5"]["status"] == "triggered"
        services[name] = rules
    return {"rules_version": RULES_VERSION, "profile_sha256": profile_sha256(),
            "window": deepcopy(loaded["metrics"]["window"]),
            "inputs_sha256": loaded["inputs_sha256"], "services": services,
            "caveats": list(CAVEATS)}


def f_flags(result):
    """Pure projection: F is a flag, not a B0 weighted score."""
    return {name: service["f_flag"] for name, service in sorted(result["services"].items())}
