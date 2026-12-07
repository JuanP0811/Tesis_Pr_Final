"""F1 de p1-0.4.0: contratos de consulta y respuesta (sin modelo, sin corrida)."""

from jsonschema import Draft202012Validator
import pytest

from rca_gpt.p1.consultas import (MAX_CONSULTAS, agrupar, cegar, consulta_schema, invertida, rca_round_schema,
                                  respuesta_schema, split_consultas, validar_consultas, validar_respuesta)
from rca_gpt.p1.prepare import rca_diagnosis_schema

SERVICES = ["checkoutservice", "currencyservice", "frontend"]
ALL = ("metrics", "logs", "traces", "k8s")


def consulta(para="traces", a="El origen está en currencyservice", b="El origen está en checkoutservice",
             si_a="currencyservice tiene latencia propia antes que checkoutservice",
             si_b="currencyservice responde normal y checkoutservice se degrada solo",
             pregunta="¿Qué servicio muestra primero latencia en sus propios spans?", servicios=None):
    return {"para": para, "servicios": servicios or ["currencyservice", "checkoutservice"],
            "hipotesis_a": a, "hipotesis_b": b, "si_a_se_observaria": si_a, "si_b_se_observaria": si_b,
            "pregunta": pregunta}


def test_rca_schema_is_the_032_schema_plus_consultas_at_the_end():
    base = rca_diagnosis_schema(SERVICES)
    schema = rca_round_schema(base, SERVICES)
    assert schema["required"] == [*base["required"], "consultas"]
    assert list(schema["properties"])[:-1] == list(base["properties"]) and list(schema["properties"])[-1] == "consultas"
    assert {k: v for k, v in schema["properties"].items() if k != "consultas"} == base["properties"]
    assert schema["properties"]["consultas"]["maxItems"] == MAX_CONSULTAS


def test_split_consultas_returns_the_032_diagnosis_untouched():
    output = {"source_assessment": [], "status": "abstained", "ranking": [], "evidence_interpretations": [],
              "limitations": ["x"], "consultas": [consulta()]}
    diagnosis, consultas = split_consultas(output)
    assert "consultas" not in diagnosis and consultas == [consulta()]
    with pytest.raises(ValueError):
        split_consultas({"status": "abstained"})


def test_valid_question_is_accepted():
    aceptadas, rechazadas = validar_consultas([consulta()], SERVICES, ALL)
    assert aceptadas == [consulta()] and rechazadas == []


@pytest.mark.parametrize("bad, motivo", [
    (consulta(para="rca"), "fuera de esquema"),
    (consulta(servicios=["paymentservice"]), "fuera de esquema"),
    (consulta(b="El ORIGEN está en  currencyservice"), "hipótesis son iguales"),
    (consulta(si_b="currencyservice tiene latencia propia antes que checkoutservice."), "no discrimina"),
    ({**consulta(), "confianza": 0.9}, "fuera de esquema"),
])
def test_invalid_questions_are_dropped_one_by_one(bad, motivo):
    aceptadas, rechazadas = validar_consultas([bad, consulta(para="logs")], SERVICES, ALL)
    assert [c["para"] for c in aceptadas] == ["logs"]
    assert rechazadas[0]["indice"] == 0 and motivo in rechazadas[0]["motivo"]


def test_unavailable_specialist_duplicates_and_cap():
    unavailable, rechazadas = validar_consultas([consulta(para="k8s")], SERVICES, ("metrics", "logs", "traces"))
    assert unavailable == [] and "no está disponible" in rechazadas[0]["motivo"]
    many = [consulta(), consulta()] + [consulta(para=p, pregunta="Pregunta %d" % i) for i, p in enumerate(ALL)]
    aceptadas, rechazadas = validar_consultas(many, SERVICES, ALL)
    assert len(aceptadas) == MAX_CONSULTAS
    assert rechazadas[0] == {"indice": 1, "motivo": "duplicada"}
    assert any("excede el tope" in r["motivo"] for r in rechazadas)


