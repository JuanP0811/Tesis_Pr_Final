"""Etapas 2 y 3 de P1: preparación, sesiones por rol, pool, lectura paginada y finalización. Sin modelo."""

import io
import json

import pytest
from jsonschema import Draft202012Validator

from rca_gpt.case import B1Config, prepare_case
from rca_gpt.io import ROOT, canonical, parse_json, read_json, scoped_file
from rca_gpt.p1.finalize import finalize_p1
from rca_gpt.p1.pool import FindingsPager, build_pool, validate_findings
from rca_gpt.p1.prepare import P1Config, load_prepared_p1, prepare_p1
from rca_gpt.p1.prompts import ROLES, SPECIALISTS, role_tools
from rca_gpt.p1.server import serve_stream
from rca_gpt.p1.session import RoleToolSession
from rca_gpt.tools import ToolDenied

QUERIES = {
    "metrics": ("query_metrics", lambda s: {"service": s, "metrics": ["cpu_cores"]}),
    "logs": ("query_logs", lambda s: {"service": s, "phase": "POST"}),
    "traces": ("query_traces", lambda s: {"dst": s}),
    "k8s": ("get_k8s_state", lambda s: {"service": s}),
}


@pytest.fixture
def p1(workspace, case_dir):
    return prepare_p1(case_dir, workspace / "p1", case_id="case-0001")


def observe(prepared, role):
    """Corre una sesión de especialista hasta obtener registros; devuelve (servicio, ids entregados)."""
    tool, arguments = QUERIES[role]
    with RoleToolSession(prepared, role) as session:
        for service in session.snapshot["services"]:
            ids = session.call(tool, arguments(service))["citable_ids"]
            if ids:
                return service, ids
    raise AssertionError("El caso de prueba no entregó registros para " + role)


def findings_for(service, ids, note="Hallazgo de prueba"):
    return {"observations": [{"service": service, "signal": "s", "direction": "increase",
                              "statement": note, "evidence_ids": ids[:1]}],
            "suspects": [{"service": service, "signal_origin": "own", "related_service": None, "failure_type": "unknown",
                          "rationale": "r", "evidence_ids": ids[:1]}],
            "missing_signals": ["Sin otras fuentes"]}


def seal_pool(prepared, failed=()):
    outcomes, seen = {}, {}
    for role in SPECIALISTS:
        service, ids = observe(prepared, role)
        seen[role] = (service, ids)
        if role in failed:
            outcomes[role] = {"status": "failed", "reason": "caida_del_cli"}
        else:
            outcomes[role] = {"status": "completed", "findings": findings_for(service, ids)}
    return build_pool(prepared, outcomes), seen


def read_all(session):
    records, findings, cursor = {}, [], 0
    while cursor is not None:
        response = session.call("read_findings", {"cursor": cursor})
        findings += response["findings"]
        records.update({r["evidence_id"]: r for r in response["records"]})
        cursor = response["next_cursor"]
    return findings, records


# ---------- Etapa 2: preparación y sesiones ----------

def test_prepare_layout_and_isolation_of_role_directories(p1):
    root, config, snapshot, receipt = load_prepared_p1(p1)
    assert receipt["method"] == "p1" and isinstance(config, P1Config)
    assert config.max_tool_calls == 500 and config.case_timeout_seconds == 1800
    for role in ROLES:
        files = {p.name for p in (root / "agents" / role).iterdir()}
        expected = {"context.json", "prompt.md", ".rca-boundary"}
        expected |= {"diagnosis.schema.json", "evidence-package.schema.json"} if role == "rca" else {"findings.schema.json"}
        assert files == expected, role
        assert receipt["role_tools"][role] == list(role_tools(role))
    public = "\n".join(p.read_text(encoding="utf-8") for r in ROLES for p in (root / "agents" / r).iterdir())
    assert "t_inject" not in public and "ground_truth" not in public and "OneDrive" not in public
    assert "source_manifest" not in public and "C:\\Users" not in public
    schema = read_json(root / "agents/metrics/findings.schema.json")
    assert schema["properties"]["suspects"]["items"]["properties"]["service"]["enum"] == snapshot["services"]


