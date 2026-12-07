"""Etapa 4 de P1: especificaciones, etapas, eventos, sellado y orquestación con un Codex guionado."""

from datetime import datetime, timezone
import json
from pathlib import Path
import shutil
import sys

import pytest

from rca_gpt import process as process_module
from rca_gpt.case import prepare_case
from rca_gpt.io import ROOT, canonical, digest, read_json, scoped_file, sha256, write_new
from rca_gpt.isolation import auxiliary_policy_digest, build_spec
from rca_gpt.p1 import launch, runner
from rca_gpt.p1.finalize import PHASES_FILE
from rca_gpt.p1.launch import build_spec_role, load_stage_role, stage_role
from rca_gpt.p1.pool import build_pool
from rca_gpt.p1.prepare import audit_path, load_prepared_p1, prepare_p1
from rca_gpt.p1.prompts import ROLES, SPECIALISTS, role_tools, server_name
from rca_gpt.p1.runner import PreflightError, RoleEvents, run_p1, run_role_session
from rca_gpt.p1.session import RoleToolSession
from rca_gpt.process import ProcessResult
from rca_gpt.tools import ToolDenied
from test_p1_core import QUERIES, findings_for

FAKE_CODEX = Path(sys.executable)  # binario de relleno: solo se necesita un .exe existente


@pytest.fixture
def p1(workspace, case_dir):
    return prepare_p1(case_dir, workspace / "p1", case_id="case-0001")


# ---------- especificación ----------

def test_exec_controls_are_identical_to_the_approved_b1_policy(p1, workspace, case_dir):
    b1_root = prepare_case(case_dir, workspace / "b1", case_id="case-0001")
    from rca_gpt.case import load_prepared
    _, b1_config, _, b1_receipt = load_prepared(b1_root)
    b1_digest = auxiliary_policy_digest(build_spec(b1_root, b1_config, b1_receipt, FAKE_CODEX)["exec_settings"])
    root, config, _, receipt = load_prepared_p1(p1)
    for role in ROLES:
        spec = build_spec_role(root, config, receipt, FAKE_CODEX, role)
        assert auxiliary_policy_digest(spec["exec_settings"]) == b1_digest, role


@pytest.mark.parametrize("role", ROLES)
def test_spec_exposes_only_the_role_server_and_scoped_grants(p1, role):
    root, config, _, receipt = load_prepared_p1(p1)
    spec = build_spec_role(root, config, receipt, FAKE_CODEX, role)
    servers = spec["exec_settings"]["mcp_servers"]
    assert list(servers) == [server_name(role)]
    assert servers[server_name(role)]["enabled_tools"] == list(role_tools(role))
    permissions = spec["common_settings"]["permissions"]
    agent = permissions[spec["agent_profile"]]["filesystem"]
    server = permissions[spec["server_profile"]]["filesystem"]
    assert agent[str(root / "agents" / role)] == "read" and agent[":root"] == "deny"
    assert not any("private" in path or "artifacts" in path for path in agent)
    assert not any(str(root / "agents" / other) in agent for other in ROLES if other != role)
    writes = [path for path, mode in server.items() if mode == "write"]
    assert writes == [str(root / "private/p1" / role / "mcp")]
    assert (str(root / "private/p1/pool") in server) == (role == "rca")
    assert all(not mode == "write" for mode in agent.values())
    assert permissions[spec["agent_profile"]]["network"] == {"enabled": False}
    assert spec["exec_settings"]["features.multi_agent"] is False and spec["exec_settings"]["agents.enabled"] is False
    # p1-0.3.2 (D8): sin --ephemeral, para medir el recorte de code_mode en el registro de sesión.
    assert "--ephemeral" not in spec["argv"] and "--ignore-user-config" in spec["argv"]
    argv_text = " ".join(spec["argv"])
    for other in ROLES:
        if other != role:
            assert server_name(other) not in argv_text


