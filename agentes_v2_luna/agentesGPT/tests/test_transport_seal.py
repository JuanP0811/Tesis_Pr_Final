"""Cierre del controlador con transporte local; sin solicitudes de modelo."""

import sys
import subprocess

import pytest

from rca_gpt.case import B1_TOOLS
from rca_gpt.io import canonical, write_new
from rca_gpt.launcher import ready_evidence
from rca_gpt.process import ProcessResult, run_process
from rca_gpt.tools import B1ToolSession
from rca_gpt.transport_seal import correlate_responses, seal_after_job


@pytest.fixture
def completed_transport(prepared):
    stage = prepared / "private/launcher"
    stage.mkdir()
    with B1ToolSession(prepared) as session:
        response = session.call("list_services", {})
    item = {"type": "mcp_tool_call", "server": "tesis_b1", "tool": "list_services",
            "status": "completed", "arguments": {},
            "result": {"content": [{"type": "text", "text": canonical(response)}]}}
    events = [{"type": "item.completed", "item": item}, {"type": "turn.completed"}]
    path = stage / "codex.events.jsonl"
    path.write_text("".join(canonical(event) + "\n" for event in events), encoding="utf-8")
    return prepared, events, path


def test_correlates_delivered_responses(completed_transport):
    root, _, _ = completed_transport
    assert correlate_responses(root) == 1


@pytest.mark.parametrize("change", ["response", "duplicate", "unfinished"])
def test_rejects_mismatched_or_incomplete_transport(completed_transport, change):
    root, events, path = completed_transport
    if change == "response":
        events[0]["item"]["result"]["content"][0]["text"] = canonical({"services": []})
    elif change == "duplicate":
        events.insert(0, events[0])
    else:
        events.pop()
    path.write_text("".join(canonical(event) + "\n" for event in events), encoding="utf-8")
    with pytest.raises(ValueError, match="completo|difieren"):
        correlate_responses(root)


def test_rejects_job_without_verified_close(completed_transport):
    root, _, _ = completed_transport
    with pytest.raises(ValueError, match="Job"):
        seal_after_job(root, ProcessResult(0, 0, "", job_closed=False), {}, {})
    assert not (root / "private/launcher/controller-seal.json").exists()


def test_refuses_seal_while_case_process_is_alive(completed_transport):
    root, _, _ = completed_transport
    # Proceso local deliberadamente ajeno al Job cerrado: el control adicional
    # debe detectarlo y rechazar el sellado. Se termina siempre en finally.
    child = subprocess.Popen([sys.executable, "-I", "-B", "-c",
                              "import time; time.sleep(30)", str(root)],
                             creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        with pytest.raises(ValueError, match="terminación"):
            seal_after_job(root, ProcessResult(0, 0, "", job_closed=True), {}, {})
        assert not (root / "private/launcher/controller-seal.json").exists()
    finally:
        child.terminate()
        child.wait(timeout=5)


def test_local_controller_seal_and_audit_integrity(completed_transport):
    root, _, _ = completed_transport
    receipt = {"identity_sha256": "local-test-run"}
    manifest = {"identity_sha256": "local-test-stage"}
    result = run_process([sys.executable, "-I", "-B", "-c", "print('LOCAL_ONLY')"],
                         cwd=root / "agent", timeout_seconds=10,
                         stdout_path=root / "private/launcher/local.stdout",
                         stderr_path=root / "private/launcher/local.stderr")
    seal = seal_after_job(root, result, receipt, manifest)
    assert seal["process_job_closed"] is True
    assert seal["mcp_clean_close"] is False
    assert seal["case_processes_remaining"] == []
    assert not (root / "private/mcp/mcp-closed.json").exists()
    write_new(root / "private/mcp/mcp-ready.json", {
        "run_identity_sha256": receipt["identity_sha256"],
        "stage_identity_sha256": manifest["identity_sha256"], "tools": list(B1_TOOLS)})
    assert ready_evidence(root, receipt, manifest)[1] == seal
    audit = root / "private/mcp/tool-audit.jsonl"
    audit.write_text(audit.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Auditoría cambió"):
        ready_evidence(root, receipt, manifest)


@pytest.fixture
def transport_with_denied_call(prepared):
    # Caso real (P1): el modelo añadió un argumento ajeno y el servidor lo rechazó; Codex lo reporta "failed".
    stage = prepared / "private/launcher"
    stage.mkdir()
    with B1ToolSession(prepared) as session:
        with pytest.raises(Exception) as rejection:
            session.call("get_topology", {"case_id": "case-0001"})
        response = session.call("list_services", {})
    # p1-0.3.2 (D4): el rechazo por parámetros lleva el motivo de validación, no un texto genérico.
    assert str(rejection.value).startswith("parameters: ")
    denied = {"type": "mcp_tool_call", "server": "tesis_b1", "tool": "get_topology", "status": "failed",
              "arguments": {"case_id": "case-0001"}, "error": None,
              "result": {"content": [{"type": "text", "text": str(rejection.value)}]}}
    done = {"type": "mcp_tool_call", "server": "tesis_b1", "tool": "list_services", "status": "completed",
            "arguments": {}, "result": {"content": [{"type": "text", "text": canonical(response)}]}}
    events = [{"type": "item.completed", "item": denied}, {"type": "item.completed", "item": done},
              {"type": "turn.completed"}]
    path = stage / "codex.events.jsonl"
    path.write_text("".join(canonical(event) + "\n" for event in events), encoding="utf-8")
    return prepared, events, path


def test_rejected_calls_are_sealed_when_they_match_the_audit(transport_with_denied_call):
    root, _, _ = transport_with_denied_call
    assert correlate_responses(root) == 2


@pytest.mark.parametrize("change", ["text", "no_result", "transport_error", "delivered_call_marked_failed"])
def test_forged_failed_items_are_not_sealed(transport_with_denied_call, change):
    root, events, path = transport_with_denied_call
    item = events[0]["item"]
    if change == "text":
        item["result"]["content"][0]["text"] = "Otro motivo"
    elif change == "no_result":
        item["result"] = None
    elif change == "transport_error":
        item["error"] = {"message": "fallo de transporte"}
    else:
        events[1]["item"]["status"] = "failed"
    path.write_text("".join(canonical(event) + "\n" for event in events), encoding="utf-8")
    with pytest.raises(ValueError, match="incompleta|difieren|completo"):
        correlate_responses(root)
