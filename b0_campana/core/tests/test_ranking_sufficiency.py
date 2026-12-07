import copy

import pytest

from rca_b0.ranking import validate_decision
from rca_b0.rules import evaluate_catalog
from p72_synthetic import change_parameters, profile
from p72b_synthetic import decide, decision_fixture, dependencies


def test_single_instrumented_intrinsic_property_selects_with_full_premises(tmp_path):
    f = decision_fixture(tmp_path/'capture')
    out = decide(f)
    a = out['analytical']
    candidate, = a['candidate_services']
    assert a['selected_service'] == candidate['service_key']
    assert candidate['display_name'] == 'service-a'
    assert candidate['sufficient'] and all(c['state'] == 'satisfied' for c in candidate['conditions'])
    assert candidate['provenance_group_count'] == 1  # not an obligatory multimodal rule
    assert a['abstention_reason'] is None and a['selection_evidence_refs']
    assert a['fault_family'] == 'unknown' and a['mechanism_claim_status'] == 'not_established'
    validate_decision(out, f['rule_run'], f['policy'], **dependencies(f))


@pytest.mark.parametrize('names', [('service-a', 'service-z'), ('service-z', 'service-a')])
def test_sufficient_tie_never_resolved_by_names_counts_or_top_k(tmp_path, names):
    f = decision_fixture(tmp_path/'capture', states={n: (1., 3., 5., 7.) for n in names}, intrinsic=names)
    f['policy']['top_k'] = 1
    a = decide(f)['analytical']
    assert a['selected_service'] is None and a['abstention_reason'] == 'SUBSTANTIVE_TIE'
    assert sum(c['sufficient'] for c in a['candidate_services']) == 2
    assert a['presentation']['ranking_truncated']
    assert a['presentation']['tie_group_cut'] == 'sufficient_localization_hypothesis'
    assert a['presentation']['complete_group_sizes']['sufficient_localization_hypothesis'] == 2


@pytest.mark.parametrize('status', ['proposed', 'unresolved'])
def test_unverified_observed_identity_is_exploratory_even_with_witness(tmp_path, status):
    f = decision_fixture(tmp_path/'capture', identity_status=status)
    a = decide(f)['analytical']
    assert a['selected_service'] is None
    assert a['candidate_services'][0]['service_key'] is None
    assert a['candidate_services'][0]['selection_status'] == 'exploratory'
    assert a['candidate_services'][0]['identity_status'] != 'verified'


def test_anomaly_and_positive_predicate_without_instrument_contract_cannot_localize(tmp_path):
    f = decision_fixture(tmp_path/'capture', intrinsic=())
    a = decide(f)['analytical']
    assert a['selected_service'] is None
    assert a['abstention_reason'] == 'CRITICAL_PREMISE_UNVERIFIED'
    assert a['candidate_services'][0]['priority_group'] == 'local_observation_only'


def test_minimum_is_explicit_not_manufactured_from_two_rules_or_modalities(tmp_path):
    f = decision_fixture(tmp_path/'capture', equivalents=4)
    f['policy']['minimum_independent_support'] = 2
    a = decide(f)['analytical']
    assert a['selected_service'] is None
    assert a['candidate_services'][0]['provenance_group_count'] == 1


def test_refutation_invalidates_critical_support_not_counterbalanced_by_more_findings(tmp_path):
    f = decision_fixture(tmp_path/'capture', refute=True)
    a = decide(f)['analytical']
    assert a['selected_service'] is None
    c = a['candidate_services'][0]
    assert c['excluded_finding_refs'] and not c['sufficient']
    assert set(c['excluded_finding_refs']).isdisjoint(c['finding_refs'])
    assert any(x['condition'] == 'material_contradictions' and x['state'] == 'not_satisfied' for x in c['conditions'])
    assert a['invalidations_applied'] == f['rule_run']['analytical']['invalidations']


def test_consumer_latency_and_secondary_large_change_do_not_resolve_interaction(tmp_path):
    f = decision_fixture(tmp_path/'capture', states={'service-a': (1., 3., 500., 700.), 'service-b': (1., 3., 5., 7.)},
                         intrinsic=('service-b',), traces=True)
    a = decide(f)['analytical']
    assert a['selected_service'] is None and 'ORIGIN_AMBIGUOUS' in a['abstention_reasons']
    assert any(x['kind'] == 'unresolved_origin_component' and x['state'] == 'open' for x in a['alternatives'])
    assert all(c['selection_status'] != 'selected' for c in a['candidate_services'])


