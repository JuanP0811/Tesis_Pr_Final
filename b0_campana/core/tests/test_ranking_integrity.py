import copy
import hashlib

import pytest

from rca_b0.decision_input import load_rule_run_bytes
from rca_b0.errors import BundleError
from rca_b0.models import canonical
from rca_b0.ranking import validate_decision
from rca_b0.rule_models import digest, identifier
from p72b_synthetic import bind_document, decide, decision_fixture, dependencies


@pytest.mark.parametrize('field', ['minimum_independent_support', 'witness_templates', 'top_k', 'max_selection_references', 'approval_status'])
def test_missing_required_policy_field_is_technical_error(tmp_path, field):
    f = decision_fixture(tmp_path/'capture')
    del f['policy'][field]
    with pytest.raises(BundleError, match='CONFIG_INCOMPLETE'):
        decide(f)


@pytest.mark.parametrize('field,value', [('top_k', True), ('minimum_independent_support', 0),
    ('max_selection_references', -1), ('strategy', 'weighted'), ('comparison_policy', 'alphabetic'),
    ('required', False), ('enabled', False), ('purpose', 'auto')])
def test_invalid_policy_is_not_scientific_abstention(tmp_path, field, value):
    f = decision_fixture(tmp_path/'capture')
    f['policy'][field] = value
    with pytest.raises(BundleError, match='CONFIG_INVALID'):
        decide(f)


@pytest.mark.parametrize('mode', ['pending_policy', 'pending_template', 'fake_approval', 'wrong_origin', 'duplicate_template', 'free_predicate'])
def test_fixture_success_does_not_authorize_real_analysis(tmp_path, mode):
    f = decision_fixture(tmp_path/'capture')
    kw = {}
    if mode == 'pending_policy': f['policy']['approval_status'] = 'pending_approval'
    elif mode == 'pending_template': f['policy']['witness_templates'][0]['approval_status'] = 'pending_approval'
    elif mode == 'fake_approval':
        f['policy'].update(purpose='approved_analysis', approval_status='approved')
        f['policy']['witness_templates'][0]['approval_status'] = 'approved'
    elif mode == 'wrong_origin': kw['input_origin'] = 'authorized_capture'
    elif mode == 'duplicate_template': f['policy']['witness_templates'].append(copy.deepcopy(f['policy']['witness_templates'][0]))
    else: f['policy']['witness_templates'][0]['predicate'] = dict(op='eval', expression='True')
    with pytest.raises(BundleError):
        decide(f, **kw)


@pytest.mark.parametrize('mode', ['finding_id', 'fact_ref', 'proof_ref', 'entity', 'outcome', 'invalidation', 'config_hash', 'duplicate_conflict', 'registry_hash'])
def test_broken_rule_run_or_references_abort_instead_of_abstaining(tmp_path, mode):
    f = decision_fixture(tmp_path/'capture')
    run = copy.deepcopy(f['rule_run'])
    a = run['analytical']
    item = next(x for x in a['findings'] if x['family'] == 'R-LA')
    if mode == 'finding_id': item['finding_id'] = 'finding-'+'0'*64
    elif mode == 'fact_ref': item['factual_refs'] = ['fact-'+'0'*24]
    elif mode == 'proof_ref': item['provenance']['scoped_semantic_proof_refs'] = ['proof-'+'0'*64]
    elif mode == 'entity': a['entities'][0]['canonical_key'] = 'service-'+'0'*64
    elif mode == 'outcome': a['evaluations'][0]['outcome'] = 'invented'
    elif mode == 'invalidation': a['invalidations'].append(dict(finding_id=item['finding_id'], status='invalidated', contradiction_refs=[]))
    elif mode == 'config_hash': a['configuration_sha256'] = '0'*64
    elif mode == 'registry_hash': a['registry_sha256'] = '0'*64
    else:
        duplicate = copy.deepcopy(item)
        duplicate['value']['delta'] = 999
        a['findings'].append(duplicate)
    with pytest.raises(BundleError):
        decide(f, rule_run=run)


def test_even_rehashed_plausible_finding_requires_exact_rule_replay(tmp_path):
    f = decision_fixture(tmp_path/'capture')
    run = copy.deepcopy(f['rule_run'])
    item = next(x for x in run['analytical']['findings'] if x['family'] == 'R-LA')
    old = item['finding_id']
    item['value']['analysis'] = 999
    item['finding_id'] = identifier('finding-', {k: v for k, v in item.items() if k != 'finding_id'})
    for e in run['analytical']['evaluations']:
        if old in e['finding_refs']:
            e['finding_refs'] = [item['finding_id']]
            e['evaluation_id'] = identifier('evaluation-', {k: v for k, v in e.items() if k != 'evaluation_id'})
    with pytest.raises(BundleError, match='DECISION_RULE_RUN_REPLAY_MISMATCH'):
        decide(f, rule_run=run)


