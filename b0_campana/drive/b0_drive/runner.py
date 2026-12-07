"""Sequential subprocess driver; never opens case contents."""

import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import time

from .freeze import ROOT, canonical, sha256, verify

CAMPAIGN = tuple(f"case-{n}" for n in range(2001, 2030))
DEV = ("case-dev0001", "case-dev0002", "case-dev0003")
AUTHORIZATION = {
    "dev": "Desarrollo del flujo: validación del pipeline, no evaluación (autorizado por el investigador 2026-11-16)",
    "campaign": "Modo campaña autorizado explícitamente por el investigador el 2026-11-16 para case-2001..case-2029",
}


def _stderr_tail(text):
    # Retain the last 20 line positions and digests, never arbitrary messages,
    # tracebacks, paths or input snippets emitted by downstream dependencies.
    if isinstance(text, bytes):
        text = text.decode("utf-8", errors="replace")
    return [{"redacted_sha256": hashlib.sha256(line.encode("utf-8")).hexdigest()}
            for line in (text or "").splitlines()[-20:]]


def _execute(module, arguments, cwd, work, case, step):
    start = time.monotonic()
    try:
        result = subprocess.run([sys.executable, "-B", "-m", module, *map(str, arguments)],
                                cwd=cwd, capture_output=True, text=True,
                                encoding="utf-8", errors="replace", timeout=1800)
        code, stderr = result.returncode, result.stderr
    except subprocess.TimeoutExpired as exc:
        code, stderr = 124, exc.stderr
    except OSError:
        code, stderr = 127, "PROCESS_START_FAILED"
    event = {"case_id": case, "step": step, "status": "completed" if code == 0 else "failed",
             "exit_code": code, "seconds": round(time.monotonic() - start, 6)}
    if code:
        event["stderr_tail"] = _stderr_tail(stderr)
    with (work / "driver_log.jsonl").open("a", encoding="utf-8", newline="\n") as stream:
        stream.write(json.dumps(event, sort_keys=True, ensure_ascii=False) + "\n")
    return code


def _artifacts(work, case):
    return [work / "convert/inputs" / case,
            work / "convert/permits" / (case + ".permit.json"),
            work / "convert/audit" / (case + ".conversion_audit.json"),
            work / "jobs" / case, work / "pilot" / case,
            work / "k8s" / (case + ".json")]


