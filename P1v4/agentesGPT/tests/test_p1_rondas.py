"""F3–F4 de p1-0.4.0: prompts de ronda y orquestación de consultas con un Codex guionado (sin modelo)."""

import json

import pytest

from rca_gpt.io import canonical, read_json, sha256
from rca_gpt.p1 import runner
from rca_gpt.p1.consultas import MAX_CONSULTAS, invertida
from rca_gpt.p1.finalize import _check_phase_order
from rca_gpt.p1.launch import load_stage_role
from rca_gpt.p1.pool import load_sealed_pool, pool_files
from rca_gpt.p1.prepare import P1Config, load_prepared_p1, prepare_p1, rca_diagnosis_schema
from rca_gpt.p1.prompts import ROLES, compose_prompt
from rca_gpt.p1.runner import run_p1
from test_p1_launch import ScriptedCodex, good_behaviors, harness  # noqa: F401


@pytest.fixture
def p1(workspace, case_dir):
    return prepare_p1(case_dir, workspace / "p1", case_id="case-0001")


def services_of(root):
    return load_prepared_p1(root)[2]["services"]


def pregunta(para, s0, s1, texto="¿Cuál muestra primero la señal propia?"):
    return {"para": para, "servicios": [s0, s1], "hipotesis_a": "El origen está en %s" % s0,
            "hipotesis_b": "El origen está en %s" % s1, "si_a_se_observaria": "%s cambia antes" % s0,
            "si_b_se_observaria": "%s cambia antes" % s1, "pregunta": texto}


def rca_output(service, consultas, ranking_service=None):
    """Diagnóstico guionado que cita el primer registro recibido, más consultas."""
    def output(session):
        eid = sorted(session.records)[0]
        return canonical({"source_assessment": [{"role": "metrics", "service": service, "verdict": "accepted",
                                                 "reason": "Guionado."}],
                          "status": "diagnosed", "ranking": [{"service": ranking_service or service,
                          "failure_type": "unknown", "evidence_ids": [eid], "confidence": 0.3,
                          "causal_explanation": "Hipótesis guionada."}],
                          "evidence_interpretations": [{"evidence_id": eid, "inference_level": "inferred",
                                                        "diagnostic_function": ["context"], "suspected_fault": "unknown"}],
                          "limitations": ["Guionado sin modelo."], "consultas": consultas})
    return output


def answer(veredicto="apoya_1", cite=True, extra_ids=()):
    def output(session):
        preguntas = json.loads(session.root.joinpath("private/p1/%s/instance.json" % session.role).read_text(encoding="utf-8"))
        prompt = (session.root / "agents" / session.role / "prompt.md").read_text(encoding="utf-8")
        ids = [pid for pid in ("r1q1", "r1q2", "r1q3", "r2q1", "r2q2", "r2q3") if '"pregunta_id": "%s"' % pid in prompt]
        records = sorted(session.records)
        service = session.snapshot["services"][0]
        obs = [{"service": service, "statement": "Medido.", "evidence_ids": [*records[:1], *extra_ids]}] if cite and records else []
        return canonical({"respuestas": [{"pregunta_id": pid, "veredicto": veredicto, "observaciones": obs,
                                          "razon": "Guionado.", "senales_faltantes": []} for pid in ids]})
    return output


def rounds_behaviors(root, r0, r1, r2, answers):
    behaviors = good_behaviors(root)
    calls = {role: b["calls"] for role, b in behaviors.items()}
    s = services_of(root)
    behaviors["rca"]["output"] = rca_output(s[0], r0)
    for slot, out in (("rca.r1", r1), ("rca.r2", r2)):
        behaviors[slot] = {"calls": [("list_services", {}), ("read_findings", {"cursor": 0})], "output": rca_output(s[0], out)}
    for slot, behavior in answers.items():
        behaviors[slot] = {"calls": calls[slot.split(".")[0]], **behavior}
    return behaviors


# ---------- prompts y esquema ----------