def test_prepare_is_one_shot_and_tamper_evident(p1, case_dir, workspace):
    with pytest.raises(FileExistsError):
        prepare_p1(case_dir, p1, case_id="case-0001")
    for field in ("private/snapshot.json", "agents/logs/prompt.md", "agents/rca/diagnosis.schema.json"):
        copy = workspace / ("tamper-" + field.replace("/", "-"))
        import shutil
        shutil.copytree(p1, copy)
        with (copy / field).open("a", encoding="utf-8") as stream:
            stream.write(" ")
        with pytest.raises(ValueError, match="alterado"):
            load_prepared_p1(copy)


def test_b1_receipt_is_not_accepted_as_p1(workspace, case_dir):
    b1 = prepare_case(case_dir, workspace / "b1", case_id="case-0001")
    with pytest.raises(ValueError, match="incompatible"):
        load_prepared_p1(b1)


def test_each_role_exposes_exactly_its_tools(p1):
    for role in SPECIALISTS:
        with RoleToolSession(p1, role) as session:
            assert tuple(spec["name"] for spec in session.specifications) == role_tools(role)


@pytest.mark.parametrize("role", SPECIALISTS)
def test_tools_of_other_roles_are_denied_and_audited(p1, role):
    own = QUERIES[role][0]
    foreign = [QUERIES[r] for r in SPECIALISTS if r != role and QUERIES[r][0] not in role_tools(role)]
    with RoleToolSession(p1, role) as session:
        service = session.snapshot["services"][0]
        for tool, arguments in foreign:
            with pytest.raises(ToolDenied, match="fuera de las capacidades"):
                session.call(tool, arguments(service))
        with pytest.raises(ToolDenied):
            session.call("read_findings", {})
        assert own in role_tools(role)
    events = [parse_json(line) for line in scoped_file(p1, "private/p1/%s/mcp/tool-audit.jsonl" % role)
              .read_text(encoding="utf-8").splitlines()]
    assert events and all(e["role"] == role and e["status"] == "denied" for e in events)


def test_resolve_ip_only_for_logs_and_k8s(p1):
    for role in ("metrics", "traces"):
        with RoleToolSession(p1, role) as session:
            with pytest.raises(ToolDenied):
                session.call("resolve_ip", {"ip": "127.0.0.1"})
    for role in ("logs", "k8s"):
        with RoleToolSession(p1, role) as session:
            session.call("resolve_ip", {"ip": "127.0.0.1"})


def test_call_budget_and_timeout_are_per_role_session(workspace, case_dir):
    root = prepare_p1(case_dir, workspace / "small", case_id="case-0001", config=P1Config(max_tool_calls=2))
    with RoleToolSession(root, "metrics") as session:
        session.call("list_services", {})
        session.call("get_topology", {})
        with pytest.raises(ToolDenied, match="Presupuesto"):
            session.call("list_services", {})
    ticks = iter([0, 5000])  # arranque de la sesión y primera comprobación de plazo
    root = prepare_p1(case_dir, workspace / "slow", case_id="case-0001")
    with RoleToolSession(root, "traces", clock=lambda: next(ticks)) as session:
        with pytest.raises(ToolDenied, match="Tiempo"):
            session.call("list_services", {})


def test_specialist_citations_are_private_to_each_session(p1):
    _, metrics_ids = observe(p1, "metrics")
    _, k8s_ids = observe(p1, "k8s")
    assert not set(metrics_ids) & set(k8s_ids)
    metrics_audit = scoped_file(p1, "private/p1/metrics/mcp/tool-audit.jsonl").read_text(encoding="utf-8")
    assert all(eid not in metrics_audit for eid in k8s_ids)


def test_session_audit_file_is_single_use(p1):
    observe(p1, "metrics")
    with pytest.raises(FileExistsError):
        RoleToolSession(p1, "metrics")


# ---------- Etapa 3: hallazgos, pool y read_findings ----------

