import copy

import pytest

from rca_b0.fact_catalog import validate_catalog
from rca_b0.errors import BundleError
from rca_b0.rule_models import digest
from rca_b0.rules import evaluate_catalog
from p72_synthetic import refresh
from p72b_synthetic import bind_document, decide, decision_fixture


def test_thousands_of_exact_findings_are_transport_duplicates_not_votes(tmp_path):
    f = decision_fixture(tmp_path/'capture')
    first = decide(f)
    duplicated = copy.deepcopy(f['rule_run'])
    item = next(x for x in duplicated['analytical']['findings'] if x['family'] == 'R-LA')
    duplicated['analytical']['findings'] += [copy.deepcopy(item) for _ in range(2000)]
    second = decide(f, rule_run=duplicated)
    assert first['analytical'] == second['analytical']
    assert first['analytical_sha256'] == second['analytical_sha256']
    assert second['audit']['exact_duplicates_ignored']['findings'] == 2000
    assert second['audit']['input_document_sha256'] != first['audit']['input_document_sha256']


def test_equivalent_rule_profiles_consolidate_claims_and_facts(tmp_path):
    f = decision_fixture(tmp_path/'capture', equivalents=5)
    a = decide(f)['analytical']
    redundant = [g for g in a['deduplication_groups'] if g['layer'] == 'claim' and g['input_count'] == 5]
    assert len(redundant) == 1 and redundant[0]['unique_count'] == 1
    assert any(g['layer'] == 'fact' and g['input_count'] >= 5 and g['unique_count'] == 1 for g in a['deduplication_groups'])
    assert a['candidate_services'][0]['provenance_group_count'] == 1
    assert len(a['candidate_services'][0]['witnesses']) == 1


def test_exact_fact_duplicates_preserve_decision_analytics_but_transport_is_honest(tmp_path):
    f = decision_fixture(tmp_path/'capture')
    first = decide(f)
    doc, audit, raw = copy.deepcopy(f['inputs'])
    doc['facts'] += [copy.deepcopy(doc['facts'][0]) for _ in range(20)]
    audit['analytical_sha256'] = digest(doc)
    catalog = validate_catalog(doc, audit, raw)
    run = evaluate_catalog(catalog, f['rule_configuration'], f['semantic_registry'], input_origin='synthetic')
    second = decide(f, rule_run=run, catalog=catalog)
    assert first['analytical'] == second['analytical']
    assert run['audit']['exact_fact_duplicates_ignored'] == 20
    assert first['audit']['input_audit_sha256'] != second['audit']['input_audit_sha256']


def test_verified_event_bridge_groups_logs_and_trace_population_once(tmp_path):
    f = decision_fixture(tmp_path/'capture', states={}, intrinsic=(), traces=True, logs=1000, event_bridge=True)
    a = decide(f)['analytical']
    events = [g for g in a['deduplication_groups'] if g['layer'] == 'event']
    assert len(events) == 1 and len(events[0]['member_refs']) == 2
    assert events[0]['proof_refs'] and events[0]['unique_count'] == 1
    assert events[0]['independence_status'] == 'same_event_not_independent_votes'
    assert a['selected_service'] is None


def test_cross_modality_without_bridge_is_not_same_event_or_independent_votes(tmp_path):
    f = decision_fixture(tmp_path/'capture', states={}, intrinsic=(), traces=True, logs=1000)
    a = decide(f)['analytical']
    assert not any(g['layer'] == 'event' for g in a['deduplication_groups'])
    assert a['not_mergeable_fact_refs']
    assert all(c['provenance_group_count'] == 0 for c in a['candidate_services'])
    assert 'independence_unknown' in a['independence_status']


def test_refuting_one_scope_does_not_remove_another_supported_owner(tmp_path):
    f = decision_fixture(tmp_path/'capture', states={'service-a': (1., 3., 5., 7.), 'service-b': (1., 3., 8., 10.)},
                         intrinsic=('service-a', 'service-b'), refute=True)
    a = decide(f)['analytical']
    selected = next(c for c in a['candidate_services'] if c['service_key'] == a['selected_service'])
    assert selected['display_name'] == 'service-b'
    assert next(c for c in a['candidate_services'] if c['display_name'] == 'service-a')['excluded_finding_refs']


def test_duplicate_refutations_count_one_premise_not_two_penalties(tmp_path):
    f = decision_fixture(tmp_path/'capture', refute=True)
    cfg = copy.deepcopy(f['rule_configuration'])
    p = copy.deepcopy(next(p for p in cfg['profiles'] if p['family'] == 'R-HC' and p['variant'] == 'refutation'))
    p['rule_id'] = 'second-refutation'
    cfg['profiles'].append(p)
    run = evaluate_catalog(f['catalog'], cfg, f['semantic_registry'], input_origin='synthetic')
    a = decide(f, rule_run=run, rule_configuration=cfg)['analytical']
    groups = [g for g in a['deduplication_groups'] if g['layer'] == 'contradiction']
    assert len(groups) == 1 and groups[0]['input_count'] == 2 and groups[0]['unique_count'] == 1
    assert a['selected_service'] is None


