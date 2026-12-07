"""Ruta RCAEval: aditiva, sin efecto sobre los casos del exportador propio."""

import json
import shutil
from pathlib import Path

import pytest

from rca_gpt.case import load_case_snapshot, prepare_case
from rca_gpt.fichas import compose_b1
from rca_gpt.io import ROOT
from rca_gpt.offline import TOOL_DESCRIPTIONS, is_offline_snapshot, prompt_variant
from rca_gpt.paging import MAX_GROUPS, PAGE_NOTE, PAGED_TOOLS
from rca_gpt.p1.prepare import load_prepared_p1, prepare_p1
from rca_gpt.p1.prompts import ROLES, compose_prompt, prompt_hashes
from rca_gpt.p1.session import RoleToolSession
from rca_gpt.tools import B1ToolSession

CASE = ROOT.parent / "fixtures_rcaeval" / "case-0013"
pytestmark = pytest.mark.skipif(not CASE.is_dir(), reason="caso RCAEval convertido ausente")


@pytest.fixture
def workdir():
    path = ROOT / "local-validation" / "pytest-rcaeval"
    shutil.rmtree(path, ignore_errors=True)
    yield path
    shutil.rmtree(path, ignore_errors=True)


def test_variant_changes_only_the_source_cards():
    # Fichas por conjunto de datos (C1, C2, C5): todos los roles cambian, pero solo en sus fichas.
    base, variant = prompt_hashes()["composed"], prompt_hashes("rcaeval")["composed"]
    assert all(base[role] != variant[role] for role in ROLES)
    assert "latency-50" in compose_prompt("metrics", "rcaeval") and "cpu_cores" not in compose_prompt("metrics", "rcaeval")
    assert "status_counts" in compose_prompt("traces", "rcaeval") and "status_counts" not in compose_prompt("traces")
    assert compose_prompt("metrics") == compose_prompt("metrics", None)
    with pytest.raises(ValueError):
        compose_prompt("metrics", "otro")
    with pytest.raises(ValueError):
        compose_b1("otro")


def test_offline_snapshot_is_typed_and_has_no_kubernetes():
    snapshot = load_case_snapshot(CASE, case_id="case-0013")
    assert is_offline_snapshot(snapshot) and prompt_variant(snapshot) == "rcaeval"
    assert snapshot["kubernetes"] == {} and snapshot["ips"] == {}
    assert all(v["kubernetes"]["status"] == "not_collected" for v in snapshot["availability"].values())
    assert "PassthroughCluster" not in snapshot["services"]
    with pytest.raises(ValueError):
        load_case_snapshot(CASE, case_id="case-0014")


def test_sessions_serve_rcaeval_descriptions_and_k8s_not_collected(workdir):
    b1 = prepare_case(CASE, workdir / "b1", case_id="case-0013")
    p1 = prepare_p1(CASE, workdir / "p1", case_id="case-0013")
    context = json.loads((b1 / "agent/context.json").read_text(encoding="utf-8"))
    assert any("no incluye estado de Kubernetes" in note for note in context["notes"])
    with B1ToolSession(b1) as session:
        specs = {s["name"]: s for s in session.specifications}
        for name, text in TOOL_DESCRIPTIONS.items():
            if name in PAGED_TOOLS:
                text = text.replace("hasta 100", "hasta %d" % MAX_GROUPS) + PAGE_NOTE
            assert specs[name]["description"] == text
        assert "severity" not in specs["query_logs"]["parameters"]["properties"]  # C7
        state = session.call("get_k8s_state", {"service": "frontend"})
        assert state["records"][0]["data"]["status"] == "not_collected"
        metrics = session.call("query_metrics", {"service": "frontend", "metrics": ["latency-90"]})
        assert metrics["citable_ids"] and metrics["records"][0]["data"]["name"] == "frontend_latency-90"
    _, _, snapshot, receipt = load_prepared_p1(p1)
    assert receipt["prompt_sha256"] == prompt_hashes("rcaeval")["composed"]
    assert "latency-50" in (p1 / "agents/metrics/prompt.md").read_text(encoding="utf-8")
    assert (p1 / "agents/logs/prompt.md").read_text(encoding="utf-8").startswith(compose_prompt("logs", "rcaeval"))
    assert (b1 / "agent/prompt.md").read_text(encoding="utf-8").startswith(compose_b1("rcaeval") + "\nContexto del caso:")
    with RoleToolSession(p1, "k8s") as session:
        assert session.call("get_k8s_state", {"service": "cartservice"})["records"][0]["data"]["status"] == "not_collected"