def test_findings_validation_is_strict(p1):
    _, _, snapshot, _ = load_prepared_p1(p1)
    service = snapshot["services"][0]
    good = findings_for(service, ["EV-1"])
    assert validate_findings(good, snapshot["services"], {"EV-1"}) == good
    with pytest.raises(ValueError, match="no recibidos"):
        validate_findings(good, snapshot["services"], set())
    with pytest.raises(ValueError, match="esquema"):
        validate_findings(findings_for("servicio-inventado", ["EV-1"]), snapshot["services"], {"EV-1"})
    with pytest.raises(ValueError, match="esquema"):
        validate_findings({**good, "ranking": []}, snapshot["services"], {"EV-1"})
    with pytest.raises(ValueError):
        validate_findings(findings_for(service, ["EV-1"], note="NetworkChaos en curso"), snapshot["services"], {"EV-1"})


def test_findings_text_bound_accepts_realistic_length_and_rejects_runaway(p1):
    _, _, snapshot, _ = load_prepared_p1(p1)
    service = snapshot["services"][0]
    long_ok = findings_for(service, ["EV-1"], note="x" * 1500)  # el primer piloto produjo textos de hasta ~500
    assert validate_findings(long_ok, snapshot["services"], {"EV-1"}) == long_ok
    with pytest.raises(ValueError, match="esquema"):
        validate_findings(findings_for(service, ["EV-1"], note="x" * 2001), snapshot["services"], {"EV-1"})


def test_findings_page_size_is_a_p1_setting_not_a_tool_limit(workspace, case_dir):
    with pytest.raises(ValueError, match="findings_page_chars"):
        P1Config(findings_page_chars=1600)  # menor que max_result_chars
    assert P1Config().findings_page_chars > P1Config().max_result_chars == B1Config().max_result_chars


def test_pool_order_origin_and_seal(p1):
    summary, seen = seal_pool(p1)
    assert summary["forced_roles"] == []
    root, _, _, receipt = load_prepared_p1(p1)
    pool = read_json(root / "private/p1/pool/pool.json")
    kinds = [(kind, value.get("role") if kind == "finding" else None) for kind, value in pool["units"]]
    findings_roles = [role for kind, role in kinds if kind == "finding"]
    assert findings_roles == sorted(findings_roles, key=SPECIALISTS.index)  # orden fijo de especialistas
    assert all(value["origin"] == "specialist_model_output_untrusted"
               for kind, value in pool["units"] if kind == "finding")
    record_ids = [value["evidence_id"] for kind, value in pool["units"] if kind == "record"]
    assert len(record_ids) == len(set(record_ids))
    for role, (_, ids) in seen.items():
        assert set(ids) <= set(record_ids)
    with pytest.raises(ValueError, match="ya fue sellado"):
        build_pool(p1, {role: {"status": "failed"} for role in SPECIALISTS})


def test_failed_or_invalid_specialist_is_forced_not_dropped(p1):
    # p1-0.3.2 (A2): una sesión fallida o una entrega sin estructura fuerza el rol; los elementos que citan IDs no
    # recibidos se descartan uno a uno y el resto de la entrega se conserva.
    outcomes, seen = {}, {}
    for role in SPECIALISTS:
        seen[role] = service, ids = observe(p1, role)
        outcomes[role] = {"status": "completed", "findings": findings_for(service, ids)}
    outcomes["logs"] = {"status": "failed", "reason": "mcp_close_failure"}
    outcomes["k8s"] = {"status": "completed", "findings": {"observations": []}}
    service, ids = seen["traces"]
    mixed = findings_for(service, ids)
    mixed["suspects"].append(dict(mixed["suspects"][0], evidence_ids=["EV-inexistente"]))
    outcomes["traces"] = {"status": "completed", "findings": mixed}
    summary = build_pool(p1, outcomes)
    assert summary["forced_roles"] == ["logs", "k8s"]
    assert summary["roles"]["logs"]["reason"] == "mcp_close_failure"
    assert summary["roles"]["k8s"]["reason"].startswith("findings_invalid")
    assert summary["roles"]["traces"]["forced"] is False
    assert list(summary["roles"]["traces"]["discarded"]) == ["suspects"]
    assert summary["roles"]["traces"]["discarded"]["suspects"][0].startswith("cita IDs no recibidos")
    root, _, _, _ = load_prepared_p1(p1)
    pool = read_json(root / "private/p1/pool/pool.json")
    notes = [v for k, v in pool["units"] if k == "finding" and v["origin"] == "controller_note"]
    assert {n["role"] for n in notes} == {"logs", "k8s", "traces"}
    kept = [v["value"] for k, v in pool["units"] if k == "finding" and v["role"] == "traces" and v["section"] == "suspects"]
    assert kept == findings_for(service, ids)["suspects"]
    # Variante B: un rol forzado no cita nada, así que no aporta registros crudos al pool.
    assert summary["roles"]["logs"]["delivered_records"] > 0 and summary["roles"]["logs"]["pool_records"] == 0
    assert summary["roles"]["logs"]["finding_units"] == 0