def test_stage_is_role_scoped_single_use_and_tamper_evident(p1):
    result = stage_role(p1, "metrics", codex_executable=FAKE_CODEX)
    assert result["model_called"] is False and result["launch_enabled"] is False
    with pytest.raises(ValueError, match="ya fue preparada"):
        stage_role(p1, "metrics", codex_executable=FAKE_CODEX)
    load_stage_role(p1, "metrics")
    with pytest.raises(Exception):
        load_stage_role(p1, "logs")  # sin etapa propia
    schema = scoped_file(p1, "private/p1/metrics/launcher/generation.schema.json")
    with schema.open("a", encoding="utf-8") as stream:
        stream.write(" ")
    with pytest.raises(ValueError, match="alterado"):
        load_stage_role(p1, "metrics")


def test_rca_stage_requires_a_sealed_pool(p1):
    with pytest.raises(ValueError, match="no está sellado"):
        stage_role(p1, "rca", codex_executable=FAKE_CODEX)
    build_pool(p1, {role: {"status": "failed", "reason": "prueba"} for role in SPECIALISTS})
    stage_role(p1, "rca", codex_executable=FAKE_CODEX)
    manifest = load_stage_role(p1, "rca")[-1]
    assert manifest["pool_seal_sha256"] == sha256(scoped_file(p1, "private/p1/pool/pool-seal.json"))


def test_generation_schemas_are_strict_subsets(p1):
    snapshot = load_prepared_p1(p1)[2]
    findings = launch.generation_schema_role("metrics", snapshot)
    assert findings["properties"]["suspects"]["items"]["properties"]["service"]["enum"] == snapshot["services"]
    assert "maxItems" not in canonical(findings) and "$schema" not in canonical(findings)
    diagnosis = launch.generation_schema_role("rca", snapshot)
    assert diagnosis["properties"]["ranking"]["items"]["properties"]["service"]["enum"] == snapshot["services"]


def test_release_policy_p1_requires_enabling_and_validation(workspace):
    policy = read_json(launch.RELEASE_P1_PATH)
    # p1-0.4.0 (P1v4): inspección nativa rehecha en F5 (local-validation/p040-native); ejecución habilitada para el
    # piloto F6; campaña habilitada el 2026-12-04 en el holdout (docs/PREREGISTRO_P040.md).
    assert policy["campaign_enabled"] is True and policy["approval_scope"] == "p040_propios29_luna"
    assert policy["model_execution_enabled"] is True
    assert all(e["path"].startswith("local-validation/p040-native/") for e in policy["native_approval_reports"].values())
    enabled = launch.RELEASE_P1_PATH
    assert policy["allowed_model"] in ("gpt-6-luna", "gpt-6.1-terra")
    extra = [r["source_manifest_sha256"] for name in ("campaign_egt12_luna", "campaign_rcaeval_holdout_luna", "campaign_p040_propios29_r1")
             for r in read_json(ROOT / name / "cases.lock.json").values()]
    assert sorted(policy["allowed_source_manifest_sha256s"]) == sorted(extra) and len(extra) == 65
    assert runner.require_release_p1(path=enabled) == policy
    blocked = workspace / "blocked-p1.json"
    blocked.write_text(json.dumps({**policy, "model_execution_enabled": False}), encoding="utf-8")
    with pytest.raises(ValueError, match="bloqueado"):
        runner.require_release_p1(path=blocked)
    blocked.write_text(json.dumps({**policy, "campaign_enabled": None}), encoding="utf-8")
    with pytest.raises(ValueError, match="bloqueado"):
        runner.require_release_p1(path=blocked)
    with pytest.raises(ValueError, match="requiere --allow-model-request"):
        run_p1(Path("irrelevante"))


# ---------- eventos ----------

def line(**event):
    return canonical(event)


