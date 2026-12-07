"""Fail-fast deterministic orchestration."""
import hashlib
from pathlib import Path

from . import freeze as frozen, official
from .profile import PIPELINE_PROFILE as P
from .steps import execute, run_command


def run_pipeline(mode, cases_root, work_root, freeze=None, run_command=run_command, cases=None):
    if mode not in ("dev", "campaign") or (mode == "campaign" and cases is not None):
        raise ValueError("INVALID_MODE_OR_CASES")
    if cases is not None:
        for case in cases.split(","):
            official.safe_case(case)
    work, source = Path(work_root).resolve(), Path(cases_root).resolve()
    if not work.is_dir() or any(work.iterdir()):
        raise ValueError("WORK_MUST_EXIST_AND_BE_EMPTY")
    if not source.is_dir():
        raise ValueError("CASES_MUST_EXIST")
    if source == work or work in source.parents or source in work.parents:
        raise ValueError("OVERLAPPING_DIRECTORIES")
    if mode == "campaign" and freeze is None:
        raise ValueError("FREEZE_REQUIRED")
    if freeze is not None and frozen.verify(freeze, run_command=run_command)["status"] != "OK":
        raise ValueError("FREEZE_MISMATCH")
    versions, profiles = frozen.metadata()
    summary = {"status": "COMPLETED", "mode": mode, "purpose": None, "cases_total": 0,
               "b0": {}, "ablation_reference": {
                   "note": "referencia de ablación; no es una versión de B0",
                   "metrics_only": {"with_candidate": 0, "tie_abstention": 0, "no_candidates": 0},
                   "metrics_plus_k8s": {"with_candidate": 0, "tie_abstention": 0, "no_candidates": 0}},
               "failed_cases": {}, "mm_profile_sha256": profiles["mm"],
               "pipeline_profile_sha256": profiles["pipeline"],
               "freeze_sha256": frozen.sha256(freeze) if freeze is not None else None,
               "versions": versions, "steps": []}
    for name in P["steps"]:
        if name == "official":
            try:
                index = official.build(work, work / P["outputs"][name])
                missing = [i["case_id"] for i in index if i["status"] == "MISSING_RESULT"]
                if missing:
                    summary["failed_cases"]["official"] = missing
                record = {"name": name, "args": [], "exit_code": 0}
            except (OSError, ValueError, KeyError, TypeError):
                record = {"name": name, "args": [], "exit_code": 2}
            record.update(stdout_sha256=hashlib.sha256(b"").hexdigest(),
                          stderr_sha256=hashlib.sha256(b"").hexdigest())
        else:
            record = execute(name, work, source, mode, cases, run_command)
        summary["steps"].append(record)
        if record["exit_code"] != 0:
            summary.update(status="FAILED", failed_step=name, exit_code=record["exit_code"])
            break
    try:
        driver = official.read_json(work / "summary.json")
        summary.update(purpose=driver["purpose"], cases_total=len(driver["cases"]))
        failed = [c["case_id"] for c in driver["cases"] if c["status"] != "completed"]
        if failed:
            summary["failed_cases"]["drive"] = failed
        for variant, reference in (("b0_core", "metrics_only"), ("b0_k8s", "metrics_plus_k8s")):
            counts = {"with_candidate": 0, "tie_abstention": 0, "no_candidates": 0}
            for path in sorted((work / "predictions").glob("*.prediction.json")):
                value = official.read_json(path)["variants"][variant]
                key = "with_candidate" if value["selected_service"] is not None else (
                    "tie_abstention" if value["abstention_reason"] == "TOP_PRIORITY_TIE" else "no_candidates")
                counts[key] += 1
            summary["ablation_reference"][reference] = counts
        path = work / P["outputs"]["mm"] / "diagnoses_aggregate.json"
        if path.exists():
            aggregate = official.read_json(path)
            summary["b0"] = aggregate["counts"]
            if aggregate.get("failed_cases"):
                summary["failed_cases"]["mm"] = aggregate["failed_cases"]
    except (OSError, ValueError, KeyError, TypeError):
        if summary["status"] != "FAILED":
            summary.update(status="FAILED", failed_step="artifacts", exit_code=2)
    if summary["status"] == "COMPLETED" and summary["failed_cases"]:
        summary["status"] = "PARTIAL"
    official.write_new(work / "pipeline_log.json", {"steps": summary["steps"], "versions": versions,
                       "profile_sha256": profiles, "freeze_sha256": summary["freeze_sha256"]})
    official.write_new(work / "pipeline_summary.json", summary)
    return summary