def test_secondary_larger_resource_effect_never_beats_specific_intrinsic_witness(tmp_path):
    f = decision_fixture(tmp_path/'capture', states={'service-a': (1., 3., 500., 700.), 'service-b': (1., 3., 5., 7.)}, intrinsic=('service-b',))
    a = decide(f)['analytical']
    selected = next(c for c in a['candidate_services'] if c['service_key'] == a['selected_service'])
    assert selected['display_name'] == 'service-b'


def test_selection_budget_cannot_hide_missing_indispensable_premises(tmp_path):
    f = decision_fixture(tmp_path/'capture')
    f['policy']['max_selection_references'] = 1
    a = decide(f)['analytical']
    assert a['selected_service'] is None and a['abstention_reason'] == 'OUTPUT_PREMISES_INCOMPLETE'
    assert not a['selection_evidence_refs'] and a['candidate_services'][0]['sufficient']


@pytest.mark.parametrize('roles,protocol,unit', [(False, False, 'unknown'), (True, False, 'ms'), (True, True, 'unknown')])
def test_missing_semantics_do_not_create_localization_rpc_or_physical_loss(tmp_path, roles, protocol, unit):
    f = decision_fixture(tmp_path/'capture', states={}, intrinsic=(), traces=True, roles=roles, protocol=protocol, duration_unit=unit)
    a = decide(f)['analytical']
    assert a['selected_service'] is None
    assert a['fault_family'] == 'unknown' and a['mechanism_claim_status'] == 'not_established'
    assert a['non_support_evaluations']
    if not roles:
        assert all(l['level'] < 4 for l in f['rule_run']['analytical']['correlations'])


def test_empty_valid_capture_has_no_invented_service_or_normality(tmp_path):
    f = decision_fixture(tmp_path/'capture', states={}, intrinsic=())
    a = decide(f)['analytical']
    assert not a['candidate_services'] and a['selected_service'] is None
    assert a['abstention_reason'] == 'NO_SUFFICIENT_CANDIDATE'


def test_only_l2_context_never_localizes_an_endpoint(tmp_path):
    f = decision_fixture(tmp_path/'capture', states={}, intrinsic=(), traces=True, roles=False, protocol=False)
    a = decide(f)['analytical']
    assert a['selected_service'] is None
    assert all(not c['sufficient'] for c in a['candidate_services'])
    assert all(not c['witnesses'] for c in a['candidate_services'])


def test_no_source_count_or_caveat_penalty_for_redundant_instrumentation(tmp_path):
    a = decide(decision_fixture(tmp_path/'one'))['analytical']
    b = decide(decision_fixture(tmp_path/'two', logs=500))['analytical']
    assert next(c for c in a['candidate_services'] if c['service_key'] == a['selected_service'])['display_name'] == 'service-a'
    assert next(c for c in b['candidate_services'] if c['service_key'] == b['selected_service'])['display_name'] == 'service-a'
    assert len(b['candidate_services']) == 1


def test_valid_non_trigger_is_not_health_refutation_or_impact_support(tmp_path):
    f = decision_fixture(tmp_path/'capture', states={'service-a': (1., 3., 1., 3.)}, intrinsic=())
    a = decide(f)['analytical']
    assert a['abstention_reason'] == 'NO_SUFFICIENT_CANDIDATE'
    assert a['candidate_services'][0]['priority_group'] == 'observed_only'
    assert a['candidate_services'][0]['finding_refs'] == []
    assert not a['observable_class']
    assert any(e['outcome'] == 'not_triggered' for e in a['non_support_evaluations'])


@pytest.mark.parametrize('roles,unit,expected_rpc', [(True, 'ms', True), (False, 'ms', False), (True, 'unknown', False)])
def test_rpc_contrast_keeps_real_hito1_eligibility_and_never_becomes_own_support(tmp_path, roles, unit, expected_rpc):
    f = decision_fixture(tmp_path/'capture', states={}, intrinsic=(), traces=True, roles=roles, duration_unit=unit)
    cfg = copy.deepcopy(f['rule_configuration'])
    cfg['profiles'].append(profile('R-PS', 'client_change_server_equivalent',
        dict(**change_parameters(), min_paired_fraction=1., equivalence_tolerance=0.), 'rpc-contrast'))
    run = evaluate_catalog(f['catalog'], cfg, f['semantic_registry'], input_origin='synthetic')
    a = decide(f, rule_run=run, rule_configuration=cfg)['analytical']
    assert a['selected_service'] is None
    assert any('rpc' in c['support_classes'] for c in a['candidate_services']) == expected_rpc
    assert all(not c['sufficient'] and 'local' not in c['support_classes'] for c in a['candidate_services'])
    if not expected_rpc:
        assert any(e['eligibility'] == 'not_assessable' for e in a['non_support_evaluations'])