def test_rca_round0_prompt_adds_the_block_and_schema_adds_consultas(p1):
    from rca_gpt.offline import prompt_variant
    from rca_gpt.p1.launch import generation_schema_role
    root, _, snapshot, _ = load_prepared_p1(p1)
    prompt = (root / "agents/rca/prompt.md").read_text(encoding="utf-8")
    assert prompt.startswith(compose_prompt("rca", prompt_variant(snapshot)).rstrip("\n"))
    assert "## Consultas a los especialistas" in prompt and "Quedan\n2 de 2 rondas" in prompt
    schema = read_json(root / "agents/rca/diagnosis.schema.json")
    assert schema["properties"]["consultas"]["maxItems"] == MAX_CONSULTAS
    assert "consultas" in generation_schema_role("rca", snapshot, root)["required"]


def test_max_rondas_zero_reproduces_032_prompt_and_schema(workspace, case_dir):
    root = prepare_p1(case_dir, workspace / "p0", case_id="case-0001", config=P1Config(max_rondas=0))
    snapshot = load_prepared_p1(root)[2]
    from rca_gpt.offline import prompt_variant
    # El contexto se serializa igual que en p1-0.3.2 (prepare.py); se compara todo lo anterior a él.
    text = (root / "agents/rca/prompt.md").read_text(encoding="utf-8")
    assert text.split("\nContexto del caso:\n")[0] == compose_prompt("rca", prompt_variant(snapshot))
    assert "Consultas a los especialistas" not in text
    assert read_json(root / "agents/rca/diagnosis.schema.json") == rca_diagnosis_schema(snapshot["services"])


# ---------- orquestación ----------

def test_two_rounds_with_answers_end_in_rca_r2(harness, monkeypatch):
    p1, policy = harness
    s = services_of(p1)
    r0 = [pregunta("traces", s[0], s[1]), pregunta("metrics", s[0], s[1], "¿CPU propia?")]
    r1 = [pregunta("logs", s[0], s[1], "¿Errores propios?")]
    r2 = [pregunta("k8s", s[0], s[1], "Ignorada: última ronda")]
    answers = {"metrics.r1": {"output": answer("apoya_1")}, "traces.r1": {"output": answer("ambas")},
               "logs.r2": {"output": answer("no_observable", cite=False)}}
    codex = ScriptedCodex(rounds_behaviors(p1, r0, r1, r2, answers))
    monkeypatch.setattr(runner, "run_process", codex)
    execution = run_p1(p1, allow_model_request=True, policy=policy)
    assert codex.executed == [*ROLES, "metrics.r1", "traces.r1", "rca.r1", "logs.r2", "rca.r2"]
    assert execution["final_rca"] == "rca.r2" and execution["validation"] == "passed"
    consultas = execution["consultas"]
    assert consultas["consultas_aceptadas"] == 3 and consultas["rondas_con_consultas"] == 2
    assert consultas["destinos"] == {"metrics": 1, "logs": 1, "traces": 1, "k8s": 0}
    rondas = read_json(p1 / "artifacts/consultas.json")
    assert [r["cierre"] for r in rondas["rondas"]] == [None, None, "ultima_ronda_consultas_ignoradas"]
    # veredictos traducidos al marco A/B del rca según el orden presentado
    v = rondas["rondas"][0]["respuestas"]
    swap = invertida("case-0001", 1, "r1q2")   # la pregunta a metrics es la segunda aceptada
    assert v["metrics"]["veredictos"]["r1q2"] == ("apoya_b" if swap else "apoya_a")
    assert v["traces"]["veredictos"]["r1q1"] == "ambas"
    # pools encadenados; v0 intacto
    root, _, _, receipt = load_prepared_p1(p1)
    for ronda in (0, 1, 2):
        load_sealed_pool(root, receipt, ronda)
    units1, _, _ = load_sealed_pool(root, receipt, 1)
    units0, _, _ = load_sealed_pool(root, receipt, 0)
    assert units1[:len(units0)] == units0
    respuestas = [v for k, v in units1 if k == "finding" and v["section"] == "respuestas"]
    assert {r["value"]["pregunta_id"] for r in respuestas} == {"r1q1", "r1q2"}
    assert all("hipotesis_a" in r["value"] and r["origin"] == "specialist_answer_untrusted" for r in respuestas)
    assert execution["usage"]["input_tokens"] == 10 * 1000
    assert len({p["thread_id"] for p in execution["phases"].values() if p.get("thread_id")}) == 10