def test_role_events_accept_only_the_role_server_and_tools():
    ok = RoleEvents("gpt-6-luna", "logs")
    for event in (line(type="thread.started", thread_id="t1"), line(type="turn.started"),
                  line(type="item.completed", item={"id": "i", "type": "mcp_tool_call", "server": "tesis_p1_logs", "tool": "query_logs"}),
                  line(type="turn.completed", usage={"input_tokens": 10, "cached_input_tokens": 4, "output_tokens": 3})):
        ok.feed(event)
    assert ok.finish()["usage"]["input_tokens"] == 10
    for server, tool in (("tesis_b1", "query_logs"), ("tesis_p1_metrics", "query_logs"),
                         ("tesis_p1_logs", "query_metrics"), ("tesis_p1_logs", "read_findings")):
        bad = RoleEvents("gpt-6-luna", "logs")
        with pytest.raises(ValueError, match="fuera de las capacidades"):
            bad.feed(line(type="item.completed", item={"id": "i", "type": "mcp_tool_call", "server": server, "tool": tool}))
    rca = RoleEvents("gpt-6-luna", "rca")
    rca.feed(line(type="item.started", item={"id": "i", "type": "mcp_tool_call", "server": "tesis_p1_rca", "tool": "read_findings"}))


@pytest.mark.parametrize("event", [
    line(type="turn.failed"), line(type="item.completed", item={"type": "command_execution"}),
    line(type="item.completed", item={"type": "error", "message": "x"}), line(type="algo.desconocido"),
    line(type="turn.started", model="otro-modelo"),
])
def test_role_events_reject_unauthorised_or_unknown(event):
    parser = RoleEvents("gpt-6-luna", "metrics")
    parser.feed(line(type="turn.started"))
    with pytest.raises(ValueError):
        parser.feed(event)


def test_role_events_reject_second_turn_and_incomplete_runs():
    parser = RoleEvents("gpt-6-luna", "metrics")
    parser.feed(line(type="thread.started", thread_id="t"))
    parser.feed(line(type="turn.started"))
    with pytest.raises(ValueError, match="único turno"):
        parser.feed(line(type="turn.started"))
    with pytest.raises(ValueError, match="incompleta"):
        RoleEvents("gpt-6-luna", "metrics").finish()


# ---------- Codex guionado de extremo a extremo ----------