def test_pool_keeps_only_records_cited_by_validated_findings(p1):
    tool, arguments = QUERIES["metrics"]
    outcomes, extra = {}, set()
    for role in SPECIALISTS:
        if role != "metrics":
            service, ids = observe(p1, role)
            outcomes[role] = {"status": "completed", "findings": findings_for(service, ids)}
    with RoleToolSession(p1, "metrics") as session:     # el especialista recibe más registros de los que cita
        collected = []
        for service in session.snapshot["services"]:
            for eid in session.call(tool, arguments(service))["citable_ids"]:
                if eid not in collected:
                    collected.append(eid)
        cited_service = session.snapshot["services"][0]
    assert len(collected) > 1
    outcomes["metrics"] = {"status": "completed", "findings": findings_for(cited_service, collected)}
    summary = build_pool(p1, outcomes)
    root, _, _, _ = load_prepared_p1(p1)
    pool = read_json(root / "private/p1/pool/pool.json")
    in_pool = {value["evidence_id"] for kind, value in pool["units"] if kind == "record"}
    assert collected[0] in in_pool and not set(collected[1:]) & in_pool     # solo lo citado entra
    assert summary["roles"]["metrics"]["delivered_records"] == len(collected)
    assert summary["roles"]["metrics"]["pool_records"] == 1                 # lo no citado queda en la auditoría


def test_rca_requires_sealed_pool_and_detects_tampering(p1, workspace):
    with pytest.raises(ValueError, match="no está sellado"):
        RoleToolSession(p1, "rca")
    seal_pool(p1)
    with (p1 / "private/p1/pool/pool.json").open("a", encoding="utf-8") as stream:
        stream.write(" ")
    with pytest.raises(ValueError, match="alterado"):
        RoleToolSession(p1, "rca")


def test_read_findings_delivers_everything_and_only_records_are_citable(p1):
    summary, _ = seal_pool(p1)
    with RoleToolSession(p1, "rca") as session:
        assert tuple(spec["name"] for spec in session.specifications) == role_tools("rca")
        context = session.call("list_services", {})
        assert context["citable_ids"] == [] and session.call("get_topology", {})["citable_ids"] == []
        findings, records = read_all(session)
        total_records = sum(r["pool_records"] for r in summary["roles"].values())
        total_findings = sum(r["finding_units"] for r in summary["roles"].values())
        assert len(records) == total_records and len(findings) == total_findings
        first = session.call("read_findings", {"cursor": 0})  # C3: repetir un cursor devuelve la misma página
        assert first == session.call("read_findings", {"cursor": 0}) and (first["records"] or first["findings"])
        assert {r["evidence_id"] for r in first["records"]} <= set(records)
        assert set(session.records) == set(records)
        for bad in ({"cursor": -1}, {"cursor": 10 ** 6}, {"cursor": "0"}, {"cursor": True}, {"pagina": 1}):
            with pytest.raises(ToolDenied):
                session.call("read_findings", bad)
        with pytest.raises(ToolDenied):
            session.call("query_metrics", {"service": session.snapshot["services"][0], "metrics": ["cpu_cores"]})


