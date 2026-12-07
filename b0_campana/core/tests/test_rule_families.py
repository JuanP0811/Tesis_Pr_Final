import copy

import pytest

from rca_b0.rules import evaluate_rules
from p72_synthetic import (metric_capture, trace_capture, registry_for, empty_registry, profile, configuration,
                           change_parameters, coverage, refutation)


def run(inputs, config, registry):
    return evaluate_rules(*inputs, config, registry, input_origin='synthetic')['analytical']


def family_evaluations(result, family):
    return [e for e in result['evaluations'] if e['family'] == family]


@pytest.mark.parametrize('post,expected', [((5., 7.), 'triggered'), ((1., 3.), 'not_triggered')])
@pytest.mark.parametrize('variant', ['N', 'S'])
def test_la_valid_positive_and_negative(tmp_path, post, expected, variant):
    inputs = metric_capture(tmp_path/'capture', post=post)
    result = run(inputs, configuration(profile('R-LA', variant, change_parameters())), registry_for(inputs))
    assert family_evaluations(result, 'R-LA')[0]['outcome'] == expected
    if result['findings']:
        assert result['findings'][0]['support_function'] == ('none' if variant == 'N' else 'local_support')
        assert result['findings'][0]['value']['relative_change'] == 2
        assert result['findings'][0]['value']['standardized_change'] == 4


@pytest.mark.parametrize('pre,post,reason', [((0., 0.), (1., 2.), 'ZERO_REFERENCE_LEVEL'),
    ((2., 2.), (5., 7.), 'ZERO_REFERENCE_DISPERSION'), ((), (5., 7.), 'MISSING_REFERENCE')])
def test_la_zero_or_absent_reference_not_infinite_or_zero_filled(tmp_path, pre, post, reason):
    inputs = metric_capture(tmp_path/'capture', pre=pre, post=post)
    result = run(inputs, configuration(profile('R-LA', 'N', change_parameters())), registry_for(inputs))
    assert not result['findings']
    assert reason in family_evaluations(result, 'R-LA')[0]['reason_codes']


@pytest.mark.parametrize('feature,reason', [('comparability', 'NATIVE_COMPARABILITY_UNVERIFIED'),
                                          ('physical', 'PHYSICAL_UNIT_UNVERIFIED'), ('kind', 'COUNTER_ACTIVITY_NOT_ESTABLISHED')])
def test_la_semantic_gates(tmp_path, feature, reason):
    inputs = metric_capture(tmp_path/'capture', metric_kind='counter' if feature == 'kind' else 'unknown')
    params = change_parameters()
    if feature == 'physical':
        params.update(reference_guard='physical_floor', min_absolute_effect=1.)
    reg = registry_for(inputs, comparable=feature != 'comparability', metric_kind='counter' if feature == 'kind' else 'gauge')
    result = run(inputs, configuration(profile('R-LA', 'S', params)), reg)
    assert reason in family_evaluations(result, 'R-LA')[0]['reason_codes']
    assert not result['findings']


def test_cpu_name_or_gauge_without_denominator_never_saturation(tmp_path):
    inputs = metric_capture(tmp_path/'capture')
    result = run(inputs, configuration(profile('R-LA', 'S', change_parameters())), registry_for(inputs))
    assert result['findings'][0]['claim_type'] == 'local_observable_anomaly'
    assert all('saturation' not in f['claim_type'] for f in result['findings'])
    assert 'selected_service' not in str(result)


@pytest.mark.parametrize('post_failure,expected', [(True, 'triggered'), (False, 'not_triggered')])
@pytest.mark.parametrize('variant', ['E', 'D'])
def test_cf_documented_codes_positive_negative(tmp_path, post_failure, expected, variant):
    inputs = trace_capture(tmp_path/'capture', post_failure=post_failure)
    params = coverage()
    if variant == 'D':
        params['min_failure_record_increase'] = 1
    result = run(inputs, configuration(profile('R-CF', variant, params)), registry_for(inputs, protocol=True))
    client = [e for e in family_evaluations(result, 'R-CF') if e['predicate_results'].get('captured_failure_records') == (2 if post_failure else 0)]
    assert any(e['outcome'] == expected for e in client)
    assert all('loss' not in f['claim_type'] for f in result['findings'])
    if post_failure:
        assert any(f['value']['observable_classes'] == ['communication_failure'] for f in result['findings'])


def test_cf_raw_nonzero_without_registry_not_functional_failure(tmp_path):
    inputs = trace_capture(tmp_path/'capture', roles=False)
    result = run(inputs, configuration(profile('R-CF', 'E', coverage())), registry_for(inputs, protocol=False))
    assert not result['findings']
    assert all('STATUS_PROTOCOL_UNVERIFIED' in e['reason_codes'] for e in family_evaluations(result, 'R-CF'))