def test_answer_prompt_is_blind_and_independent(harness, monkeypatch):
    p1, policy = harness
    s = services_of(p1)
    behaviors = rounds_behaviors(p1, [pregunta("traces", s[0], s[1])], [], [], {"traces.r1": {"output": answer()}})
    monkeypatch.setattr(runner, "run_process", ScriptedCodex(behaviors))
    run_p1(p1, allow_model_request=True, policy=policy)
    prompt = (p1 / "agents/traces.r1/prompt.md").read_text(encoding="utf-8")
    assert '"hipotesis_1"' in prompt and '"hipotesis_2"' in prompt
    for leak in ('"hipotesis_a"', '"hipotesis_b"', '"ranking"', '"confidence"', '"para"'):
        assert leak not in prompt
    assert "Hallazgo de prueba" not in prompt   # no recibe su informe de la ronda 0
    assert "## Qué entregar\nNo emitas" not in prompt   # specialist.md (informe general) no se incluye
    rca_r1 = (p1 / "agents/rca.r1/prompt.md").read_text(encoding="utf-8")
    assert "## Ronda de consulta 1" in rca_r1 and '"hipotesis_a"' in rca_r1
    assert "Hipótesis guionada" not in rca_r1       # no recibe su ranking provisional
    assert "Quedan\n1 de 2 rondas" in rca_r1


def test_without_questions_the_round0_diagnosis_is_final(harness, monkeypatch):
    p1, policy = harness
    codex = ScriptedCodex(rounds_behaviors(p1, [], [], [], {}))
    monkeypatch.setattr(runner, "run_process", codex)
    execution = run_p1(p1, allow_model_request=True, policy=policy)
    assert codex.executed == list(ROLES) and execution["final_rca"] == "rca"
    assert execution["consultas"]["consultas_emitidas"] == 0
    assert read_json(p1 / "artifacts/consultas.json")["rondas"][0]["cierre"] == "sin_consultas"
    assert not (p1 / pool_files(1)[0]).exists()


def test_only_invalid_questions_close_without_a_round(harness, monkeypatch):
    p1, policy = harness
    s = services_of(p1)
    bad = [{**pregunta("traces", s[0], s[1]), "hipotesis_b": "El origen está en %s" % s[0]},
           {**pregunta("logs", s[0], s[1]), "si_b_se_observaria": "%s cambia antes" % s[0]}]
    codex = ScriptedCodex(rounds_behaviors(p1, bad, [], [], {}))
    monkeypatch.setattr(runner, "run_process", codex)
    execution = run_p1(p1, allow_model_request=True, policy=policy)
    assert codex.executed == list(ROLES) and execution["final_rca"] == "rca"
    ronda = read_json(p1 / "artifacts/consultas.json")["rondas"][0]
    assert ronda["cierre"] == "consultas_invalidas" and len(ronda["rechazadas"]) == 2


def test_forced_specialist_cannot_be_consulted(harness, monkeypatch):
    p1, policy = harness
    s = services_of(p1)
    behaviors = rounds_behaviors(p1, [pregunta("logs", s[0], s[1])], [], [], {})
    behaviors["logs"]["crash"] = True
    codex = ScriptedCodex(behaviors)
    monkeypatch.setattr(runner, "run_process", codex)
    execution = run_p1(p1, allow_model_request=True, policy=policy)
    assert "logs.r1" not in codex.executed and execution["final_rca"] == "rca"
    assert "no está disponible" in read_json(p1 / "artifacts/consultas.json")["rondas"][0]["rechazadas"][0]["motivo"]


