from copy import deepcopy
import json
import sys

import pytest
from jsonschema import ValidationError
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from rca_gpt.case import B1_TOOLS, B1Config, load_prepared, prepare_case, project_snapshot, sanitize
from rca_gpt.cli import smoke
from rca_gpt.codex_plan import integration_plan
from rca_gpt.finalize import finalize, normalize_interpretations, validate_result
from rca_gpt.io import ROOT, canonical, parse_json, read_json, scoped_file, write_new
from rca_gpt.legacy import OnlineCaseSource
from rca_gpt.tools import B1ToolSession, ToolDenied


def submission(service, eid):
    return {"status": "diagnosed", "ranking": [{"service": service, "failure_type": "unknown",
             "evidence_ids": [eid], "confidence": 0.2,
             "causal_explanation": "Hipótesis guionada de cableado, no resultado científico."}],
             "evidence_interpretations": [{"evidence_id": eid, "inference_level": "inferred",
                 "diagnostic_function": ["context"], "suspected_fault": "unknown"}],
             "limitations": ["Resultado guionado sin modelo."]}


def test_projection_removes_experimental_metadata(prepared):
    _, _, snapshot, receipt = load_prepared(prepared)
    public = "\n".join(p.read_text(encoding="utf-8") for p in (prepared / "agent").iterdir())
    assert "t_inject" not in canonical(snapshot)
    assert "t_inject" not in public and "OneDrive" not in public
    assert "ventana_limpia" not in public and "source_manifest" not in public
    assert "C:\\Users" not in canonical(snapshot)
    assert receipt["isolation_status"] == "not_verified"
    assert snapshot["case_id"] == "case-0001"
    assert snapshot["kubernetes"]["snapshot_time"] > snapshot["windows"]["analysis"]["end"]


@pytest.mark.parametrize("value", [
    {"ground_truth": "hidden"}, {"nested": {"t_inject": 1}},
    {"message": "NetworkChaos targeting service"},
    {"message": "chaos-mesh.org/experiment"},
])
def test_rejects_control_information(value):
    with pytest.raises(ValueError):
        sanitize(value)


def test_projection_drops_injection_events_and_keeps_real_ones(case_dir):
    snapshot = OnlineCaseSource(case_dir, case_id="case-0001", dataset="online-boutique").snapshot()
    real = {"object_kind": "Pod", "object_name": "x-1", "service": "x", "reason": "Killing", "types": ["Normal"],
            "count": 1, "first": 1, "last": 1, "messages_sample": ["Stopping container"]}
    injected = [{"object_kind": kind, "object_name": "x-1", "service": "x", "reason": "Updated", "types": ["Normal"],
                 "count": 1, "first": 1, "last": 1, "messages_sample": ["Successfully update resource"]}
                for kind in ("PodNetworkChaos", "NetworkChaos", "StressChaos")]
    snapshot["kubernetes"]["events_grouped"] = [real] + injected
    events = project_snapshot(snapshot)["kubernetes"]["events_grouped"]
    assert events == [real]
    assert "Chaos" not in canonical(project_snapshot(snapshot))


def test_sanitize_rejects_prefixed_injection_kinds():
    # PodNetworkChaos pasaba la guardia antigua: \bNetworkChaos\b no coincide sin límite de palabra.
    with pytest.raises(ValueError):
        sanitize({"object_kind": "PodNetworkChaos"})


def test_preserves_real_failure_observations():
    assert sanitize({"reason": "OOMKilled", "exit_code": 137}) == {"reason": "OOMKilled", "exit_code": 137}
    assert sanitize({"message": "CrashLoopBackOff"})["message"] == "CrashLoopBackOff"


def test_case_integrity_and_no_overwrite(prepared, case_dir, workspace):
    with pytest.raises(FileExistsError):
        prepare_case(case_dir, prepared, case_id="case-0001")
    copied = workspace / "source"
    import shutil
    shutil.copytree(case_dir, copied)
    with (copied / "metrics.json").open("a", encoding="utf-8") as stream:
        stream.write(" ")
    with pytest.raises(ValueError, match="SHA256"):
        prepare_case(copied, workspace / "bad", case_id="case-0002")
    assert not (workspace / "bad").exists()


@pytest.mark.parametrize("field", ["private/snapshot.json", "agent/prompt.md"])
def test_prepared_tampering_rejected(prepared, field):
    with (prepared / field).open("a", encoding="utf-8") as stream:
        stream.write(" ")
    with pytest.raises(ValueError, match="alterado"):
        B1ToolSession(prepared)