@pytest.mark.parametrize('changed,expected', [(True, 'triggered'), (False, 'not_triggered')])
def test_im_supported_dependency_positive_negative(tmp_path, changed, expected):
    inputs = trace_capture(tmp_path/'capture', post_failure=changed)
    config = configuration(profile('R-CF', 'E', coverage(), 'functional'),
        profile('R-IM', 'O', dict(anchor_rule_ids=['functional'], anchor_endpoint='parent'), 'impact', depends_on=['functional']))
    result = run(inputs, config, registry_for(inputs, protocol=True, dependency=True))
    assert any(e['outcome'] == expected for e in family_evaluations(result, 'R-IM'))
    assert all(f['support_function'] == 'impact' for f in result['findings'] if f['family'] == 'R-IM')


def test_parent_child_without_roles_is_only_l1_l2_not_rpc(tmp_path):
    inputs = trace_capture(tmp_path/'capture', roles=False)
    config = configuration(profile('R-IM', 'C', {}, 'context'),
        profile('R-PS', 'paired_gap_change', dict(**change_parameters(), min_paired_fraction=1.), 'perspective'))
    result = run(inputs, config, empty_registry())
    assert {l['level'] for l in result['correlations']} == {1, 2}
    assert all(e['outcome'] == 'triggered' for e in family_evaluations(result, 'R-IM'))
    assert family_evaluations(result, 'R-PS')[0]['reason_codes'] == ['ROLES_UNVERIFIED']
    assert family_evaluations(result, 'R-PS')[0]['predicate_results']['pairs_verified'] is None
    assert not any(f['family'] == 'R-PS' for f in result['findings'])


def test_im_missing_dependency_no_upgrade(tmp_path):
    inputs = trace_capture(tmp_path/'capture')
    config = configuration(profile('R-CF', 'E', coverage(), 'functional'),
        profile('R-IM', 'O', dict(anchor_rule_ids=['functional'], anchor_endpoint='either'), 'impact', depends_on=['functional']))
    result = run(inputs, config, registry_for(inputs, protocol=True, dependency=False))
    assert family_evaluations(result, 'R-IM')[0]['reason_codes'] == ['RELATION_UNVERIFIED']


@pytest.mark.parametrize('variant', ['client_change_server_equivalent', 'paired_gap_change'])
@pytest.mark.parametrize('changed', [True, False])
def test_ps_positive_negative_certified_paired_population(tmp_path, variant, changed):
    inputs = trace_capture(tmp_path/'capture', client_post=(30, 300) if changed else (10, 100))
    params = dict(**change_parameters(), min_paired_fraction=1.)
    if variant == 'client_change_server_equivalent':
        params['equivalence_tolerance'] = 0.
    result = run(inputs, configuration(profile('R-PS', variant, params)), registry_for(inputs))
    ev = family_evaluations(result, 'R-PS')
    assert len(ev) == 1 and ev[0]['outcome'] == ('triggered' if changed else 'not_triggered'), ev
    if changed:
        assert result['findings'][0]['value']['valid_pairs'] == {'PRE': 2, 'POST': 2}


def test_ps_documented_start_does_not_document_duration(tmp_path):
    inputs = trace_capture(tmp_path/'capture', duration_unit='unknown')
    result = run(inputs, configuration(profile('R-PS', 'paired_gap_change', dict(**change_parameters(), min_paired_fraction=1.))), registry_for(inputs))
    ev = family_evaluations(result, 'R-PS')[0]
    assert ev['eligibility'] == 'not_assessable'
    assert 'DURATION_UNIT_UNVERIFIED' in ev['reason_codes']
    assert 'GAP_FACT_MISSING' in ev['reason_codes']


@pytest.mark.parametrize('post,expected', [((1., 3.), 'triggered'), ((5., 7.), 'not_triggered')])
@pytest.mark.parametrize('variant', ['refutation', 'alternative'])
def test_hc_scoped_predicate_positive_negative(tmp_path, post, expected, variant):
    inputs = metric_capture(tmp_path/'capture', post=post)
    params = dict(**coverage(), hypothesis_id='captured-tail-increase', premise_id='tail-change',
                  predicate=refutation(), require_physical_unit=False)
    result = run(inputs, configuration(profile('R-HC', variant, params)), registry_for(inputs))
    assert family_evaluations(result, 'R-HC')[0]['outcome'] == expected
    assert all('cause' not in f['claim_type'] for f in result['findings'])


@pytest.mark.parametrize('dims,positive', [(['availability'], True), (['rule_eligibility'], False)])
def test_qa_positive_and_valid_negative(tmp_path, dims, positive):
    inputs = metric_capture(tmp_path/'capture')
    result = run(inputs, configuration(profile('R-QA', 'scope', dict(dimensions=dims))), empty_registry())
    assert family_evaluations(result, 'R-QA')[0]['outcome'] == ('triggered' if positive else 'not_triggered')
    if positive:
        assert all(x['availability']['status'] == 'unknown' for x in result['findings'][0]['value']['issues'])


def test_qa_captures_rule_missingness_without_imputing_signal_zero(tmp_path):
    inputs = metric_capture(tmp_path/'capture')
    result = run(inputs, configuration(profile('R-LA', 'N', change_parameters()),
        profile('R-QA', 'scope', dict(dimensions=['rule_eligibility']))), empty_registry())
    assert not any(f['family'] == 'R-LA' for f in result['findings'])
    assert any(f['family'] == 'R-QA' for f in result['findings'])
    assert all(f['support_function'] != 'local_support' for f in result['findings'])