@pytest.mark.parametrize('place', ['policy', 'rule_run', 'registry', 'contract'])
def test_artificial_private_metadata_rejected_in_every_new_boundary(tmp_path, place):
    f = decision_fixture(tmp_path/'capture')
    target = f['policy'] if place == 'policy' else f['rule_run']['analytical']['findings'][0]['value'] if place == 'rule_run' else f['semantic_registry']['proofs'][0] if place == 'registry' else next(iter(f['technical_contracts'].values()))
    target['target_service'] = 'artificial-private-sentinel'
    with pytest.raises(BundleError, match='PRIVATE_METADATA'):
        decide(f)


@pytest.mark.parametrize('marker', ['evaluator_private/artificial.json', 'ground_truth', 're2ob_artificial_case'])
def test_revealing_strings_cannot_be_support(tmp_path, marker):
    f = decision_fixture(tmp_path/'capture')
    f['policy']['policy_id'] = marker
    with pytest.raises(BundleError, match='REVEALING_METADATA'):
        decide(f)


@pytest.mark.parametrize('mode', ['unknown_proof', 'changed_document', 'wrong_scope', 'wrong_predicate', 'remote_not_excluded'])
def test_technical_contract_binding_and_conservative_semantics(tmp_path, mode):
    f = decision_fixture(tmp_path/'capture')
    ref, doc = next(iter(f['technical_contracts'].items()))
    if mode == 'unknown_proof':
        f['technical_contracts']['proof-'+'0'*64] = f['technical_contracts'].pop(ref)
    elif mode == 'changed_document': doc['intrinsic_owner_only'] = False
    else:
        if mode == 'wrong_scope': doc['scope_key'] = 'comparison-'+'0'*64
        elif mode == 'wrong_predicate': doc['predicate_sha256'] = '0'*64
        else: doc['excludes_remote_outcomes'] = False
        entry = next(e for e in f['semantic_registry']['entries'] if ref in e['proof_refs'])
        f['technical_contracts'].clear()
        bind_document(f['semantic_registry'], entry, doc, f['technical_contracts'])
        from rca_b0.rules import evaluate_catalog
        f['rule_run'] = evaluate_catalog(f['catalog'], f['rule_configuration'], f['semantic_registry'], input_origin='synthetic')
    if mode in ('unknown_proof', 'changed_document', 'wrong_scope'):
        with pytest.raises(BundleError): decide(f)
    else:
        assert decide(f)['analytical']['selected_service'] is None


def test_pinned_bytes_loader_has_no_path_or_json_duplicate_escape(tmp_path):
    f = decision_fixture(tmp_path/'capture')
    raw = canonical(f['rule_run']).encode()
    assert load_rule_run_bytes(raw, sha256=hashlib.sha256(raw).hexdigest(), max_artifact_bytes=1_000_000) == f['rule_run']
    for bad, expected, limit in [(raw+b' ', hashlib.sha256(raw).hexdigest(), 1_000_000),
                                (raw, hashlib.sha256(raw).hexdigest(), 1),
                                (b'{"x":1,"x":2}', hashlib.sha256(b'{"x":1,"x":2}').hexdigest(), 1_000_000)]:
        with pytest.raises(BundleError):
            load_rule_run_bytes(bad, sha256=expected, max_artifact_bytes=limit)


@pytest.mark.parametrize('field', ['selected_service', 'candidate_services', 'selection_evidence_refs', 'policy_sha256'])
def test_output_rehash_does_not_bypass_semantic_validator(tmp_path, field):
    f = decision_fixture(tmp_path/'capture')
    out = decide(f)
    a = out['analytical']
    if field == 'selected_service': a[field] = 'service-'+'0'*64
    elif field == 'candidate_services': a[field][0]['sufficient'] = False
    elif field == 'selection_evidence_refs': a[field] = ['finding-'+'0'*64]
    else: a[field] = '0'*64
    out['analytical_sha256'] = digest(a)
    out['decision_id'] = identifier('decision-', a)
    with pytest.raises(BundleError, match='DECISION_REPLAY_MISMATCH'):
        validate_decision(out, f['rule_run'], f['policy'], **dependencies(f))
