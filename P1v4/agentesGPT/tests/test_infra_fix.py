"""Criterios de aceptación de p1-0.3.2 (docs/PREREGISTRO_ARREGLO_INFRA.md).

Ninguno depende de resultados diagnósticos. Por defecto se recorre una muestra de casos de cada dataset; con
RCA_FULL_REACHABILITY=1 se recorren todos los casos disponibles (criterio de aceptación completo).
"""

import json
import os

import pytest

from rca_gpt.case import load_case_snapshot
from rca_gpt.io import ROOT, canonical
from rca_gpt.legacy import canonical as legacy_canonical
from rca_gpt.offline import make_backend, trace_calls
from rca_gpt.p1 import runner
from rca_gpt.p1.pool import build_pool
from rca_gpt.p1.prepare import load_prepared_p1, prepare_p1
from rca_gpt.p1.prompts import SPECIALISTS, source_collected
from rca_gpt.tools import B1ToolSession, ToolDenied
from test_p1_launch import ScriptedCodex, good_behaviors, harness, p1  # noqa: F401  (fixtures)

RCAEVAL = ROOT.parent / "fixtures_rcaeval"
OWN = ROOT.parent / "fixtures_reales"
FULL = os.environ.get("RCA_FULL_REACHABILITY") == "1"
LIMIT = 12000


def cases(folder, sample):
    if not folder.is_dir():
        return []
    names = sorted(p.name for p in folder.iterdir() if p.is_dir() and p.name.startswith("case-"))
    return names if FULL else [n for n in sample if n in names]


def pages(backend, name, arguments):
    """Recorre todos los cursores de una consulta y comprueba tamaño, unicidad y continuidad."""
    records, cursor, ids = [], 0, set()
    while True:
        args = dict(arguments, **({"cursor": cursor} if cursor else {}))
        result = backend.execute(name, args, 20)
        size = len(legacy_canonical({"evidence": [{"id": e.id, "data": None} for e in result.evidence],
                                     "data": result.data}))
        assert size <= LIMIT + 64, (name, arguments, cursor, size)
        page = result.data["page"]
        assert page["cursor"] == cursor and page["returned"] == len(result.data["records"]) > 0
        for record in result.data["records"]:
            assert record["evidence_id"] not in ids, "registro duplicado entre páginas"
            ids.add(record["evidence_id"])
        records += result.data["records"]
        cursor = page["next_cursor"]
        if cursor is None:
            assert len(records) == page["total_records"]
            return records


def backend_for(folder, name):
    path = (folder / name).resolve()
    snapshot = load_case_snapshot(path, case_id=name if name.startswith("case-0") or name.startswith("case-2")
                                  else "case-0001")
    return snapshot, make_backend(snapshot, role="b1", max_result_chars=LIMIT)


@pytest.mark.parametrize("name", cases(RCAEVAL, ["case-0001", "case-0021", "case-0029", "case-0035"]))
def test_rcaeval_every_signal_is_reachable(name):
    snapshot, backend = backend_for(RCAEVAL, name)
    source = backend.source
    traces = pages(backend, "query_traces", {})
    local = {(r["entity"]["name"], r["signal"]["name"]) for r in traces
             if not r.get("relation") or r["relation"]["perspective"] == "client"}
    server = {(r["relation"]["caller"], r["relation"]["callee"], r["signal"]["name"]) for r in traces
              if r.get("relation") and r["relation"]["perspective"] == "server"}
    assert local == set(source.groups)          # D1: todos los grupos, incluidos los spans cliente
    assert server == set(source.edges)          # D1: todas las aristas en perspectiva servidor
    # La misma consulta devuelve los mismos identificadores (recorrido determinista).
    assert [r["evidence_id"] for r in pages(backend, "query_traces", {})] == [r["evidence_id"] for r in traces]
    for entity in snapshot["log_messages"]:
        expected = set(source.query_log_groups(entity))
        for phase in ("PRE", "POST"):
            got = {r["signal"]["name"] for r in pages(backend, "query_logs",
                                                       {"service": entity, "phase": phase, "max_groups": 1000})}
            assert got == expected, (entity, phase)
    for entity, signals in snapshot["metrics"].items():
        got = {r["signal"]["name"] for r in pages(backend, "query_metrics", {"service": entity})}
        assert got == {item["name"] for item in signals.values()}, entity


def online_templates(snapshot, service, key):
    from agent_runtime.online_tools import normalize_message
    window = snapshot["windows"][key]
    return {normalize_message(x["message"]) for x in snapshot["logs"]
            if x["entity"] == service and window["start"] <= x["second"] < window["end"]}


