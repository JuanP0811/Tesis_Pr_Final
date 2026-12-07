"""Las fichas de fuente dicen la verdad sobre lo que devuelve la herramienta en cada conjunto de datos.

C1 y C2 (AUDITORIA_PRECONGELAMIENTO): el prompt del especialista describía otra recolección. Estos tests
contrastan cada afirmación verificable de una ficha con la especificación y con respuestas reales del backend,
y con la descripción de la herramienta que recibe el modelo, para que una ficha no la contradiga.
"""

import re

import pytest

from rca_gpt.case import load_case_snapshot
from rca_gpt.fichas import card
from rca_gpt.io import ROOT
from rca_gpt.offline import make_backend, prompt_variant

CASES = {None: ROOT.parent / "fixtures_reales" / "case-2001", "rcaeval": ROOT.parent / "fixtures_rcaeval" / "case-0011"}


@pytest.fixture(scope="module", params=list(CASES), ids=lambda v: v or "cluster")
def env(request):
    folder = CASES[request.param]
    if not folder.is_dir():
        pytest.skip("caso ausente: %s" % folder)
    snapshot = load_case_snapshot(folder, case_id=folder.name)
    assert prompt_variant(snapshot) == request.param
    backend = make_backend(snapshot, role="b1", max_result_chars=12000)
    specs = {s.name: s for s in backend.specifications}

    def call(name, args):
        records, cursor = [], 0
        while True:
            data = backend.execute(name, dict(args, **({"cursor": cursor} if cursor else {})), 20).data
            records += data["records"]
            cursor = (data.get("page") or {}).get("next_cursor")
            if not cursor:
                return records
    return request.param, snapshot, specs, call


def service_with(snapshot, source):
    return next(s for s in snapshot["services"]
                if snapshot["availability"].get(s, {}).get(source, {}).get("status") == "available")


def test_metric_names_in_card_are_exactly_the_tool_catalogue(env):
    variant, _, specs, _ = env
    text, names = card(variant, "metrics"), specs["query_metrics"].parameters["properties"]["metrics"]["items"]["enum"]
    for name in names:
        assert re.search(r"(?<![\w-])%s(?![\w-])" % re.escape(name), text), name
    other = card("rcaeval" if variant is None else None, "metrics")
    foreign = set(re.findall(r"\b[a-z]+(?:_[a-z]+)+\b|\blatency-\d+\b", other)) - set(names)
    assert not any(re.search(r"(?<![\w-])%s(?![\w-])" % re.escape(n), text) for n in foreign), foreign


def test_metrics_card_matches_records(env):
    variant, snapshot, _, call = env
    data = call("query_metrics", {"service": service_with(snapshot, "metrics")})[0]["data"]
    text = card(variant, "metrics")
    if variant is None:
        assert "por pod" in text and data["pods"] and "most_recent" in data["pods"][0] and "limits" in data["pods"][0]
        assert set(data["pods"][0]["reference"]) >= {"n", "min", "max", "mean", "last"}
    else:
        assert "No contiene series por pod" in text and "pods" not in data
        assert set(data["reference"]) >= {"n_valid", "mean", "median", "p90", "min", "max"}


def test_logs_card_matches_spec_and_records(env):
    variant, snapshot, specs, call = env
    text, spec = card(variant, "logs"), specs["query_logs"]
    properties = spec.parameters["properties"]
    maximum = properties["max_groups"]["maximum"]
    assert re.search(r"hasta %d con max_groups" % maximum, text)
    assert re.search(r"(hasta|máximo) %d con max_groups" % maximum, spec.description)  # sin contradicción
    assert "por defecto" in text and re.search(r"\b10 (grupos|plantillas) por defecto", spec.description)
    assert re.search(r"\b10 (grupos|plantillas) por defecto", text)
    has_severity = bool(properties.get("severity", {}).get("enum"))
    assert has_severity == ("severidad (severity)" in text)
    assert (not has_severity) == ("No contiene severidad" in text)
    assert "severity" in properties or variant == "rcaeval"
    records = call("query_logs", {"service": service_with(snapshot, "logs"), "phase": "POST", "max_groups": 3})
    if variant is None:
        group = records[0]["data"]["groups"][0]
        assert {"count", "first", "last", "example"} <= set(group) and "primera y última aparición" in text
    else:
        assert all(set(r["data"]) == {"reference", "analysis"} for r in records)
        assert "No contiene severidad, primera ni última aparición, ni ejemplos" in text


def test_traces_card_matches_records(env):
    variant, snapshot, _, call = env
    records = call("query_traces", {})
    text = card(variant, "traces")
    if variant is None:
        edges = [r["data"]["edge"] for r in records if "edge" in r.get("data", {})]
        assert edges and {"source", "target", "operation"} <= set(edges[0])
        assert {"count", "error_count", "p50_ms", "p90_ms"} <= set(edges[0]["PRE"])
        assert any(e["source"] == "__root__" for e in edges) and "__root__" in text and "milisegundos" in text
    else:
        perspectives = {(r.get("relation") or {}).get("perspective") for r in records}
        assert {"client", "server", None} <= perspectives
        assert all("status_counts" in r["data"]["reference"] for r in records if "reference" in r["data"])
        for phrase in ("relation.perspective", "status_counts", "client", "server", "sin emparejar",
                       "unidades no certificadas"):
            assert phrase in text


def test_k8s_and_ip_cards_match_collection(env):
    variant, snapshot, _, call = env
    service = snapshot["services"][0]
    state = call("get_k8s_state", {"service": service})[0]["data"]
    if variant is None:
        assert "pods" in state and "events_grouped" in state and "No recolectada" not in card(variant, "k8s")
        assert snapshot.get("ips") and "No recolectada" not in card(variant, "ip")
    else:
        assert state["status"] == "not_collected" and card(variant, "k8s").startswith("### Kubernetes\n- No recolectada")
        assert not snapshot.get("ips") and "No recolectada" in card(variant, "ip")
        ip = call("resolve_ip", {"ip": "10.0.0.1"})[0]["data"]
        assert ip["status"] == "not_collected"