def test_pager_pages_are_bounded_ordered_and_never_truncate():
    def record(i, size=1):
        return ("record", {"evidence_id": "EV-%d" % i, "data": "x" * size})
    units = [("finding", {"role": "metrics", "section": "observations", "value": {"statement": "a"}})]
    units += [record(i, 200) for i in range(30)]
    pager = FindingsPager(units, 1600)
    seen, cursor, pages = [], 0, 0
    while cursor is not None:
        response = pager.read({"cursor": cursor})
        assert len(canonical(response)) <= 1600
        seen += [r["evidence_id"] for r in response["records"]]
        assert response["next_cursor"] is None or response["next_cursor"] > cursor
        cursor, pages = response["next_cursor"], pages + 1
    assert seen == ["EV-%d" % i for i in range(30)] and pages > 1
    # Un registro mayor que la página no se trunca: o cabe en envoltura mínima o se rechaza.
    big = FindingsPager([record(1, 1300)], 1600)
    assert big.read({})["records"][0]["data"] == "x" * 1300
    with pytest.raises(ValueError, match="excede"):
        FindingsPager([record(1, 1700)], 1600).read({})


def test_pager_does_not_skip_a_unit_that_did_not_fit():
    units = [("record", {"evidence_id": "EV-%d" % i, "data": "y" * 700}) for i in range(3)]
    pager = FindingsPager(units, 1600)
    first = pager.read({"cursor": 0})
    assert [r["evidence_id"] for r in first["records"]] == ["EV-0", "EV-1"] and first["next_cursor"] == 2
    second = pager.read({"cursor": first["next_cursor"]})
    assert [r["evidence_id"] for r in second["records"]] == ["EV-2"] and second["next_cursor"] is None


def test_pager_repeats_a_page_when_the_cursor_is_repeated():
    # C3 (AUDITORIA_PRECONGELAMIENTO): la página depende solo del cursor, como en las herramientas de B1.
    units = [("finding", {"role": "logs", "section": "suspects", "value": {"service": "s"}})]
    units += [("record", {"evidence_id": "EV-%d" % i, "data": "z" * 300}) for i in range(12)]
    pager = FindingsPager(units, 1600)
    first = pager.read({})
    second = pager.read({"cursor": first["next_cursor"]})
    assert pager.read({"cursor": 0}) == first and pager.read({}) == first
    assert pager.read({"cursor": first["next_cursor"]}) == second and second["records"]


def diagnosis_citing(service, eid):
    return {"source_assessment": [{"role": "metrics", "service": service, "verdict": "accepted", "reason": "Guionado."}],
            "status": "diagnosed", "ranking": [{"service": service, "failure_type": "unknown", "evidence_ids": [eid],
            "confidence": 0.2, "causal_explanation": "Hipótesis guionada de cableado."}],
            "evidence_interpretations": [{"evidence_id": eid, "inference_level": "inferred",
                                          "diagnostic_function": ["context"], "suspected_fault": "unknown"}],
            "limitations": ["Resultado guionado sin modelo."]}


def test_finalize_accepts_only_citations_the_rca_actually_received(p1, workspace):
    _, seen = seal_pool(p1)
    service, ids = seen["metrics"]
    with RoleToolSession(p1, "rca") as session:
        response = session.call("read_findings", {"cursor": 0})
        delivered = response["records"][0]["evidence_id"] if response["records"] else None
        if delivered is None:
            _, records = read_all(session)
            delivered = next(iter(records))
        not_read = next((eid for eid in (i for v in seen.values() for i in v[1])
                         if eid not in session.records), None)
    good = workspace / "good.json"
    good.write_text(canonical(diagnosis_citing(service, delivered)), encoding="utf-8")
    if not_read is not None:  # registro visto por un especialista, pero no leído por el correlacionador
        bad = workspace / "bad.json"
        bad.write_text(canonical(diagnosis_citing(service, not_read)), encoding="utf-8")
        with pytest.raises(ValueError, match="no entregada"):
            finalize_p1(p1, bad)
    execution = finalize_p1(p1, good)
    assert execution["method"] == "p1" and execution["validation"] == "passed"
    assert set(execution["phases"]) == set(ROLES) and execution["phases"]["rca"]["tool_calls"] >= 1
    assert all(p["usage"] is None for p in execution["phases"].values())
    package = read_json(p1 / "artifacts/evidence-package.json")
    Draft202012Validator(read_json(ROOT / "schemas/evidence-package.schema.json")).validate(package)
    assert (p1 / "artifacts/completed.json").exists()
    with pytest.raises(ValueError, match="Ya existen"):
        finalize_p1(p1, good)


