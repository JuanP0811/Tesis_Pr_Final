"""Etapa 1 de P1: contrato y prompts. Sin modelo, sin red."""

import json
import re

import pytest
from jsonschema import Draft202012Validator

from rca_gpt.fichas import CARDS, DATASETS, HEADER, card, cards_block, common, compose_b1
from rca_gpt.io import ROOT
from rca_gpt.p1.prompts import ROLES, SPECIALISTS, compose_prompt, prompt_hashes, role_tools, server_name

B1_TEXT = compose_b1()
VARIANTS = tuple(DATASETS)
OBSERVATION_TOOLS = r"\b(query_metrics|query_logs|query_traces|get_k8s_state|resolve_ip|read_findings)\b"


def flat(text):
    return re.sub(r"\s+", " ", text).strip()


def paragraphs(text):
    return [flat(p) for p in re.split(r"\n\s*\n", text.strip()) if p.strip()]


@pytest.mark.parametrize("variant", VARIANTS)
def test_common_block_is_identical_in_b1_and_every_p1_role(variant):
    # El criterio diagnóstico compartido no puede divergir entre métodos ni siquiera en una palabra.
    block = flat(common())
    assert block in flat(compose_b1(variant))
    for role in ROLES:
        assert block in flat(compose_prompt(role, variant)), role


def test_citation_and_ranking_paragraphs_match_b1():
    b1 = flat(B1_TEXT)
    specialist = (ROOT / "prompts/p1/specialist.md").read_text(encoding="utf-8")
    citation = [p for p in paragraphs(specialist) if p.startswith("Solo puedes citar")][0]
    assert citation in b1
    rca = flat(compose_prompt("rca"))
    ranking = [p for p in paragraphs(B1_TEXT) if p.startswith("Entrega únicamente")][0]
    assert ranking in rca  # mismo criterio de ranking y abstención que B1


def test_auxiliary_paragraphs_follow_b1_protocol_check():
    b1 = flat(B1_TEXT)
    check = [p for p in paragraphs((ROOT / "prompts/p1/auxiliaries.md").read_text(encoding="utf-8"))
             if p.startswith("Antes de consultar")][0]
    assert check in b1


@pytest.mark.parametrize("variant", VARIANTS)
@pytest.mark.parametrize("role", ROLES)
def test_prompt_is_fully_resolved_and_names_only_its_tools(role, variant):
    prompt = compose_prompt(role, variant)
    assert "{{" not in prompt and "}}" not in prompt
    assert server_name(role) in prompt
    mentioned = set(re.findall(OBSERVATION_TOOLS, prompt))
    assert mentioned <= set(role_tools(role)), mentioned - set(role_tools(role))


@pytest.mark.parametrize("variant", VARIANTS)
def test_b1_prompt_is_fully_resolved(variant):
    prompt = compose_b1(variant)
    assert "{{" not in prompt and "}}" not in prompt and "tesis_b1" in prompt


def without_cards(text, variant):
    for name in CARDS:
        text = text.replace(card(variant, name), "<FICHA %s>" % name)
    return text


def test_method_is_identical_across_datasets():
    # Fuera de las fichas de fuente, los prompts compuestos son iguales letra por letra en ambos conjuntos.
    assert without_cards(compose_b1(None), None) == without_cards(compose_b1("rcaeval"), "rcaeval")
    for role in ROLES:
        assert without_cards(compose_prompt(role, None), None) == without_cards(
            compose_prompt(role, "rcaeval"), "rcaeval"), role


@pytest.mark.parametrize("variant", VARIANTS)
def test_every_role_receives_the_same_card_text(variant):
    # C5: B1, el correlacionador y el especialista de una fuente reciben exactamente la misma ficha.
    b1, rca = compose_b1(variant), compose_prompt("rca", variant)
    assert cards_block(variant) in b1 and cards_block(variant) in rca
    owners = {"metrics": {"metrics"}, "logs": {"logs"}, "traces": {"traces"}, "k8s": {"k8s"}, "ip": {"logs", "k8s"}}
    for name in CARDS:
        text = card(variant, name)
        assert text.startswith("### ") and text in b1 and text in rca
        for role in SPECIALISTS:
            assert (text in compose_prompt(role, variant)) == (role in owners[name]), (name, role)
    for role in ROLES:
        assert compose_prompt(role, variant).count(HEADER) == 1


@pytest.mark.parametrize("variant", VARIANTS)
def test_cards_only_describe_the_source(variant):
    # Las orientaciones de diagnóstico van en common.md (igual para todos); las fichas no dan consejos.
    advice = re.compile(r"contrasta|compara|propongas|sospechoso|síntoma|causa|origina|atribu|decl[aá]ra", re.I)
    for name in CARDS:
        assert not advice.search(card(variant, name)), name