class ScriptedCodex:
    """Sustituye run_process: simula codex.exe (versión, login, exec) y delega lo demás al real."""

    def __init__(self, behaviors, tick=lambda role: None):
        self.behaviors, self.tick, self.executed = behaviors, tick, []
        self.real = process_module.run_process
        self.threads = 0

    def __call__(self, argv, *, cwd, input_text="", timeout_seconds, stdout_path, stderr_path, on_stdout=None, **kw):
        if Path(str(argv[0])).name.lower() not in ("python.exe", "codex.exe") or argv[1:2] == ["-NoLogo"]:
            return self.real(argv, cwd=cwd, input_text=input_text, timeout_seconds=timeout_seconds,
                             stdout_path=stdout_path, stderr_path=stderr_path, on_stdout=on_stdout, **kw)
        stdout, stderr = Path(stdout_path), Path(stderr_path)
        if argv[1] == "--version":
            stdout.write_text("codex-cli 0.167.2\n", encoding="utf-8"); stderr.write_text("", encoding="utf-8")
            return ProcessResult(0, 0.1, "codex-cli 0.167.2\n", True)
        if argv[1:3] == ["login", "status"]:
            stdout.write_text("Logged in using ChatGPT\n", encoding="utf-8"); stderr.write_text("", encoding="utf-8")
            return ProcessResult(0, 0.1, "Logged in using ChatGPT\n", True)
        role = Path(cwd).name
        self.executed.append(role)
        behavior = self.behaviors.get(role, {})
        self.threads += 1
        events = [line(type="thread.started", thread_id="thread-%d" % self.threads), line(type="turn.started")]
        root = Path(cwd).parents[1]
        session = RoleToolSession(root, role)
        out = Path(argv[argv.index("--output-last-message") + 1])
        try:
            ready = {"run_identity_sha256": session.receipt["identity_sha256"], "role": role,
                     "stage_identity_sha256": load_stage_role(root, role)[-1]["identity_sha256"],
                     "tools": [s["name"] for s in session.specifications],
                     "catalog_sha256": digest(session.specifications), "status": "ready"}
            write_new(scoped_file(root, "private/p1/%s/mcp/mcp-ready.json" % role), ready)
            for index, (tool, arguments) in enumerate(behavior.get("calls", []), 1):
                try:
                    status, text = "completed", canonical(session.call(tool, arguments))
                except ToolDenied as denied:  # Codex entrega un rechazo del servidor como item "failed"
                    status, text = "failed", str(denied)
                events.append(line(type="item.completed", item={
                    "id": "item_%d" % index, "type": "mcp_tool_call", "server": server_name(role), "tool": tool,
                    "arguments": arguments, "status": status, "error": None,
                    "result": {"content": [{"type": "text", "text": text}], "structured_content": None}}))
        finally:
            session.close()
        if behavior.get("crash"):
            events.append(line(type="turn.failed"))
        else:
            events.append(line(type="turn.completed", usage={"input_tokens": 1000, "cached_input_tokens": 400,
                                                            "output_tokens": 50, "reasoning_output_tokens": 20}))
        text = "".join(e + "\n" for e in events)
        stdout.write_text(text, encoding="utf-8"); stderr.write_text("", encoding="utf-8")
        out.write_text(behavior["output"](session) if callable(behavior.get("output")) else
                       canonical(behavior.get("output", {})), encoding="utf-8")
        for event in events:
            if on_stdout:
                on_stdout(event + "\n")
        return ProcessResult(1 if behavior.get("exit") else 0, 1.5, text, True)


def verified_report(root, role):
    manifest = load_stage_role(root, role)[-1]
    report = {"status": "verified", "role": role, "scope": "stub", "stage_identity_sha256": manifest["identity_sha256"],
              "profiles": {}, "created_at": datetime.now(timezone.utc).isoformat()}
    write_new(scoped_file(root, "private/p1/%s/launcher/isolation-report.json" % role), report)
    return report


@pytest.fixture
def harness(p1, workspace, monkeypatch):
    root, config, snapshot, receipt = load_prepared_p1(p1)
    monkeypatch.setattr(launch, "find_codex", lambda executable=None: FAKE_CODEX)
    monkeypatch.setattr(runner, "verify_isolation_role", lambda prepared, role: verified_report(prepared, role))
    approvals = {}
    for role in ROLES:
        approvals[role] = None
    policy = {"model_execution_enabled": True, "validation_status": "passed", "native_tool_catalog_verified": True,
              "campaign_enabled": False, "allowed_model": config.model, "codex_version": "0.167.2",
              "platform": "win32", "sandbox": "mxc",
              "allowed_source_manifest_sha256": receipt["source_manifest_sha256"], "native_approval_reports": {}}
    relative = p1.relative_to(ROOT)
    for role in ROLES:
        # La política de auxiliares es la misma para todos los roles: se calcula con la especificación real.
        spec = build_spec_role(root, config, receipt, FAKE_CODEX, role)
        path = p1.parent / ("approval-%s.json" % role)
        path.write_text(canonical({"bounded_auxiliaries_approved": True, "codex_sha256": sha256(FAKE_CODEX),
                                   "policy_sha256": auxiliary_policy_digest(spec["exec_settings"])}), encoding="utf-8")
        policy["native_approval_reports"][role] = {"path": str(path.relative_to(ROOT)), "sha256": sha256(path)}
    return p1, policy


def tools_for(root):
    service = load_prepared_p1(root)[2]["services"][0]
    return {role: [(QUERIES[role][0], QUERIES[role][1](service))] for role in SPECIALISTS}, service