def test_finalize_rejects_unsupported_execution_kind(p1):
    with pytest.raises(ValueError, match="no soportado"):
        finalize_p1(p1, p1 / "x.json", execution_kind="inventado")


def protocol_replies(prepared, role, call_name):
    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": call_name, "arguments": {}}},
    ]
    reader = io.BytesIO(("\n".join(json.dumps(r) for r in requests) + "\n").encode())
    writer = io.BytesIO()
    with RoleToolSession(prepared, role) as session:
        serve_stream(session, reader, writer)
    return [json.loads(line) for line in writer.getvalue().decode().splitlines()]


@pytest.mark.parametrize("role", SPECIALISTS)
def test_mcp_protocol_for_specialists(p1, role):
    foreign = next(QUERIES[r][0] for r in SPECIALISTS if QUERIES[r][0] not in role_tools(role))
    replies = protocol_replies(p1, role, foreign)
    assert replies[0]["result"]["serverInfo"]["name"] == "tesis-p1-" + role
    tools = replies[1]["result"]["tools"]
    assert [t["name"] for t in tools] == list(role_tools(role))
    assert all(t["annotations"]["readOnlyHint"] and not t["annotations"]["openWorldHint"] for t in tools)
    assert replies[2]["result"]["isError"] is True  # herramienta de otro rol


def test_mcp_protocol_for_rca(p1):
    seal_pool(p1)
    replies = protocol_replies(p1, "rca", "read_findings")
    assert replies[0]["result"]["serverInfo"]["name"] == "tesis-p1-rca"
    assert [t["name"] for t in replies[1]["result"]["tools"]] == ["list_services", "get_topology", "read_findings"]
    assert replies[2]["result"]["isError"] is False
    payload = json.loads(replies[2]["result"]["content"][0]["text"])
    assert payload["specialist_order"] == list(SPECIALISTS)


def test_p1_does_not_alter_b1_pipeline(workspace, case_dir):
    # B1 sigue preparándose y cargando con sus propios hashes tras añadir el subpaquete P1.
    from rca_gpt.case import load_prepared
    root = prepare_case(case_dir, workspace / "b1-still-works", case_id="case-0001", config=B1Config())
    load_prepared(root)


# --- p1-0.3.0: origen de la señal por sospechoso y evaluación explícita de fuentes en el rca ---

def test_suspects_declare_signal_origin_with_a_closed_related_service(p1):
    _, _, snapshot, _ = load_prepared_p1(p1)
    services = snapshot["services"]
    good = findings_for(services[0], ["EV-1"])
    edge = dict(good["suspects"][0], signal_origin="calls_to", related_service=services[1])
    assert validate_findings({**good, "suspects": [edge]}, services, {"EV-1"})
    for bad in ({k: v for k, v in edge.items() if k != "signal_origin"},
                dict(edge, signal_origin="caller"), dict(edge, related_service="inventado")):
        with pytest.raises(ValueError):
            validate_findings({**good, "suspects": [bad]}, services, {"EV-1"})


def test_rca_schema_requires_assessment_first_and_b1_schema_is_untouched(p1):
    from rca_gpt.p1.prepare import rca_diagnosis_schema
    _, _, snapshot, _ = load_prepared_p1(p1)
    schema = rca_diagnosis_schema(snapshot["services"])
    Draft202012Validator.check_schema(schema)
    assert list(schema["properties"])[0] == "source_assessment" and "source_assessment" in schema["required"]
    assert "source_assessment" not in read_json(ROOT / "schemas/diagnosis.schema.json")["properties"]
    diagnosis = diagnosis_citing(snapshot["services"][0], "EV-1")
    validator = Draft202012Validator(schema)
    assert not list(validator.iter_errors(diagnosis))
    assert list(validator.iter_errors({k: v for k, v in diagnosis.items() if k != "source_assessment"}))
    bad = dict(diagnosis, source_assessment=[dict(diagnosis["source_assessment"][0], role="rca")])
    assert list(validator.iter_errors(bad))


