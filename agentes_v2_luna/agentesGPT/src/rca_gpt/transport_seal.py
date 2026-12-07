"""Sellado del controlador tras terminar el Job; no simula un cierre limpio MCP."""

from collections import Counter
import os
from pathlib import Path

from .io import ROOT, digest, parse_json, scoped_file, sha256, write_new
from .process import run_process


def correlate_responses(root):
    stage = root / "private/launcher"
    journal = [parse_json(line) for line in (root / "private/mcp/tool-audit.jsonl").read_text(encoding="utf-8").splitlines()]
    expected = Counter()
    for entry in journal:
        value = entry["response"] if entry["status"] == "delivered" else {"denied_reason": entry["reason"]}
        expected[digest([entry["tool"], entry["arguments"], value])] += 1
    actual = Counter()
    completed = False
    for line in (stage / "codex.events.jsonl").read_text(encoding="utf-8").splitlines():
        event = parse_json(line)
        if event["type"] == "turn.completed":
            completed = True
        item = event.get("item", {})
        if event["type"] == "item.completed" and item.get("type") == "mcp_tool_call":
            # Una llamada rechazada por el servidor llega como item "failed" con el texto del rechazo.
            # Es legítima si coincide con una entrada denied de la auditoría; sin resultado o con
            # error de transporte no lo es.
            if item.get("status") not in ("completed", "failed") or item.get("error") or not item.get("result"):
                raise ValueError("No se puede sellar una llamada MCP incompleta")
            text = item["result"]["content"][0]["text"]
            if item["status"] == "failed":
                value = {"denied_reason": text}
            else:
                try:
                    value = parse_json(text)
                except ValueError:
                    value = {"denied_reason": text}
            actual[digest([item["tool"], item["arguments"], value])] += 1
    if not completed or actual != expected:
        raise ValueError("El transporte no está completo o sus respuestas difieren de la auditoría")
    return len(journal)


def seal_after_job(root, result, receipt, manifest):
    if result.returncode != 0 or not result.job_closed:
        raise ValueError("El proceso no terminó correctamente dentro de su Job")
    correlate_responses(root)
    stage = root / "private/launcher"
    powershell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    check = run_process([str(powershell), "-NoLogo", "-NoProfile", "-NonInteractive", "-File",
                         str(ROOT / "scripts/check_case_processes.ps1"), "-CaseRoot", str(root),
                         "-ControllerPid", str(os.getpid())], cwd=root / "agent", timeout_seconds=15,
                        stdout_path=stage / "process-exit.stdout", stderr_path=stage / "process-exit.stderr")
    if check.returncode != 0 or parse_json(check.stdout) != []:
        raise ValueError("No se pudo comprobar la terminación de los procesos del caso")
    seal = {"status": "closed", "closure_kind": "controller_job_shutdown", "mcp_clean_close": False,
            "process_job_closed": True, "case_processes_remaining": [], "event_responses_match_audit": True,
            "run_identity_sha256": receipt["identity_sha256"], "stage_identity_sha256": manifest["identity_sha256"],
            "audit_sha256": sha256(root / "private/mcp/tool-audit.jsonl")}
    write_new(scoped_file(root, "private/launcher/controller-seal.json"), seal)
    return seal