def test_tools_sources_and_denials(prepared):
    with B1ToolSession(prepared) as session:
        assert tuple(spec["name"] for spec in session.specifications) == B1_TOOLS
        service = session.call("list_services", {})["services"][0]
        assert not session.call("get_topology", {})["citable_ids"]
        for name, args, source in (
            ("query_metrics", {"service": service, "metrics": ["cpu_cores"]}, "metrics"),
            ("query_logs", {"service": service, "phase": "POST"}, "logs"),
            ("query_traces", {"dst": service}, "traces"),
            ("get_k8s_state", {"service": service}, "kubernetes"),
            ("resolve_ip", {"ip": "127.0.0.1"}, "kubernetes"),
        ):
            result = session.call(name, args)
            assert result["citable_ids"]
            assert all(r["source"] == source for r in result["records"])
        for name, args in (
            ("read_file", {"path": "../../ground_truth.json"}),
            ("query_logs", {"service": service, "phase": "POST", "role": "b1"}),
            ("query_metrics", {"service": "inventado"}),
            ("query_metrics", {"service": service, "case_id": "case-0002"}),
            ("query_metrics", {"service": service, "start": 0}),
        ):
            with pytest.raises(ToolDenied):
                session.call(name, args)
    audit = [json.loads(line) for line in (prepared / "private/mcp/tool-audit.jsonl").read_text(encoding="utf-8").splitlines()]
    assert sum(e["status"] == "denied" for e in audit) == 5
    with pytest.raises(FileExistsError):
        B1ToolSession(prepared)


def test_hard_call_and_time_limits(prepare):
    root = prepare(max_tool_calls=1)
    now = [0]
    with B1ToolSession(root, clock=lambda: now[0]) as session:
        session.call("list_services", {})
        with pytest.raises(ToolDenied, match="Presupuesto"):
            session.call("get_topology", {})
    root = prepare("timeout")
    with B1ToolSession(root, clock=lambda: now[0]) as session:
        now[0] = B1Config().case_timeout_seconds + 1
        with pytest.raises(ToolDenied, match="Tiempo"):
            session.call("list_services", {})


def test_finalization_preserves_verified_provenance_and_values(prepared):
    with B1ToolSession(prepared) as session:
        service = session.snapshot["services"][0]
        result = session.call("query_metrics", {"service": service, "metrics": ["cpu_cores"]})
        eid = result["citable_ids"][0]
        record = result["records"][0]
    diagnosis_path = prepared / "private/submission.json"
    write_new(diagnosis_path, submission(service, eid))
    execution = finalize(prepared, diagnosis_path)
    package = read_json(prepared / "artifacts/evidence-package.json")
    evidence = package["evidences"][0]
    assert evidence["provenance"] == record["provenance"]
    assert evidence["comparisons"] == record["comparisons"]
    assert json.loads(evidence["observation"]["summary"])["data"] == record["data"]
    assert len(package["signal_availability"]) == 40
    assert execution["model_verified"] is None and execution["usage"] is None
    assert (prepared / "artifacts/completed.json").exists()
    with pytest.raises(ValueError, match="Ya existen"):
        finalize(prepared, diagnosis_path)


def test_normalize_drops_only_uncited_interpretations():
    diagnosis = submission("a", "EV-1")
    diagnosis["evidence_interpretations"].append({**diagnosis["evidence_interpretations"][0], "evidence_id": "EV-2"})
    normalized, dropped = normalize_interpretations(diagnosis)
    assert dropped == ["EV-2"]
    assert [i["evidence_id"] for i in normalized["evidence_interpretations"]] == ["EV-1"]
    assert normalized["ranking"] == diagnosis["ranking"] and len(diagnosis["evidence_interpretations"]) == 2
    same, none = normalize_interpretations(submission("a", "EV-1"))
    assert none == [] and same["evidence_interpretations"][0]["evidence_id"] == "EV-1"


def test_normalize_does_not_repair_missing_interpretations_or_duplicates(prepared):
    _, _, snapshot, _ = load_prepared(prepared)
    service = snapshot["services"][0]
    missing = submission(service, "EV-1")
    missing["evidence_interpretations"] = []
    duplicated = submission(service, "EV-1")
    duplicated["evidence_interpretations"] *= 2
    for diagnosis in (missing, duplicated):
        normalized, dropped = normalize_interpretations(diagnosis)
        assert dropped == []
        with pytest.raises(ValueError, match="Interpretaciones"):
            validate_result(normalized, snapshot, {"EV-1": {}})