def test_cards_have_no_stale_counts():
    # C6: ni los métodos ni el correlacionador presuponen un número fijo de fuentes o especialistas.
    stale = re.compile(r"cuatro (fuentes|especialistas)|tres (fuentes|especialistas)", re.I)
    for variant in VARIANTS:
        assert not stale.search(compose_b1(variant))
        for role in ROLES:
            assert not stale.search(compose_prompt(role, variant)), role


def test_tool_catalogs_per_role():
    assert role_tools("metrics") == ("query_metrics", "list_services", "get_topology")
    assert role_tools("rca") == ("list_services", "get_topology", "read_findings")
    # La unión de las herramientas de P1 es el catálogo de B1: misma capacidad total.
    union = set()
    for role in ROLES:
        union |= set(role_tools(role)) - {"read_findings"}
    assert union == {"list_services", "get_topology", "query_metrics", "query_logs",
                     "query_traces", "get_k8s_state", "resolve_ip"}


def test_specialists_deliver_findings_and_rca_delivers_diagnosis():
    for role in SPECIALISTS:
        prompt = compose_prompt(role)
        assert "findings.schema.json" in prompt and "diagnosis.schema.json" not in prompt
        assert "No emitas un diagnóstico final" in prompt
    assert "diagnosis.schema.json" in compose_prompt("rca")


@pytest.mark.parametrize("variant", VARIANTS)
def test_prompts_carry_no_case_specific_or_tuned_content(variant):
    # Versiones genéricas: sin identificadores de casos, servicios concretos ni lecciones de desarrollo.
    banned = re.compile(r"case-|dev000|currencyservice|cartservice|frontend|checkoutservice|"
                        r"segunda pasada|dos pasadas|antigüedad", re.IGNORECASE)
    assert not banned.search(compose_b1(variant))
    for role in ROLES:
        assert not banned.search(compose_prompt(role, variant)), role


def test_hashes_are_stable_and_distinct():
    first, second = prompt_hashes(), prompt_hashes()
    assert first == second
    assert len(set(first["composed"].values())) == len(ROLES)
    # Cada conjunto de datos tiene su propia huella: todos los roles reciben fichas de su conjunto.
    other = prompt_hashes("rcaeval")
    assert all(first["composed"][r] != other["composed"][r] for r in ROLES)
    assert first["templates"] == other["templates"]


def test_findings_schema_is_valid_and_accepts_minimal_and_full_examples():
    schema = json.loads((ROOT / "schemas/findings.schema.json").read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema)
    validator.validate({"observations": [], "suspects": [], "missing_signals": []})
    validator.validate({
        "observations": [{"service": "svc", "signal": "cpu_cores", "direction": "increase",
                          "statement": "Aumenta", "evidence_ids": ["EV-1"]}],
        "suspects": [{"service": "svc", "signal_origin": "own", "related_service": None, "failure_type": "memory",
                      "rationale": "Cambio propio", "evidence_ids": ["EV-1"]}],
        "missing_signals": ["Sin trazas"]})
    for bad in ({"observations": [], "suspects": []},
                {"observations": [], "suspects": [], "missing_signals": [], "ranking": []},
                {"observations": [{"service": "s", "signal": "x", "direction": "up", "statement": "y",
                                   "evidence_ids": []}], "suspects": [], "missing_signals": []}):
        assert list(validator.iter_errors(bad))
    # v2: cada sospechoso declara la familia (con unknown explícito) y la lista vacía es válida.
    suspect = {"service": "svc", "signal_origin": "own", "related_service": None, "rationale": "r", "evidence_ids": ["EV-1"]}
    base = {"observations": [], "missing_signals": []}
    assert list(validator.iter_errors({**base, "suspects": [suspect]}))
    assert list(validator.iter_errors({**base, "suspects": [{**suspect, "failure_type": "fault"}]}))
    assert not list(validator.iter_errors({**base, "suspects": [{**suspect, "failure_type": "unknown"}]}))


def test_b1_assets_are_untouched_by_p1_files():
    # El hash de arquitectura de B1 usa src/rca_gpt/*.py (no recursivo): el subpaquete no lo altera.
    modules = {p.name for p in (ROOT / "src/rca_gpt").glob("*.py")}
    assert "prompts.py" not in modules and "p1" not in modules


def test_exec_output_cap_sentence_is_identical_and_matches_config():
    """D8: el aviso del tope de functions.exec es idéntico en B1 y P1 y declara el techo real configurado."""
    from rca_gpt.isolation import TOOL_OUTPUT_TOKEN_LIMIT
    aux = flat((ROOT / "prompts/p1/auxiliaries.md").read_text(encoding="utf-8"))
    sentence = re.search(r"La salida de cada ejecución de functions\.exec.*?max_output_tokens\": N\}\.", aux).group(0)
    assert f"de hasta {TOOL_OUTPUT_TOKEN_LIMIT} tokens" in sentence
    for variant in VARIANTS:
        assert sentence in flat(compose_b1(variant))
        for role in ROLES:
            assert sentence in flat(compose_prompt(role, variant))