@pytest.mark.parametrize('mode', ['trace_id', 'span_id', 'count', 'sample_digest', 'missing_population', 'missing_log_ids'])
def test_event_bridge_requires_complete_ids_and_exact_factual_populations(tmp_path, mode):
    f = decision_fixture(tmp_path/'capture', states={}, intrinsic=(), traces=True, logs=2, event_bridge=True,
                         event_ids=mode != 'missing_log_ids')
    ref, doc = next(iter(f['technical_contracts'].items()))
    if mode == 'trace_id': doc['id_binding']['trace_id'] = 'another-trace'
    elif mode == 'span_id': doc['id_binding']['span_id'] = 'another-span'
    elif mode == 'count': doc['population_bindings'][0]['record_count'] += 1
    elif mode == 'sample_digest': doc['population_bindings'][0]['selection_sha256'] = '0'*64
    elif mode == 'missing_population': doc['population_bindings'].pop()
    entry = next(e for e in f['semantic_registry']['entries'] if ref in e['proof_refs'])
    f['technical_contracts'].clear()
    bind_document(f['semantic_registry'], entry, doc, f['technical_contracts'])
    f['rule_run'] = evaluate_catalog(f['catalog'], f['rule_configuration'], f['semantic_registry'], input_origin='synthetic')
    with pytest.raises(BundleError, match='DECISION_EVENT_BRIDGE_UNVERIFIED'):
        decide(f)


@pytest.mark.parametrize('accredited', [False, True])
def test_two_provenance_groups_need_explicit_reciprocal_contract_not_two_signals(tmp_path, accredited):
    f = decision_fixture(tmp_path/'capture', extra_signals={'service-a_other': (1., 3., 5., 7.)})
    f['policy']['minimum_independent_support'] = 2
    if accredited:
        old_docs = list(f['technical_contracts'].items())
        groups = [doc['provenance_group'] for _, doc in old_docs]
        f['technical_contracts'].clear()
        for ref, doc in old_docs:
            doc['independent_of'] = [g for g in groups if g != doc['provenance_group']]
            entry = next(e for e in f['semantic_registry']['entries'] if ref in e['proof_refs'])
            bind_document(f['semantic_registry'], entry, doc, f['technical_contracts'])
        f['rule_run'] = evaluate_catalog(f['catalog'], f['rule_configuration'], f['semantic_registry'], input_origin='synthetic')
    a = decide(f)['analytical']
    candidate, = a['candidate_services']
    if accredited:
        assert candidate['provenance_group_count'] == 2 and a['selected_service']
    else:
        assert candidate['provenance_group_count'] == 1 and a['selected_service'] is None
        assert any(c['condition'] == 'accredited_provenance_minimum' and c['state'] == 'unknown' for c in candidate['conditions'])


def test_different_statistics_are_not_collapsed_as_equivalent_claims(tmp_path):
    f = decision_fixture(tmp_path/'capture')
    cfg = copy.deepcopy(f['rule_configuration'])
    other = copy.deepcopy(next(p for p in cfg['profiles'] if p['family'] == 'R-LA'))
    other['rule_id'] = 'local-tail'
    other['parameters']['statistic'] = 'p90'
    cfg['profiles'].append(other)
    run = evaluate_catalog(f['catalog'], cfg, f['semantic_registry'], input_origin='synthetic')
    a = decide(f, rule_run=run, rule_configuration=cfg)['analytical']
    local_ids = {x['finding_id'] for x in run['analytical']['findings'] if x['family'] == 'R-LA'}
    claims = [g for g in a['deduplication_groups'] if g['layer'] == 'claim' and set(g['member_refs']) & local_ids]
    assert len(local_ids) == len(claims) == 2
    assert a['candidate_services'][0]['provenance_group_count'] == 1


def test_different_detector_predicates_preserve_distinct_claims_without_extra_votes(tmp_path):
    f = decision_fixture(tmp_path/'capture')
    cfg = copy.deepcopy(f['rule_configuration'])
    other = copy.deepcopy(next(p for p in cfg['profiles'] if p['family'] == 'R-LA'))
    other['rule_id'] = 'different-predicate'
    other['parameters']['min_relative_effect'] = .25
    cfg['profiles'].append(other)
    run = evaluate_catalog(f['catalog'], cfg, f['semantic_registry'], input_origin='synthetic')
    a = decide(f, rule_run=run, rule_configuration=cfg)['analytical']
    local_ids = {x['finding_id'] for x in run['analytical']['findings'] if x['family'] == 'R-LA'}
    claims = [g for g in a['deduplication_groups'] if g['layer'] == 'claim' and set(g['member_refs']) & local_ids]
    assert len(claims) == 2
    assert a['candidate_services'][0]['provenance_group_count'] == 1
    assert a['selected_service']