def test_validate_result_stays_strict_but_finalize_normalizes(prepared):
    with B1ToolSession(prepared) as session:
        service = session.snapshot["services"][0]
        cited = session.call("query_metrics", {"service": service, "metrics": ["cpu_cores"]})["citable_ids"][0]
        extra = session.call("query_logs", {"service": service, "phase": "POST"})["citable_ids"][0]
    diagnosis = submission(service, cited)
    diagnosis["evidence_interpretations"].append({**diagnosis["evidence_interpretations"][0], "evidence_id": extra})
    _, _, snapshot, _ = load_prepared(prepared)
    with pytest.raises(ValueError, match="Interpretaciones"):
        validate_result(diagnosis, snapshot, {cited: {}, extra: {}})
    path = prepared / "private/submission.json"
    write_new(path, diagnosis)
    execution = finalize(prepared, path)
    assert execution["interpretations_dropped"] == [extra]
    saved = read_json(prepared / "artifacts/diagnosis.json")
    assert [i["evidence_id"] for i in saved["evidence_interpretations"]] == [cited]
    assert len(read_json(prepared / "artifacts/evidence-package.json")["evidences"]) == 1 and execution["selected_evidences"] == 1


def test_rejects_fabricated_citations_and_provenance(prepared):
    _, _, snapshot, _ = load_prepared(prepared)
    diagnosis = submission(snapshot["services"][0], "EV-inventado")
    with pytest.raises(ValueError, match="no entregada"):
        validate_result(diagnosis, snapshot, {})
    diagnosis["ranking"][0]["provenance"] = {"case_id": "case-9999"}
    with pytest.raises(ValidationError):
        validate_result(diagnosis, snapshot, {})


def test_cross_session_and_context_citations_rejected(prepare):
    first = prepare("first")
    second = prepare("second")
    with B1ToolSession(first) as session:
        service = session.snapshot["services"][0]
        eid = session.call("query_metrics", {"service": service, "metrics": ["cpu_cores"]})["citable_ids"][0]
    with B1ToolSession(second) as session:
        session.call("list_services", {})
        session.call("get_topology", {})
    path = second / "private/submission.json"
    write_new(path, submission(service, eid))
    with pytest.raises(ValueError, match="no entregada"):
        finalize(second, path)
    assert not (second / "artifacts/completed.json").exists()


def test_abstention_is_supported_but_must_be_explained(prepared):
    _, _, snapshot, _ = load_prepared(prepared)
    diagnosis = {"status": "abstained", "ranking": [], "evidence_interpretations": [], "limitations": []}
    with pytest.raises(ValueError, match="abstención"):
        validate_result(diagnosis, snapshot, {})
    diagnosis["limitations"] = ["No hay evidencia causal suficiente"]
    assert validate_result(diagnosis, snapshot, {})["evidences"] == []


def test_no_live_execution_before_isolation(prepared):
    plan = integration_plan(prepared)
    assert plan["launch_enabled"] is False and len(plan["blocking_checks"]) == 4
    assert plan["mcp"]["enabled_tools"] == list(B1_TOOLS)
    assert plan["mcp"]["args"][1] == str(ROOT / "bootstrap.py")


def test_smoke_is_marked_as_non_diagnostic(case_dir, workspace):
    execution = smoke(case_dir, workspace / "smoke")
    assert execution["tool_calls"] == 7
    assert execution["diagnostic_quality_evaluated"] is False
    assert execution["execution_kind"] == "offline_wiring_test"


@pytest.mark.parametrize("raw", ['{"a":1,"a":2}', '{"a":NaN}'])
def test_strict_json(raw):
    with pytest.raises(ValueError):
        parse_json(raw)


def test_private_file_reference_cannot_escape(prepared):
    with pytest.raises(ValueError):
        scoped_file(prepared, "../secret")
    with pytest.raises(ValueError):
        scoped_file(prepared, ROOT / "README.md")


def test_mcp_stdio_end_to_end(prepared, offline):
    async def scenario():
        parameters = StdioServerParameters(command=sys.executable,
            args=["-B", str(ROOT / "bootstrap.py"), "serve", str(prepared)],
            env={"PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1"})
        async with stdio_client(parameters) as (reader, writer):
            async with ClientSession(reader, writer) as client:
                initialized = await client.initialize()
                assert initialized.serverInfo.name == "tesis-b1"
                tools = await client.list_tools()
                assert tuple(t.name for t in tools.tools) == B1_TOOLS
                result = await client.call_tool("list_services", {})
                assert not result.isError
                service = json.loads(result.content[0].text)["services"][0]
                result = await client.call_tool("query_metrics", {"service": service, "metrics": ["cpu_cores"]})
                assert json.loads(result.content[0].text)["citable_ids"]
                result = await client.call_tool("query_logs", {"service": service, "phase": "POST", "path": "../secret"})
                assert result.isError and "secret" not in result.content[0].text
    offline.run_until_complete(scenario())