def good_behaviors(root):
    calls, service = tools_for(root)

    def findings(session):
        ids = sorted(session.records)
        return canonical(findings_for(service, ids) if ids else {"observations": [], "suspects": [], "missing_signals": ["sin datos"]})

    def diagnosis(session):
        eid = sorted(session.records)[0]
        return canonical({"source_assessment": [{"role": "metrics", "service": service, "verdict": "accepted",
                                                 "reason": "Guionado."}],
                          "status": "diagnosed", "ranking": [{"service": service, "failure_type": "unknown",
                          "evidence_ids": [eid], "confidence": 0.2, "causal_explanation": "Hipótesis guionada."}],
                          "evidence_interpretations": [{"evidence_id": eid, "inference_level": "inferred",
                                                        "diagnostic_function": ["context"], "suspected_fault": "unknown"}],
                          "limitations": ["Guionado sin modelo."]})
    behaviors = {role: {"calls": [("list_services", {})] + calls[role], "output": findings} for role in SPECIALISTS}
    behaviors["rca"] = {"calls": [("list_services", {}), ("read_findings", {"cursor": 0})], "output": diagnosis}
    return behaviors


def test_full_run_with_scripted_codex_produces_p1_artifacts(harness, monkeypatch):
    p1, policy = harness
    codex = ScriptedCodex(good_behaviors(p1))
    monkeypatch.setattr(runner, "run_process", codex)
    execution = run_p1(p1, allow_model_request=True, policy=policy)
    assert codex.executed == ["metrics", "logs", "traces", "k8s", "rca"]  # secuencial y en orden fijo
    assert execution["method"] == "p1" and execution["execution_kind"] == "codex_subscription"
    assert execution["forced_roles"] == [] and execution["validation"] == "passed"
    assert execution["usage"]["input_tokens"] == 5000 and execution["usage_complete"] is True
    assert execution["usage"]["reasoning_output_tokens"] == 100  # crudo por campo, sin mezclar
    assert execution["model_verified"] is None and execution["subscription_usage"] is None
    assert set(execution["closure_kinds"].values()) == {"controller_job_shutdown"}
    assert {p["thread_id"] for p in execution["phases"].values()} == {"thread-%d" % i for i in range(1, 6)}
    assert all(p["status"] == "completed" for p in execution["phases"].values())
    for role in ROLES:
        assert (p1 / "private/p1" / role / "launcher/controller-seal.json").exists()
    assert (p1 / "artifacts/completed.json").exists()
    with pytest.raises(ValueError, match="ya contiene resultados"):
        run_p1(p1, allow_model_request=True, policy=policy)


def test_specialist_failure_after_launch_forces_the_role_and_continues(harness, monkeypatch):
    p1, policy = harness
    behaviors = good_behaviors(p1)
    behaviors["logs"]["crash"] = True
    monkeypatch.setattr(runner, "run_process", ScriptedCodex(behaviors))
    execution = run_p1(p1, allow_model_request=True, policy=policy)
    assert execution["forced_roles"] == ["logs"]
    logs = execution["phases"]["logs"]
    assert logs["status"] == "failed" and "ValueError" in logs["reason"]
    assert logs["usage"] is None  # no se inventa un cero
    assert execution["usage_complete"] is False and execution["usage"] is None
    assert execution["phases"]["rca"]["status"] == "completed"
    assert (p1 / "private/p1/logs/launcher/failure.json").exists()


def test_invalid_specialist_output_is_forced_not_accepted(harness, monkeypatch):
    p1, policy = harness
    behaviors = good_behaviors(p1)
    behaviors["traces"]["output"] = canonical({"observations": [{"service": "inventado"}], "suspects": [], "missing_signals": []})
    monkeypatch.setattr(runner, "run_process", ScriptedCodex(behaviors))
    execution = run_p1(p1, allow_model_request=True, policy=policy)
    assert execution["forced_roles"] == ["traces"] and execution["phases"]["traces"]["forced_reason"].startswith("findings_invalid")