@pytest.mark.parametrize("name", cases(OWN, ["case-dev0001", "case-2001", "case-2015"]))
def test_own_exporter_every_signal_is_reachable(name):
    snapshot, backend = backend_for(OWN, name)
    traces = pages(backend, "query_traces", {})
    got = {(r["data"]["edge"]["source"], r["data"]["edge"]["target"], r["data"]["edge"]["operation"])
           for r in traces if isinstance(r["data"], dict) and "edge" in r["data"]}
    assert got == {(e["source"], e["target"], e["operation"]) for e in snapshot["traces"]["edges"]}
    for service in snapshot["services"]:
        for phase, key in (("PRE", "reference"), ("POST", "analysis")):
            seen = set()
            for record in pages(backend, "query_logs", {"service": service, "phase": phase, "max_groups": 1000}):
                seen |= {g["template"] for g in record["data"].get("groups", [])}
            assert seen == online_templates(snapshot, service, key), (service, phase)
        assert len(pages(backend, "query_metrics", {"service": service})) == 8


@pytest.mark.skipif(not (RCAEVAL / "case-0021").is_dir(), reason="caso RCAEval ausente")
def test_rcaeval_calls_carry_client_and_server_perspectives():
    snapshot, backend = backend_for(RCAEVAL, "case-0021")
    records = pages(backend, "query_traces", {"src": "checkoutservice", "dst": "currencyservice"})
    by = {(r["relation"]["perspective"], r["signal"]["kind"]): r for r in records}
    assert set(by) == {("client", "duration"), ("client", "count"), ("server", "duration"), ("server", "count")}
    client, server = by[("client", "duration")], by[("server", "duration")]
    assert client["entity"]["name"] == "checkoutservice" and server["entity"]["name"] == "currencyservice"
    assert client["signal"]["name"] == "hipstershop.CurrencyService/Convert"
    assert server["signal"]["name"] == "grpc.hipstershop.CurrencyService/Convert"
    # Datos del caso: la espera aparece en el llamador y no dentro del servidor.
    assert client["data"]["analysis"]["p50"] > 10 * server["data"]["analysis"]["p50"]
    assert any("Perspectiva cliente" in c for c in client["caveats"])


def test_trace_pairing_does_not_infer_services_from_names():
    groups = {("a", "hipstershop.X/Do"): 1, ("b", "grpc.hipstershop.X/Do"): 2, ("a", "hipstershop.Y/Go"): 3}
    edges = {("a", "b", "grpc.hipstershop.X/Do"): 4}
    calls, aggregates, unpaired = trace_calls(groups, edges)
    assert calls == [("a", "b", "grpc.hipstershop.X/Do", "hipstershop.X/Do", 4, 1)]
    assert aggregates == [("b", "grpc.hipstershop.X/Do")] and unpaired == [("a", "hipstershop.Y/Go")]


def test_validation_and_cursor_errors_are_visible(prepared):
    with B1ToolSession(prepared) as session:
        service = session.snapshot["services"][0]
        with pytest.raises(ToolDenied) as error:
            session.call("query_logs", {"service": service, "phase": "POST", "term": "error"})
        assert str(error.value).startswith("parameters: ") and "Parámetros válidos" in str(error.value)
        with pytest.raises(ToolDenied) as error:
            session.call("query_traces", {"cursor": 10 ** 6})
        assert "cursor fuera de rango" in str(error.value)
        with pytest.raises(ToolDenied) as error:
            session.call("get_k8s_state", {"service": service, "cursor": 1})
        assert str(error.value).startswith("parameters: ")
    audit = [json.loads(l) for l in (prepared / "private/mcp/tool-audit.jsonl").read_text(encoding="utf-8").splitlines()]
    assert all(e["status"] == "denied" and e["reason"].startswith("parameters: ") for e in audit)


@pytest.mark.skipif(not (RCAEVAL / "case-0013").is_dir(), reason="caso RCAEval ausente")
def test_specialists_without_source_are_detected(case_dir):
    rcaeval = load_case_snapshot(RCAEVAL / "case-0013", case_id="case-0013")
    own = load_case_snapshot(case_dir, case_id="case-0001")
    assert [r for r in SPECIALISTS if not source_collected(rcaeval, r)] == ["k8s"]
    assert all(source_collected(own, r) for r in SPECIALISTS)


@pytest.mark.skipif(not (RCAEVAL / "case-0013").is_dir(), reason="caso RCAEval ausente")
def test_skipped_role_is_not_forced_and_leaves_a_note(workspace):
    prepared = prepare_p1(RCAEVAL / "case-0013", workspace / "p1r", case_id="case-0013")
    outcomes = {role: {"status": "failed", "reason": "prueba"} for role in SPECIALISTS}
    outcomes["k8s"] = {"status": "skipped", "findings": None, "reason": "source_not_collected"}
    summary = build_pool(prepared, outcomes)
    assert summary["skipped_roles"] == ["k8s"] and "k8s" not in summary["forced_roles"]
    root = load_prepared_p1(prepared)[0]
    pool = json.loads((root / "private/p1/pool/pool.json").read_text(encoding="utf-8"))
    notes = [v["value"] for k, v in pool["units"] if k == "finding" and v["role"] == "k8s"]
    assert len(notes) == 1 and "no se recolectó" in notes[0]