def test_blinding_is_deterministic_and_hides_rca_preference():
    seen = set()
    for n in range(1, 40):
        cegada, swap = cegar(consulta(), case_id="case-0001", ronda=1, pregunta_id="r1q%d" % n)
        assert swap == invertida("case-0001", 1, "r1q%d" % n)
        seen.add(swap)
        assert set(cegada) == {"pregunta_id", "servicios", "hipotesis_1", "si_1_se_observaria", "hipotesis_2",
                               "si_2_se_observaria", "pregunta"}
        first = consulta()["hipotesis_b"] if swap else consulta()["hipotesis_a"]
        assert cegada["hipotesis_1"] == first
        assert "para" not in cegada and "hipotesis_a" not in cegada
    assert seen == {True, False}  # el orden se baraja de verdad


def test_grouping_one_session_per_specialist_in_fixed_order():
    preguntas = [consulta(para="traces"), consulta(para="metrics", pregunta="otra"), consulta(para="traces", pregunta="tercera")]
    por_rol, registro = agrupar(preguntas, case_id="case-0001", ronda=1)
    assert list(por_rol) == ["metrics", "traces"]
    assert [q["pregunta_id"] for q in por_rol["traces"]] == ["r1q1", "r1q3"]
    assert [r["pregunta_id"] for r in registro] == ["r1q1", "r1q2", "r1q3"]
    assert registro[0]["original"] == preguntas[0]


def respuesta(pid="r1q1", veredicto="apoya_1", ids=("e1",)):
    return {"pregunta_id": pid, "veredicto": veredicto, "razon": "Razón.", "senales_faltantes": [],
            "observaciones": [{"service": "currencyservice", "statement": "Latencia propia.", "evidence_ids": list(ids)}]}


def test_answer_schema_requires_one_answer_per_question():
    schema = respuesta_schema(SERVICES, ["r1q1", "r1q3"])
    validator = Draft202012Validator(schema)
    assert not list(validator.iter_errors({"respuestas": [respuesta(), respuesta("r1q3")]}))
    assert list(validator.iter_errors({"respuestas": [respuesta()]}))


def test_answer_validation_maps_verdict_back_to_a_b_and_drops_unseen_citations():
    swaps = {"r1q1": True, "r1q2": False}
    entregada = {"respuestas": [respuesta("r1q1", "apoya_1", ("e1",)), respuesta("r1q2", "apoya_1", ("e9",))]}
    resultado, descartes = validar_respuesta(entregada, SERVICES, ["r1q1", "r1q2"], {"e1": {}}, swaps)
    assert resultado[0]["veredicto"] == "apoya_b" and resultado[0]["veredicto_presentado"] == "apoya_1"
    assert resultado[1]["veredicto"] == "apoya_a" and resultado[1]["observaciones"] == []
    assert descartes == [{"indice": 1, "observacion": 0, "motivo": "cita IDs no recibidos: e9"}]


def test_missing_or_broken_answers_become_sin_respuesta():
    entregada = {"respuestas": [respuesta("r1q9"), {**respuesta("r1q1"), "veredicto": "seguro"}]}
    resultado, descartes = validar_respuesta(entregada, SERVICES, ["r1q1", "r1q2"], {"e1": {}}, {"r1q1": False, "r1q2": False})
    assert [r["veredicto"] for r in resultado] == ["sin_respuesta", "sin_respuesta"]
    assert len(descartes) == 2
    with pytest.raises(ValueError):
        validar_respuesta({"otra": []}, SERVICES, ["r1q1"], {}, {"r1q1": False})


def test_question_schema_has_no_room_for_rca_ranking_or_confidence():
    props = set(consulta_schema(SERVICES)["properties"])
    assert not props & {"ranking", "confidence", "confianza", "preferida"}
