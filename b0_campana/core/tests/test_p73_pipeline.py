import copy
import json
from pathlib import Path
import subprocess
import sys

import pytest

from rca_b0.errors import BundleError
from rca_b0.final_contracts import PUBLIC_SCHEMA_SHA256
from rca_b0.launcher import run_pipeline
from rca_b0.publishing import verify_published
from p73_synthetic import EXPORT, evaluate, fixture, load_output


@pytest.mark.parametrize('scenario,reason', [('selection', None), ('tie', 'SUBSTANTIVE_TIE'),
    ('insufficiency', 'CRITICAL_PREMISE_UNVERIFIED'), ('contradiction', 'NO_SUFFICIENT_CANDIDATE'),
    ('event_bridge', 'ORIGIN_AMBIGUOUS'), ('missing', 'NO_SUFFICIENT_CANDIDATE')])
def test_actual_pipeline_every_synthetic_scenario_and_publication(tmp_path, scenario, reason):
    f, config, source, settings, destination = fixture(tmp_path/'capture', scenario)
    expected = evaluate(f, config)
    receipt = run_pipeline(source, settings, destination, synthetic_only=True)
    out = load_output(destination)
    assert out['diagnosis']['abstention_reason'] == reason
    assert out['diagnosis']['selected_service'] == expected['ranking_decision']['analytical']['selected_service']
    assert out['ranking_decision'] == expected['ranking_decision']
    assert out['run_report']['llm_calls'] == out['run_report']['llm_tokens'] == 0
    assert out['run_report']['schema_hashes']['evidence'] == PUBLIC_SCHEMA_SHA256
    assert out['cross_reference_audit']['all_references_resolve']
    assert receipt['analytical_sha256'] == expected['analytical_sha256']
    assert len(verify_published(destination)['files']) == 9
    kube = next(s for s in out['evidence_package']['signal_availability'] if s['source'] == 'kubernetes')
    assert kube['status'] in ('not_collected', 'unknown')
    if scenario == 'missing': assert not out['evidence_package']['evidences']
    if scenario == 'tie':
        assert out['diagnosis']['presentation']['ranking_truncated']
        assert len(out['diagnosis']['candidate_services']) == 2


@pytest.mark.parametrize('scenario', ['selection', 'tie', 'event_bridge', 'missing'])
def test_cli_end_to_end_uses_the_same_library(tmp_path, scenario):
    f, config, source, settings, destination = fixture(tmp_path/'capture', scenario)
    result = subprocess.run([sys.executable, '-I', '-B', '-m', 'rca_b0', 'run', '--input-root', str(source),
        '--configuration-root', str(settings), '--output-root', str(destination), '--synthetic-only'], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)['status'] == 'COMPLETED'
    out = load_output(destination)
    assert out['diagnosis'] == evaluate(f, config)['diagnosis']
    assert verify_published(destination)


def test_normal_reexecution_separates_analytics_from_measured_performance(tmp_path):
    f, config, source, settings, destination = fixture(tmp_path/'capture')
    first = run_pipeline(source, settings, destination, synthetic_only=True)
    other = tmp_path/'second_output'
    second = run_pipeline(source, settings, other, synthetic_only=True)
    one, two = load_output(destination), load_output(other)
    assert first['analytical_sha256'] == second['analytical_sha256']
    for name in ('facts', 'rule_run', 'ranking_decision', 'evidence_package', 'evidence_audit', 'diagnosis'):
        assert one[name] == two[name]
    for out in (one, two):
        resources = out['run_report']['resources']
        assert resources['wall_seconds'] >= 0 and resources['cpu_seconds'] >= 0
        assert resources['monetary_cost'] is None
        assert 'run_report.json' not in out['run_report']['outputs']


def test_pure_pipeline_denies_hidden_io_and_does_not_mutate_inputs(tmp_path, monkeypatch):
    import builtins
    import os
    import socket
    f, config, *_ = fixture(tmp_path/'capture')
    before = copy.deepcopy((f['inputs'], config))
    def denied(*args, **kwargs): raise AssertionError('Hidden I/O in pure finalization')
    monkeypatch.setattr(builtins, 'open', denied)
    monkeypatch.setattr(Path, 'open', denied)
    monkeypatch.setattr(os, 'open', denied)
    monkeypatch.setattr(socket, 'socket', denied)
    assert evaluate(f, config)['diagnosis']['selected_service']
    assert (f['inputs'], config) == before


def test_sources_are_read_once_not_inspected_then_reopened(tmp_path, monkeypatch):
    from rca_b0.access import BundleAccess
    _, _, source, settings, destination = fixture(tmp_path/'capture', 'event_bridge')
    calls = []
    original = BundleAccess.source_bytes
    def watched(self, descriptor, maximum):
        calls.append(descriptor['alias'])
        return original(self, descriptor, maximum)
    monkeypatch.setattr(BundleAccess, 'source_bytes', watched)
    run_pipeline(source, settings, destination, synthetic_only=True)
    assert len(calls) == len(set(calls)) == 2


def test_no_real_mode_even_if_flags_or_policy_tags_are_changed(tmp_path):
    _, config, source, settings, destination = fixture(tmp_path/'capture')
    with pytest.raises(BundleError, match='SYNTHETIC_ONLY_REQUIRED'):
        run_pipeline(source, settings, destination, synthetic_only=False)
    assert not destination.exists()