def test_full_run_skips_a_role_without_source(harness, monkeypatch):
    p1, policy = harness
    codex = ScriptedCodex(good_behaviors(p1))
    monkeypatch.setattr(runner, "run_process", codex)
    monkeypatch.setattr(runner, "source_collected", lambda snapshot, role: role != "k8s")
    execution = runner.run_p1(p1, allow_model_request=True, policy=policy)
    assert codex.executed == ["metrics", "logs", "traces", "rca"]
    assert execution["skipped_roles"] == ["k8s"] and execution["forced_roles"] == []
    k8s = execution["phases"]["k8s"]
    assert k8s["status"] == "skipped" and k8s["tool_calls"] == 0 and k8s["audit_sha256"] is None
    assert execution["usage_complete"] is True and execution["usage"]["input_tokens"] == 4000


def test_full_run_discards_only_the_invalid_item(harness, monkeypatch):
    p1, policy = harness
    behaviors = good_behaviors(p1)
    original = behaviors["traces"]["output"]

    def with_bad_item(session):
        value = json.loads(original(session))
        value["suspects"].append(dict(value["suspects"][0], evidence_ids=["EV-inexistente"]))
        return canonical(value)
    behaviors["traces"]["output"] = with_bad_item
    monkeypatch.setattr(runner, "run_process", ScriptedCodex(behaviors))
    execution = runner.run_p1(p1, allow_model_request=True, policy=policy)
    assert execution["forced_roles"] == []
    pool = json.loads((p1 / "private/p1/pool/pool.json").read_text(encoding="utf-8"))
    assert pool["roles"]["traces"]["discarded"] == {"suspects": ["cita IDs no recibidos: EV-inexistente"]}
    kept = [v for k, v in pool["units"] if k == "finding" and v["role"] == "traces" and v["section"] == "suspects"]
    assert len(kept) == 1


@pytest.mark.parametrize("make", ["b1", "p1"])
def test_transient_reconnect_notice_is_not_fatal_but_other_errors_are(make):
    # D7: Codex avisa "Reconnecting... n/5" y reintenta solo; antes el lanzador lo trataba como fatal.
    from rca_gpt.events import CodexEvents
    from rca_gpt.p1.runner import RoleEvents
    parser = CodexEvents("gpt-6-luna") if make == "b1" else RoleEvents("gpt-6-luna", "metrics")
    feed = lambda **e: parser.feed(json.dumps(e))
    feed(type="thread.started", thread_id="t")
    feed(type="turn.started")
    feed(type="error", message="Reconnecting... 2/5 (We’re currently experiencing high demand, which may cause temporary errors.)")
    feed(type="error", message="Reconnecting... 3/5 (workspace routing discovery failed)")
    feed(type="turn.completed", usage={"input_tokens": 10, "cached_input_tokens": 0, "output_tokens": 1})
    assert parser.finish()["transient_reconnects"] == 2
    other = CodexEvents("gpt-6-luna") if make == "b1" else RoleEvents("gpt-6-luna", "metrics")
    other.feed(json.dumps({"type": "thread.started", "thread_id": "t"}))
    with pytest.raises(ValueError, match="error"):
        other.feed(json.dumps({"type": "error", "message": "stream disconnected: fatal"}))
    with pytest.raises(ValueError, match="error"):
        other.feed(json.dumps({"type": "turn.failed"}))


def test_session_metrics_count_truncated_exec_outputs(workspace):
    # D8: medición del recorte de code_mode a partir del registro de sesión de Codex.
    from rca_gpt.codex_session import record_session
    thread = "01a232b5-4a83-7030-80e1-072ddc8f9f71"
    sessions = workspace / "sessions/2026/12/01"
    sessions.mkdir(parents=True)
    def output(text):
        return json.dumps({"type": "response_item", "payload": {"type": "custom_tool_call_output",
                           "output": [{"type": "input_text", "text": text}]}})
    (sessions / ("rollout-2026-12-01T12-44-32-%s.jsonl" % thread)).write_text("\n".join([
        output("Script completed\nOutput:\n{}"),
        output("Script completed\nWarning: truncated output (original token count: 54191)\nA…44191 tokens truncated…B"),
    ]) + "\n", encoding="utf-8")
    stage = workspace / "stage"
    stage.mkdir()
    metrics = record_session(stage, thread, root=workspace / "sessions")
    assert metrics["status"] == "measured" and metrics["exec_outputs"] == 2
    assert metrics["exec_outputs_truncated"] == 1 and metrics["tokens_omitted"] == 44191
    assert (stage / "codex-session.jsonl").exists()
    assert record_session(workspace / "otro" if (workspace / "otro").mkdir() is None else None, "ffff0000-1111",
                          root=workspace / "sessions")["status"] == "not_found"