def run(mode, cases_root, work_root, freeze=None, cases=None, resume=False,
        *, _campaign_expected=None):
    """The private expected-set seam is Python-only, for synthetic tests."""
    if mode not in AUTHORIZATION:
        raise ValueError("INVALID_MODE")
    expected = CAMPAIGN if _campaign_expected is None else tuple(_campaign_expected)
    selected = tuple(cases) if cases is not None else (expected if mode == "campaign" else DEV)
    if not selected or len(set(selected)) != len(selected) or any(
            not re.fullmatch(r"case-[a-z0-9]{1,32}", c) for c in selected):
        raise ValueError("INVALID_CASES")
    if mode == "campaign":
        if set(selected) != set(expected):
            raise ValueError("CAMPAIGN_CASES_REQUIRED")
        selected = expected
        if freeze is None:
            raise ValueError("CAMPAIGN_FREEZE_REQUIRED")
    else:
        selected = tuple(sorted(selected))
    if freeze is not None and verify(freeze)["status"] != "OK":
        raise ValueError("FREEZE_MISMATCH")
    freeze_hash = sha256(freeze) if freeze is not None else None
    work, source = Path(work_root).resolve(), Path(cases_root).resolve()
    if not work.is_dir():
        raise ValueError("WORK_ROOT_REQUIRED")
    if source == work or source.is_relative_to(work) or work.is_relative_to(source):
        raise ValueError("WORK_CASES_OVERLAP")
    children = list(work.iterdir())
    attempted = {}
    if any(p.is_symlink() for p in work.rglob("*")):
        raise ValueError("WORK_SYMLINK")
    if children and not resume:
        raise ValueError("WORK_ROOT_NOT_EMPTY")
    if resume and children:
        allowed = {"convert", "jobs", "pilot", "k8s", "predictions", "driver_log.jsonl",
                   "summary.json", "predictions_aggregate.json"}
        if any(p.name not in allowed for p in children):
            raise ValueError("NOT_A_DRIVER_RUN")
        if not (work / "driver_log.jsonl").is_file():
            raise ValueError("NOT_A_DRIVER_RUN")
        for line in (work / "driver_log.jsonl").read_text(encoding="utf-8").splitlines():
            event = json.loads(line)
            case = event["case_id"]
            if case is not None and case not in selected:
                raise ValueError("RESUME_CONFIGURATION_MISMATCH")
            if case is not None and event["step"] != "resume":
                attempted[case] = event["step"] if event["status"] == "failed" else None
        if (work / "summary.json").exists():
            previous = json.loads((work / "summary.json").read_bytes())
            if (previous["mode"] != mode or previous["freeze_sha256"] != freeze_hash
                    or [c["case_id"] for c in previous["cases"]] != list(selected)):
                raise ValueError("RESUME_CONFIGURATION_MISMATCH")
    for name in ("convert", "jobs", "pilot", "k8s", "predictions"):
        (work / name).mkdir(exist_ok=True)
    # Identify the run even if execution is interrupted during the first step.
    with (work / "driver_log.jsonl").open("a", encoding="utf-8"):
        pass
    results = []
    purpose = "campaign_evaluation" if mode == "campaign" else "development_integration"
    for case in selected:
        prediction = work / "predictions" / (case + ".prediction.json")
        item = {"case_id": case, "status": "completed", "failed_step": None}
        partial = any(p.exists() for p in _artifacts(work, case))
        if resume and (prediction.exists() or partial or case in attempted):
            item["status"] = "skipped_resume" if prediction.exists() else "needs_manual_cleanup"
            if not prediction.exists():
                item["failed_step"] = attempted.get(case)
            results.append(item)
            # Non-execution events use the same required fields.
            with (work / "driver_log.jsonl").open("a", encoding="utf-8") as stream:
                stream.write(json.dumps({"case_id": case, "step": "resume", "status": item["status"],
                                         "exit_code": 0, "seconds": 0}, sort_keys=True) + "\n")
            continue
        convert_args = ["convert", "--case-dir", source / case, "--out-root", work / "convert",
                        "--purpose", purpose, "--authorization-basis", AUTHORIZATION[mode]]
        if mode == "campaign":
            convert_args.extend(["--campaign-scope", ",".join(expected)])
        steps = [
            ("convert", "case_to_b0", convert_args, ROOT / "convert"),
            ("pilot", "rca_b0.v2.pilot_cli", ["run", "--permit", work / "convert/permits" / (case + ".permit.json"),
                "--job-root", work / "jobs" / case, "--output-root", work / "pilot" / case,
                "--units-registry", ROOT / "core/frozen_inputs/units_registry.v1.json",
                "--operational-units", ROOT / "core/frozen_inputs/operational_units.v2.json",
                "--integration-pilot"], ROOT),
            ("k8s", "rca_k8s", ["evaluate", "--case-dir", source / case,
                                  "--out", work / "k8s" / (case + ".json")], ROOT),
            ("combine", "b0_combine", ["combine", "--pilot-dir", work / "pilot" / case,
                "--k8s-json", work / "k8s" / (case + ".json"), "--case-id", case,
                "--out", prediction], ROOT / "combine"),
        ]
        for step, module, arguments, cwd in steps:
            code = _execute(module, arguments, cwd, work, case, step)
            if code:
                item.update(status="failed", failed_step=step,
                            needs_manual_cleanup=any(p.exists() for p in _artifacts(work, case))
                            or prediction.exists())
                break
        results.append(item)
    aggregate = work / "predictions_aggregate.json"
    aggregate_code = 0
    if not (resume and aggregate.exists()):
        aggregate_code = _execute("b0_combine", ["aggregate", "--predictions-dir", work / "predictions",
            "--expected-cases", ",".join(selected), "--out", aggregate], ROOT / "combine", work, None, "aggregate")
    summary = {"mode": mode, "purpose": purpose, "freeze_sha256": freeze_hash, "cases": results,
               "counts": {s: sum(c["status"] == s for c in results) for s in
                          ("completed", "failed", "needs_manual_cleanup", "skipped_resume")},
               "aggregate_status": "completed" if aggregate_code == 0 else "failed"}
    (work / "summary.json").write_bytes(canonical(summary))
    return summary