def test_rca_failure_leaves_no_diagnosis_and_no_artifacts(harness, monkeypatch):
    p1, policy = harness
    behaviors = good_behaviors(p1)
    behaviors["rca"]["crash"] = True
    monkeypatch.setattr(runner, "run_process", ScriptedCodex(behaviors))
    result = run_p1(p1, allow_model_request=True, policy=policy)
    assert result["status"] == "rca_failed" and result["diagnostic_result_accepted"] is False
    assert not any((p1 / "artifacts").iterdir())
    assert read_json(p1 / PHASES_FILE)["status"] == "rca_failed"


def test_preflight_failure_aborts_the_whole_case(harness, monkeypatch):
    p1, policy = harness
    codex = ScriptedCodex(good_behaviors(p1))
    real = codex.__call__

    def no_login(argv, **kw):
        if len(argv) > 2 and argv[1:3] == ["login", "status"]:
            Path(kw["stdout_path"]).write_text("Not logged in\n", encoding="utf-8")
            Path(kw["stderr_path"]).write_text("", encoding="utf-8")
            return ProcessResult(1, 0.1, "Not logged in\n", True)
        return real(argv, **kw)
    monkeypatch.setattr(runner, "run_process", no_login)
    with pytest.raises(PreflightError, match="metrics"):
        run_p1(p1, allow_model_request=True, policy=policy)
    assert codex.executed == []  # no hubo inferencia
    assert read_json(p1 / PHASES_FILE)["status"] == "aborted"
    assert not any((p1 / "artifacts").iterdir())


def test_wrong_model_or_case_hash_is_refused_before_launch(harness, monkeypatch):
    p1, policy = harness
    codex = ScriptedCodex(good_behaviors(p1))
    monkeypatch.setattr(runner, "run_process", codex)
    bad = {**policy, "allowed_source_manifest_sha256": "0" * 64}
    with pytest.raises(PreflightError, match="autorizados"):
        run_p1(p1, allow_model_request=True, policy=bad)
    assert codex.executed == []


def test_stale_isolation_report_blocks_a_role(harness, monkeypatch):
    p1, policy = harness
    stage_role(p1, "metrics", codex_executable=FAKE_CODEX)
    report = verified_report(p1, "metrics")
    path = scoped_file(p1, "private/p1/metrics/launcher/isolation-report.json")
    path.unlink()
    report["created_at"] = "2020-01-01T00:00:00+00:00"
    write_new(path, report)
    monkeypatch.setattr(runner, "run_process", ScriptedCodex(good_behaviors(p1)))
    with pytest.raises(PreflightError, match="caducada"):
        run_role_session(p1, "metrics", policy)


def test_a_role_session_cannot_be_reused(harness, monkeypatch):
    p1, policy = harness
    monkeypatch.setattr(runner, "run_process", ScriptedCodex(good_behaviors(p1)))
    stage_role(p1, "metrics", codex_executable=FAKE_CODEX)
    verified_report(p1, "metrics")
    run_role_session(p1, "metrics", policy)
    with pytest.raises(PreflightError, match="reutilizarse"):
        run_role_session(p1, "metrics", policy)


def test_tampered_transport_is_not_sealed(harness, monkeypatch):
    p1, policy = harness
    behaviors = good_behaviors(p1)
    monkeypatch.setattr(runner, "run_process", ScriptedCodex(behaviors))
    stage_role(p1, "metrics", codex_executable=FAKE_CODEX)
    verified_report(p1, "metrics")
    original = runner.seal_after_job_role

    def tamper(root, role, result, receipt, manifest):
        events = scoped_file(root, "private/p1/%s/launcher/codex.events.jsonl" % role)
        events.write_text(events.read_text(encoding="utf-8").replace("EV-", "EX-"), encoding="utf-8")
        return original(root, role, result, receipt, manifest)
    monkeypatch.setattr(runner, "seal_after_job_role", tamper)
    outcome = run_role_session(p1, "metrics", policy)
    assert outcome["status"] == "failed" and "difieren de la auditoría" in outcome["reason"]
    assert not scoped_file(p1, "private/p1/metrics/launcher/controller-seal.json").exists()