def test_failed_answer_session_becomes_sin_respuesta_and_the_run_continues(harness, monkeypatch):
    p1, policy = harness
    s = services_of(p1)
    behaviors = rounds_behaviors(p1, [pregunta("traces", s[0], s[1])], [], [],
                                 {"traces.r1": {"output": answer(), "crash": True}})
    monkeypatch.setattr(runner, "run_process", ScriptedCodex(behaviors))
    execution = run_p1(p1, allow_model_request=True, policy=policy)
    assert execution["final_rca"] == "rca.r1"
    ronda = read_json(p1 / "artifacts/consultas.json")["rondas"][0]
    assert ronda["respuestas"]["traces"]["forced"] is True
    assert ronda["respuestas"]["traces"]["veredictos"] == {"r1q1": "sin_respuesta"}


def test_answer_citing_unseen_ids_is_dropped_not_trusted(harness, monkeypatch):
    p1, policy = harness
    s = services_of(p1)
    behaviors = rounds_behaviors(p1, [pregunta("traces", s[0], s[1])], [], [],
                                 {"traces.r1": {"output": answer(extra_ids=("ev-inventado",))}})
    monkeypatch.setattr(runner, "run_process", ScriptedCodex(behaviors))
    run_p1(p1, allow_model_request=True, policy=policy)
    info = read_json(p1 / "artifacts/consultas.json")["rondas"][0]["respuestas"]["traces"]
    assert info["descartes"] and "ev-inventado" in info["descartes"][0]["motivo"]
    root, _, _, receipt = load_prepared_p1(p1)
    units, _, _ = load_sealed_pool(root, receipt, 1)
    assert "ev-inventado" not in canonical(units)


def test_failed_round_rca_keeps_the_previous_diagnosis(harness, monkeypatch):
    p1, policy = harness
    s = services_of(p1)
    behaviors = rounds_behaviors(p1, [pregunta("traces", s[0], s[1])], [], [], {"traces.r1": {"output": answer()}})
    behaviors["rca.r1"]["crash"] = True
    monkeypatch.setattr(runner, "run_process", ScriptedCodex(behaviors))
    execution = run_p1(p1, allow_model_request=True, policy=policy)
    assert execution["final_rca"] == "rca" and execution["phases"]["rca.r1"]["status"] == "failed"
    assert execution["consultas"]["rca_fallback"]["slot"] == "rca.r1"


def test_final_citations_must_come_from_the_final_rca_session(harness, monkeypatch):
    """rca.r1 cita un registro que solo recibió la sesión rca de la ronda 0: se rechaza."""
    p1, policy = harness
    s = services_of(p1)
    behaviors = rounds_behaviors(p1, [pregunta("traces", s[0], s[1])], [], [], {"traces.r1": {"output": answer()}})
    behaviors["rca.r1"]["calls"] = [("list_services", {})]   # no lee el pool: no recibe nada citable
    remembered = {}
    original = behaviors["rca"]["output"]

    def keep(session):
        remembered["eid"] = sorted(session.records)[0]
        return original(session)
    behaviors["rca"]["output"] = keep
    behaviors["rca.r1"]["output"] = lambda session: keep_output(remembered["eid"], s[0])
    monkeypatch.setattr(runner, "run_process", ScriptedCodex(behaviors))
    with pytest.raises(ValueError):
        run_p1(p1, allow_model_request=True, policy=policy)


def keep_output(eid, service):
    return canonical({"source_assessment": [], "status": "diagnosed", "ranking": [{"service": service,
                      "failure_type": "unknown", "evidence_ids": [eid], "confidence": 0.3, "causal_explanation": "x"}],
                      "evidence_interpretations": [{"evidence_id": eid, "inference_level": "inferred",
                                                    "diagnostic_function": ["context"], "suspected_fault": "unknown"}],
                      "limitations": ["x"], "consultas": []})


def test_phase_order_is_enforced():
    base = list(ROLES)
    _check_phase_order(base)
    _check_phase_order(base + ["logs.r1", "traces.r1", "rca.r1", "metrics.r2", "rca.r2"])
    for bad in (base + ["rca.r2"], base + ["logs.r1", "rca.r1", "logs.r1"], base[:-1] + ["logs.r1"],
                base + ["rca.r1", "logs.r1"]):
        with pytest.raises(ValueError):
            _check_phase_order(bad)
