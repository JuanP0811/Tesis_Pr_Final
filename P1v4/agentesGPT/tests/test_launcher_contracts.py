"""Pruebas preparadas para ejecutar únicamente cuando el usuario lo autorice.

Estas pruebas no lanzan Codex, sandbox, sondas ni solicitudes de modelo.
No sustituyen las verificaciones reales del SO y del catálogo de herramientas.
"""

import json

import pytest

from rca_gpt.case import load_prepared
from rca_gpt.events import CodexEvents
from rca_gpt.io import ROOT, read_json
from rca_gpt.isolation import build_spec, find_codex, generation_schema, toml_value
from rca_gpt.launcher import require_release, run_b1
from rca_gpt.process import controlled_environment


def feed(parser, value):
    parser.feed(json.dumps(value))


def test_release_blocks_unvalidated_launcher(prepared, workspace, monkeypatch):
    blocked_policy = workspace / "blocked-release.json"
    blocked_policy.write_text(json.dumps({"model_execution_enabled": False, "validation_status": "not_run"}), encoding="utf-8")
    monkeypatch.setattr("rca_gpt.launcher.RELEASE_PATH", blocked_policy)
    with pytest.raises(ValueError, match="todavía no ha sido validada"):
        require_release()
    with pytest.raises(ValueError, match="todavía no ha sido validada"):
        run_b1(prepared, allow_model_request=True)


def test_model_request_requires_explicit_flag(prepared):
    with pytest.raises(ValueError, match="allow-model-request"):
        run_b1(prepared)


def test_environment_does_not_forward_keys(monkeypatch):
    for name in ("OPENAI_API_KEY", "GEMINI_API_KEY", "CODEX_API_KEY", "NODE_OPTIONS", "PYTHONPATH", "RCA_GROUND_TRUTH"):
        monkeypatch.setenv(name, "forbidden")
    assert "forbidden" not in controlled_environment().values()


def test_toml_does_not_interpolate_shell_text():
    import tomllib
    sample = 'C:\\test path\\$(read-secret)\\`literal`'
    assert tomllib.loads("path=" + toml_value(sample))["path"] == sample


def test_prefers_matching_npm_install_over_stale_native_binary(workspace, monkeypatch):
    shim = workspace / "codex.cmd"
    package = workspace / "node_modules/@openai/codex"
    binary = package / "vendor/bin/codex.exe"
    binary.parent.mkdir(parents=True)
    binary.write_bytes(b"not-an-executable-test-placeholder")
    policy = read_json(ROOT / "config/codex-release.json")
    (package / "package.json").write_text(json.dumps({"version": policy["codex_version"]}), encoding="utf-8")
    paths = {"codex.cmd": str(shim), "codex.exe": str(workspace / "old/codex.exe")}
    monkeypatch.setattr("rca_gpt.isolation.shutil.which", lambda name: paths.get(name))
    assert find_codex() == binary.resolve()


def test_policies_separate_agent_and_server(prepared):
    # No se ejecuta ni busca un binario. Solo se construye la especificación
    # utilizando un archivo existente como stand-in para su hash.
    _, config, snapshot, receipt = load_prepared(prepared)
    spec = build_spec(prepared, config, receipt, ROOT / "bootstrap.py")
    profiles = spec["common_settings"]["permissions"]
    agent = profiles[spec["agent_profile"]]
    server = profiles[spec["server_profile"]]
    assert agent["filesystem"][":root"] == "deny"
    assert str(prepared / "private/snapshot.json") not in agent["filesystem"]
    assert server["filesystem"][str(prepared / "private/snapshot.json")] == "read"
    assert server["filesystem"][str(prepared / "private/mcp")] == "write"
    assert agent["network"]["enabled"] is False and server["network"]["enabled"] is False
    assert "--ignore-user-config" in spec["argv"]
    assert spec["exec_settings"]["forced_login_method"] == "chatgpt"
    assert spec["exec_settings"]["features.multi_agent"] is False
    assert spec["exec_settings"]["agents.enabled"] is False
    assert spec["exec_settings"]["tools.experimental_request_user_input.enabled"] is False
    assert spec["exec_settings"]["tools.update_plan.enabled"] is False
    assert spec["exec_settings"]["features.goals"] is False
    assert spec["exec_settings"]["features.code_mode"] == {
        "enabled": True, "excluded_tool_namespaces": ["functions", "clock"]}
    assert spec["exec_settings"]["model"] == config.model
    schema = generation_schema(snapshot)
    assert schema["properties"]["ranking"]["items"]["properties"]["service"]["enum"] == snapshot["services"]
    assert "maxItems" in read_json(ROOT / "schemas/diagnosis.schema.json")["properties"]["ranking"]