def test_finalize_detects_post_run_tampering(harness, monkeypatch):
    p1, policy = harness
    monkeypatch.setattr(runner, "run_process", ScriptedCodex(good_behaviors(p1)))
    run_p1(p1, allow_model_request=True, policy=policy)
    from rca_gpt.p1.finalize import finalize_p1
    for name in ("completed.json", "diagnosis.json", "evidence-package.json", "execution.json"):
        (p1 / "artifacts" / name).unlink()
    events = scoped_file(p1, "private/p1/logs/launcher/codex.events.jsonl")
    events.write_text(events.read_text(encoding="utf-8") + " ", encoding="utf-8")
    with pytest.raises(ValueError, match="alterada"):
        finalize_p1(p1, p1 / "private/p1/rca/launcher/output.raw.json", execution_kind="codex_subscription")


def test_denied_calls_do_not_prevent_sealing_but_forged_ones_do(harness, monkeypatch):
    # Caso real del primer piloto: el modelo añadió un argumento ajeno (case_id) y el servidor lo rechazó.
    p1, policy = harness
    behaviors = good_behaviors(p1)
    behaviors["metrics"]["calls"].insert(0, ("get_topology", {"case_id": "case-0001"}))
    codex = ScriptedCodex(behaviors)
    monkeypatch.setattr(runner, "run_process", codex)
    stage_role(p1, "metrics", codex_executable=FAKE_CODEX)
    verified_report(p1, "metrics")
    outcome = run_role_session(p1, "metrics", policy)
    assert outcome["status"] == "completed" and outcome["closure_kind"] == "controller_job_shutdown"
    audit = [json.loads(l) for l in audit_path(p1, "metrics").read_text(encoding="utf-8").splitlines()]
    assert audit[0]["status"] == "denied"


def test_a_failed_item_that_does_not_match_the_audit_is_not_sealed(harness, monkeypatch):
    p1, policy = harness
    behaviors = good_behaviors(p1)
    behaviors["metrics"]["calls"].insert(0, ("get_topology", {"case_id": "case-0001"}))
    monkeypatch.setattr(runner, "run_process", ScriptedCodex(behaviors))
    stage_role(p1, "metrics", codex_executable=FAKE_CODEX)
    verified_report(p1, "metrics")
    original = runner.seal_after_job_role

    def forge(root, role, result, receipt, manifest):
        events = scoped_file(root, "private/p1/%s/launcher/codex.events.jsonl" % role)
        events.write_text(events.read_text(encoding="utf-8").replace("parameters: ", "otro motivo: "), encoding="utf-8")
        return original(root, role, result, receipt, manifest)
    monkeypatch.setattr(runner, "seal_after_job_role", forge)
    outcome = run_role_session(p1, "metrics", policy)
    assert outcome["status"] == "failed" and "difieren de la auditoría" in outcome["reason"]


def test_a_failed_item_without_result_is_incomplete(harness):
    p1, _ = harness
    stage_role(p1, "metrics", codex_executable=FAKE_CODEX)
    stage = scoped_file(p1, "private/p1/metrics/launcher")
    audit_path(p1, "metrics").write_text("", encoding="utf-8")
    (stage / "codex.events.jsonl").write_text(
        line(type="item.completed", item={"type": "mcp_tool_call", "status": "failed", "error": None, "result": None}) + "\n"
        + line(type="turn.completed", usage={}) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="incompleta"):
        runner.correlate_responses_role(p1, "metrics")
