import ast
import copy
import hashlib
import json
from pathlib import Path
import random
import subprocess
import sys

import pytest

from rca_b0.fact_catalog import load_catalog_bytes, validate_catalog
from rca_b0.ranking import evaluate_decision
from rca_b0.rule_models import digest
from rca_b0.rules import evaluate_catalog
from p72_synthetic import configuration, profile, refresh
from p72b_synthetic import POLICY, decide, decision_fixture


def test_decision_repeat_is_exact_and_inputs_are_not_mutated(tmp_path):
    f = decision_fixture(tmp_path/'capture')
    before = copy.deepcopy({k: v for k, v in f.items() if k != 'catalog'})
    one = decide(f)
    assert decide(f) == one
    assert before == {k: v for k, v in f.items() if k != 'catalog'}


@pytest.mark.parametrize('seed', [0, 17, 91])
def test_permutation_of_rule_run_profiles_registries_policy_is_analytic_invariant(tmp_path, seed):
    f = decision_fixture(tmp_path/'capture', states={'service-a': (1., 3., 5., 7.), 'service-z': (1., 3., 5., 7.)}, intrinsic=('service-a', 'service-z'))
    second_template = copy.deepcopy(f['policy']['witness_templates'][0])
    second_template['template_id'] = 'second-explicit-template'
    f['policy']['witness_templates'].append(second_template)
    expected = decide(f)
    rng = random.Random(seed)
    for key in ('entities', 'correlations', 'evaluations', 'findings', 'invalidations', 'correlation_limitations'):
        rng.shuffle(f['rule_run']['analytical'][key])
    rng.shuffle(f['rule_configuration']['profiles'])
    rng.shuffle(f['semantic_registry']['entries'])
    rng.shuffle(f['semantic_registry']['proofs'])
    rng.shuffle(f['policy']['witness_templates'])
    got = decide(f)
    assert got['analytical'] == expected['analytical']
    assert got['analytical_sha256'] == expected['analytical_sha256']


def test_fact_permutation_keeps_analytics_with_transport_hash_distinction(tmp_path):
    f = decision_fixture(tmp_path/'capture')
    expected = decide(f)
    doc, audit, raw = copy.deepcopy(f['inputs'])
    doc['facts'].reverse()
    refresh(doc, audit)
    catalog = validate_catalog(doc, audit, raw)
    run = evaluate_catalog(catalog, f['rule_configuration'], f['semantic_registry'], input_origin='synthetic')
    got = decide(f, rule_run=run, catalog=catalog)
    assert got['analytical'] == expected['analytical']
    assert got['audit']['input_audit_sha256'] != expected['audit']['input_audit_sha256']


@pytest.mark.parametrize('name', ['service-a', 'service-z', 'frontendservice'])
def test_renaming_a_service_does_not_change_selection_eligibility(tmp_path, name):
    f = decision_fixture(tmp_path/'capture', states={name: (1., 3., 5., 7.)}, intrinsic=(name,))
    a = decide(f)['analytical']
    assert len(a['candidate_services']) == 1
    assert a['candidate_services'][0]['sufficient']
    assert a['selected_service'] == a['candidate_services'][0]['service_key']


def test_frontend_and_frontendservice_do_not_fuse_lexically(tmp_path):
    names = ('frontend', 'frontendservice')
    f = decision_fixture(tmp_path/'capture', states={n: (1., 3., 5., 7.) for n in names}, intrinsic=names)
    a = decide(f)['analytical']
    assert len(a['candidate_services']) == 2
    assert a['abstention_reason'] == 'SUBSTANTIVE_TIE'


def test_proposed_alias_across_modalities_does_not_fuse_or_double_independence(tmp_path):
    f = decision_fixture(tmp_path/'capture', identity_status='proposed', logs=2)
    a = decide(f)['analytical']
    assert len(a['candidate_services']) == 2
    assert all(c['service_key'] is None for c in a['candidate_services'])
    assert a['selected_service'] is None


def test_irrelevant_skipped_optional_and_valid_negative_are_not_votes(tmp_path):
    f = decision_fixture(tmp_path/'capture')
    cfg = copy.deepcopy(f['rule_configuration'])
    cfg['profiles'].append(profile('R-LA', 'N', {}, 'optional-incomplete', required=False))
    run = evaluate_catalog(f['catalog'], cfg, f['semantic_registry'], input_origin='synthetic')
    a = decide(f, rule_run=run, rule_configuration=cfg)['analytical']
    assert a['selected_service'] is not None
    assert any(e['outcome'] == 'skipped_optional' for e in a['non_support_evaluations'])
    assert all(c['state'] == 'satisfied' for c in a['candidate_services'][0]['conditions'])