@pytest.mark.parametrize("item", [
    {"type": "command_execution"}, {"type": "file_change"}, {"type": "web_search"},
    {"type": "collab_agent_tool_call"},
    {"type": "mcp_tool_call", "id": "1", "server": "otro", "tool": "query_metrics"},
    {"type": "mcp_tool_call", "id": "1", "server": "tesis_b1", "tool": "read_file"},
])
def test_events_reject_unknown_capabilities(item):
    with pytest.raises(ValueError):
        feed(CodexEvents("gpt-6-luna"), {"type": "item.started", "item": item})


def test_captures_usage_without_inventing_model():
    parser = CodexEvents("gpt-6-luna")
    feed(parser, {"type": "thread.started", "thread_id": "thread-example"})
    feed(parser, {"type": "turn.started"})
    feed(parser, {"type": "turn.completed", "usage": {"input_tokens": 20, "cached_input_tokens": 5, "output_tokens": 4}})
    assert parser.finish()["model_reported"] is None
    assert parser.finish()["usage"]["input_tokens"] == 20


def test_rejects_incomplete_run_and_model_substitution():
    parser = CodexEvents("gpt-6-luna")
    with pytest.raises(ValueError, match="incompleta"):
        parser.finish()
    with pytest.raises(ValueError, match="otro modelo"):
        feed(parser, {"type": "turn.started", "model": "gpt-6.1-terra"})


def test_known_startup_warning_is_not_a_tool_call():
    parser = CodexEvents("gpt-6-luna")
    feed(parser, {"type": "item.completed", "item": {"type": "error", "message":
         "Under-development features enabled: code_mode, skip_host_skill_discovery. Additional warning details."}})
    assert len(parser.startup_warnings) == 1
    with pytest.raises(ValueError):
        feed(parser, {"type": "item.completed", "item": {"type": "error", "message": "Authentication failed"}})


def test_release_policies_authorize_only_the_36_rcaeval_cases():
    from rca_gpt.launcher import allowed_sources
    import hashlib
    # p1-0.3.2 (2026-12-02): solo los 36 casos RCAEval (12 con EGT y 24 de holdout). Los 29 casos propios se
    # recolectan de nuevo (AUDITORIA_PRECONGELAMIENTO, sección 3). La campaña queda bloqueada hasta la orden
    # explícita del usuario; habilitada el 2026-12-02 (PREREGISTRO_P032_RCAEVAL.md).
    expected = [hashlib.sha256((ROOT.parent / ("fixtures_rcaeval/case-%04d" % n) / "offline_case.json").read_bytes()).hexdigest()
                for n in range(1, 37)]
    # 2026-12-05: se añaden los 29 casos propios recolectados de nuevo (fixtures_propios_v4).
    propios = [hashlib.sha256((ROOT.parent / ("fixtures_propios_v4/case-%04d" % n) / "manifest.json").read_bytes()).hexdigest()
               for n in range(2001, 2030)]
    locked = {r["source_manifest_sha256"] for name in ("campaign_rcaeval_holdout_luna", "campaign_egt12_luna")
              for r in read_json(ROOT / name / "cases.lock.json").values()}
    assert set(expected) == locked
    expected += propios
    # p1-0.4.0: campaña habilitada el 2026-12-04 por orden del usuario en el holdout (docs/PREREGISTRO_P040.md).
    for name, scope in (("codex-release-p1.json", "p040_propios29_luna"), ("codex-release.json", "p040_propios29_luna")):
        policy = read_json(ROOT / "config" / name)
        assert policy["campaign_enabled"] is True and policy["approval_scope"] == scope
        assert policy["allowed_source_manifest_sha256s"] == expected
        assert policy["allowed_source_manifest_sha256"] == expected[0]
        assert read_json(ROOT / "config/release" / name.replace(".json", ".luna.json")) == policy
    assert allowed_sources({"allowed_source_manifest_sha256": "a"}) == ["a"]  # política histórica de un solo caso
    assert allowed_sources({"allowed_source_manifest_sha256": "a", "allowed_source_manifest_sha256s": ["a", "b"]}) == ["a", "b"]