def test_assessment_is_split_from_diagnosis_and_coverage_is_descriptive():
    from rca_gpt.p1.finalize import assessment_coverage, pool_suspects, split_assessment
    services = ["a", "b", "c"]
    output = diagnosis_citing("a", "EV-1")
    diagnosis, assessment = split_assessment(output, services)
    assert "source_assessment" not in diagnosis and assessment == output["source_assessment"]
    units = [("finding", {"role": "metrics", "section": "suspects", "value": {"service": "a"}}),
             ("finding", {"role": "traces", "section": "suspects", "value": {"service": "b"}}),
             ("finding", {"role": "logs", "section": "observations", "value": {"service": "c"}}),
             ("record", {"evidence_id": "EV-1"})]
    suspects = pool_suspects(units)
    assert suspects == [("metrics", "a"), ("traces", "b")]
    coverage = assessment_coverage(assessment, suspects)
    assert coverage == {"items": 1, "pool_suspects": 2, "covered": 1, "not_assessed": ["traces:b"], "not_in_pool": []}


def test_trim_findings_keeps_suspect_backed_observations_in_original_order():
    from rca_gpt.p1.pool import trim_findings
    obs = [{"service": "x", "evidence_ids": ["EV-%d" % i]} for i in range(25)]
    findings = {"observations": obs, "suspects": [{"service": "x", "evidence_ids": ["EV-24", "EV-23"]}],
                "missing_signals": ["m"] * 22}
    trimmed, cut = trim_findings(findings)
    kept = [o["evidence_ids"][0] for o in trimmed["observations"]]
    assert len(kept) == 20 and "EV-24" in kept and "EV-23" in kept       # lo que respalda a un sospechoso se conserva
    assert kept == sorted(kept, key=lambda e: int(e.split("-")[1]))      # orden original
    assert cut == {"observations": 5, "missing_signals": 2} and len(trimmed["missing_signals"]) == 20
    assert trim_findings({"observations": [], "suspects": [], "missing_signals": []})[1] == {}


def test_overflowing_specialist_is_trimmed_not_forced(p1):
    outcomes = {}
    for role in SPECIALISTS:
        service, ids = observe(p1, role)
        outcomes[role] = {"status": "completed", "findings": findings_for(service, ids)}
    extra = outcomes["metrics"]["findings"]
    extra["observations"] = extra["observations"] * 23
    summary = build_pool(p1, outcomes)
    assert summary["forced_roles"] == []
    assert summary["roles"]["metrics"]["trimmed"] == {"observations": 3}
    root, _, _, _ = load_prepared_p1(p1)
    pool = read_json(root / "private/p1/pool/pool.json")
    notes = [v for k, v in pool["units"] if k == "finding" and v["origin"] == "controller_note"]
    assert [n["role"] for n in notes] == ["metrics"] and "recortó" in notes[0]["value"]
    assert sum(1 for k, v in pool["units"] if k == "finding" and v["role"] == "metrics"
               and v["section"] == "observations") == 20


def test_call_counterparts_add_the_other_end_once_with_the_same_evidence(p1):
    from rca_gpt.p1.finalize import pool_suspects
    services = load_prepared_p1(p1)[2]["services"]
    outcomes, seen = {}, {}
    for role in SPECIALISTS:
        seen[role] = service, ids = observe(p1, role)
        outcomes[role] = {"status": "completed", "findings": findings_for(service, ids)}
    service, ids = seen["traces"]
    other = next(s for s in services if s != service)
    base = findings_for(service, ids)["suspects"][0]
    outcomes["traces"]["findings"]["suspects"] = [
        dict(base, signal_origin="calls_to", related_service=other),
        dict(base, signal_origin="calls_from", related_service=other)]       # mismo extremo: una sola contraparte
    build_pool(p1, outcomes)
    root, _, _, _ = load_prepared_p1(p1)
    units = [(k, v) for k, v in read_json(root / "private/p1/pool/pool.json")["units"]]
    counterparts = [v for k, v in units if k == "finding" and v["section"] == "call_counterparts"]
    assert len(counterparts) == 1 and counterparts[0]["origin"] == "controller_note"
    assert counterparts[0]["value"] == {"service": other, "counterpart_of": service, "signal_origin": "calls_to",
                                        "evidence_ids": base["evidence_ids"]}
    assert ("traces", other) in pool_suspects(units)                    # el correlacionador debe evaluarla