@pytest.mark.parametrize('name', ['positive', 'degraded'])
def test_existing_hito1_synthetic_examples_integrate_without_promoting_them(tmp_path, name):
    folder = Path(__file__).parents[1]/'reports/P7_2_A/examples'/name
    def load(filename):
        return json.loads((folder/filename).read_text(encoding='utf-8'))
    fb, ab = (folder/'facts.json').read_bytes(), (folder/'extraction_audit.json').read_bytes()
    catalog = load_catalog_bytes(fb, ab, (folder/'input/run_manifest.json').read_bytes(), facts_sha256=hashlib.sha256(fb).hexdigest(),
                                audit_sha256=hashlib.sha256(ab).hexdigest(), max_artifact_bytes=2_000_000)
    a = evaluate_decision(load('rule_run.json'), POLICY, catalog=catalog, rule_configuration=load('configuration.json'),
                          semantic_registry=load('semantic_registry.json'), technical_contracts={}, input_origin='synthetic')['analytical']
    assert a['selected_service'] is None
    assert all(c['identity_status'] == 'unresolved' and not c['sufficient'] for c in a['candidate_services'])


def test_pure_evaluation_and_semantic_replay_perform_no_filesystem_or_network_io(tmp_path, monkeypatch):
    import builtins
    import os
    import socket
    from rca_b0.ranking import validate_decision
    from p72b_synthetic import dependencies
    f = decision_fixture(tmp_path/'capture')
    def denied(*args, **kwargs):
        raise AssertionError('Unexpected I/O inside pure decision boundary')
    monkeypatch.setattr(builtins, 'open', denied)
    monkeypatch.setattr(Path, 'open', denied)
    monkeypatch.setattr(os, 'open', denied)
    monkeypatch.setattr(socket, 'socket', denied)
    out = decide(f)
    validate_decision(out, f['rule_run'], f['policy'], **dependencies(f))
    assert out['analytical']['selected_service']


def test_optimized_python_has_identical_analytics_and_enforces_integrity(tmp_path):
    f = decision_fixture(tmp_path/'capture')
    # Pinned in-memory payload serialized by the authorized test launcher only.
    doc, audit, raw = f['inputs']
    payload = {k: f[k] for k in ('rule_run', 'policy', 'rule_configuration', 'semantic_registry', 'technical_contracts')}
    payload['facts'], payload['audit'], payload['manifest_hex'] = doc, audit, raw.hex()
    path = tmp_path/'snapshot.json'
    path.write_text(json.dumps(payload), encoding='utf-8')
    code = '''import json,sys
from rca_b0.fact_catalog import validate_catalog
from rca_b0.ranking import evaluate_decision
from rca_b0.errors import BundleError
p=json.load(open(sys.argv[1],encoding='utf-8'))
c=validate_catalog(p.pop('facts'),p.pop('audit'),bytes.fromhex(p.pop('manifest_hex')))
kw=dict(catalog=c,rule_configuration=p['rule_configuration'],semantic_registry=p['semantic_registry'],technical_contracts=p['technical_contracts'],input_origin='synthetic')
r=evaluate_decision(p['rule_run'],p['policy'],**kw)
print(r['analytical_sha256'])
p['rule_run']['analytical']['findings'][0]['finding_id']='invalid'
try: evaluate_decision(p['rule_run'],p['policy'],**kw)
except BundleError: print('INTEGRITY_ENFORCED')
else: raise SystemExit('validation bypassed')
'''
    got = subprocess.run([sys.executable, '-O', '-B', '-c', code, str(path)], capture_output=True, text=True)
    assert got.returncode == 0, got.stderr
    assert got.stdout.splitlines() == [decide(f)['analytical_sha256'], 'INTEGRITY_ENFORCED']


def test_new_runtime_contains_no_assert_eval_private_import_or_observation_io():
    import rca_b0
    root = Path(rca_b0.__file__).parent
    for name in ('decision_input.py', 'ranking_policy.py', 'ranking.py'):
        tree = ast.parse((root/name).read_text(encoding='utf-8'))
        assert not any(isinstance(n, ast.Assert) for n in ast.walk(tree))
        for n in ast.walk(tree):
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Name):
                assert n.func.id not in ('eval', 'exec', '__import__', 'open')
            if isinstance(n, ast.ImportFrom):
                assert not (n.module or '').startswith(('evaluator_private', 'experiment_controller'))
