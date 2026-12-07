"""T01 regressions; original P7.3-R source/assertion retained without report rewrites."""
import importlib
from pathlib import Path

import pytest

from rca_b0.errors import BundleError
from rca_b0.fact_catalog import validate_catalog
from rca_b0.rule_models import comparison_key, digest
from rca_b0.rules import evaluate_rules
from p72_synthetic import (attest, capture, change_parameters, configuration, coverage,
                          profile, registry_for, trace_capture, trace_table)


def test_original_t01_normative_regression_unmodified(tmp_path, monkeypatch):
    original = Path(__file__).parents[1]/'reports/P7_3_R/fixtures/test_feasibility.py'
    monkeypatch.syspath_prepend(str(original.parent))
    pytest.register_assert_rewrite('test_feasibility')
    module = importlib.import_module('test_feasibility')
    assert Path(module.__file__).resolve() == original.resolve()
    observed = []
    # Redirect only the historical create-only recorder; the engine and original
    # normative test/assertion execute unchanged against a new artificial capture.
    monkeypatch.setattr(module, 'record', lambda name, value: observed.append((name, value)))
    module.test_normative_rim_o_must_not_use_l2_context_as_deterioration_anchor(tmp_path)
    assert len(observed) == 1
    assert observed[0][1]['normative_status'] == 'PASS'
    assert observed[0][1]['observed_impact_findings'] == 0


def impact_profile(anchors=('anchor',), *, depends=None, endpoint='child'):
    return profile('R-IM', 'O', dict(anchor_rule_ids=list(anchors), anchor_endpoint=endpoint), 'impact',
                   depends_on=anchors if depends is None else depends)


def outcomes(result):
    return [e for e in result['analytical']['evaluations'] if e['rule_id'] == 'impact']


def impact_findings(result):
    return [f for f in result['analytical']['findings'] if f['rule_id'] == 'impact']


@pytest.mark.parametrize('family,variant', [('R-LA', 'N'), ('R-LA', 'S'), ('R-CF', 'E'), ('R-CF', 'D')])
@pytest.mark.parametrize('positive', [True, False])
def test_supported_change_failure_anchor_positive_and_valid_negative(tmp_path, family, variant, positive):
    inputs = trace_capture(tmp_path/'capture', post_failure=positive,
        server_post=(19, 11) if positive else (9, 1))
    params = change_parameters() if family == 'R-LA' else coverage()
    if family == 'R-CF' and variant == 'D': params['min_failure_record_increase'] = 1
    endpoint = 'child' if family == 'R-LA' else 'parent'
    cfg = configuration(profile(family, variant, params, 'anchor'), impact_profile(endpoint=endpoint))
    result = evaluate_rules(*inputs, cfg, registry_for(inputs, protocol=True, dependency=True), input_origin='synthetic')
    evaluation, = outcomes(result)
    assert evaluation['eligibility'] == 'assessable'
    assert evaluation['outcome'] == ('triggered' if positive else 'not_triggered')
    findings = impact_findings(result)
    assert bool(findings) == positive
    if positive:
        by_id = {f['finding_id']: f for f in result['analytical']['findings']}
        premises = [by_id[r] for r in findings[0]['premise_refs'] if r in by_id]
        assert premises and all(f['family'] == family and f['variant'] == variant for f in premises)
        # Preserve full PRE/POST factual support of the admitted anchor.
        assert any(f['phase'] == 'PRE' and f['fact_id'] in findings[0]['factual_refs'] for f in inputs[0]['facts'])
        assert any(f['phase'] == 'POST' and f['fact_id'] in findings[0]['factual_refs'] for f in inputs[0]['facts'])


def test_context_alone_is_blocked_not_a_valid_deterioration_negative(tmp_path):
    inputs = trace_capture(tmp_path/'capture', post_failure=False)
    cfg = configuration(profile('R-IM', 'C', {}, 'context'), impact_profile(('context',)))
    result = evaluate_rules(*inputs, cfg, registry_for(inputs, dependency=True), input_origin='synthetic')
    evaluation, = outcomes(result)
    assert (evaluation['eligibility'], evaluation['outcome']) == ('not_assessable', 'blocked_data')
    assert evaluation['reason_codes'] == ['ANCHOR_SEMANTICS_UNSUPPORTED']
    assert not impact_findings(result)
    assert any(f['rule_id'] == 'context' for f in result['analytical']['findings'])


@pytest.mark.parametrize('functional', ['positive', 'negative', 'blocked'])
def test_context_cannot_rescue_or_override_valid_anchor_state(tmp_path, functional):
    inputs = trace_capture(tmp_path/'capture', post_failure=functional == 'positive')
    cfg = configuration(profile('R-IM', 'C', {}, 'context'), profile('R-CF', 'E', coverage(), 'anchor'),
        impact_profile(('context', 'anchor'), endpoint='parent'))
    result = evaluate_rules(*inputs, cfg, registry_for(inputs, protocol=functional != 'blocked', dependency=True), input_origin='synthetic')
    evaluation, = outcomes(result)
    assert evaluation['outcome'] == dict(positive='triggered', negative='not_triggered', blocked='blocked_data')[functional]
    if functional == 'blocked': assert evaluation['reason_codes'] == ['DEPENDENCY_NOT_ASSESSABLE']
    by_id = {f['finding_id']: f for f in result['analytical']['findings']}
    for finding in impact_findings(result):
        assert all(by_id[r]['rule_id'] == 'anchor' for r in finding['premise_refs'] if r in by_id)


def test_rpc_contrast_is_not_a_replacement_for_change_failure_anchor(tmp_path):
    inputs = trace_capture(tmp_path/'capture')
    params = dict(**change_parameters(), min_paired_fraction=1., equivalence_tolerance=0.)
    cfg = configuration(profile('R-PS', 'client_change_server_equivalent', params, 'contrast'), impact_profile(('contrast',)))
    result = evaluate_rules(*inputs, cfg, registry_for(inputs, dependency=True), input_origin='synthetic')
    assert any(f['rule_id'] == 'contrast' for f in result['analytical']['findings'])
    assert outcomes(result)[0]['reason_codes'] == ['ANCHOR_SEMANTICS_UNSUPPORTED']
    assert not impact_findings(result)


def test_dependency_without_explicit_anchor_authorization_cannot_supply_support(tmp_path):
    inputs = trace_capture(tmp_path/'capture')
    cfg = configuration(profile('R-CF', 'E', coverage(), 'functional'), profile('R-IM', 'C', {}, 'context'),
        impact_profile(('context',), depends=('context', 'functional'), endpoint='parent'))
    result = evaluate_rules(*inputs, cfg, registry_for(inputs, protocol=True, dependency=True), input_origin='synthetic')
    assert any(f['rule_id'] == 'functional' for f in result['analytical']['findings'])
    assert outcomes(result)[0]['reason_codes'] == ['ANCHOR_SEMANTICS_UNSUPPORTED']
    assert not impact_findings(result)


def test_operational_impact_does_not_recursively_anchor_another_impact(tmp_path):
    inputs = trace_capture(tmp_path/'capture')
    first = profile('R-IM', 'O', dict(anchor_rule_ids=['anchor'], anchor_endpoint='parent'), 'first', depends_on=['anchor'])
    cfg = configuration(profile('R-CF', 'E', coverage(), 'anchor'), first, impact_profile(('first',)))
    result = evaluate_rules(*inputs, cfg, registry_for(inputs, protocol=True, dependency=True), input_origin='synthetic')
    assert any(f['rule_id'] == 'first' for f in result['analytical']['findings'])
    assert outcomes(result)[0]['reason_codes'] == ['ANCHOR_SEMANTICS_UNSUPPORTED']
    assert not impact_findings(result)


@pytest.mark.parametrize('endpoint,expected', [('parent', 'triggered'), ('either', 'triggered'), ('child', 'not_triggered')])
def test_anchor_must_match_the_configured_endpoint(tmp_path, endpoint, expected):
    inputs = trace_capture(tmp_path/'capture')
    cfg = configuration(profile('R-CF', 'E', coverage(), 'anchor'), impact_profile(endpoint=endpoint))
    result = evaluate_rules(*inputs, cfg, registry_for(inputs, protocol=True, dependency=True), input_origin='synthetic')
    assert outcomes(result)[0]['outcome'] == expected


@pytest.mark.parametrize('case', ['cross_phase', 'pre_only_dependency', 'no_dependency', 'other_operation', 'pre_only_anchor'])
def test_analysis_phase_relation_operation_and_anchor_scope_required(tmp_path, case):
    import pyarrow as pa
    table = trace_table()
    if case == 'cross_phase':
        times = table['startTime'].to_pylist(); times[0], times[1] = 719, 720
        table = table.set_column(table.schema.get_field_index('startTime'), 'startTime', pa.array(times, type=pa.int64()))
    elif case == 'other_operation':
        # Failure belongs to a separate client operation; the observed edge is successful.
        extra = table.take(pa.array([0, 2, 4, 6]))
        extra = extra.set_column(extra.schema.get_field_index('operationName'), 'operationName', pa.array(['Other']*4))
        extra = extra.set_column(extra.schema.get_field_index('traceID'), 'traceID', pa.array(['extra-'+str(i) for i in range(4)]))
        extra = extra.set_column(extra.schema.get_field_index('spanID'), 'spanID', pa.array(['extra-span-'+str(i) for i in range(4)]))
        table = table.set_column(table.schema.get_field_index('statusCode'), 'statusCode', pa.array([0]*len(table), type=pa.int64()))
        table = pa.concat_tables([table, extra])
    elif case == 'pre_only_anchor':
        # PRE client observations cannot supply a POST anchor for this endpoint.
        roles = table['role'].to_pylist()
        times = table['startTime'].to_pylist()
        table = table.set_column(table.schema.get_field_index('startTime'), 'startTime', pa.array([
            i if role == 'CLIENT' and t >= 720 else t for i, (role, t) in enumerate(zip(roles, times))], type=pa.int64()))
    inputs = capture(tmp_path/'capture', {'traces': table}, duration_unit='ms', role_column='role')
    reg = registry_for(inputs, protocol=True, dependency=case not in ('pre_only_dependency', 'no_dependency'))
    if case == 'pre_only_dependency':
        catalog = validate_catalog(*inputs)
        pre = next(f for f in catalog.document['facts'] if f['statistic'] == 'relation_record_count' and f['phase'] == 'PRE')
        attest(reg, catalog, 'dependency', dict(relation_fact_id=pre['fact_id'], level=3), [pre['source_alias']])
    cfg = configuration(profile('R-CF', 'E', coverage(), 'anchor'), impact_profile(endpoint='parent'))
    result = evaluate_rules(*inputs, cfg, reg, input_origin='synthetic')
    if case == 'cross_phase':
        assert any('RELATION_PHASE_MISMATCH' in e['reason_codes'] for e in outcomes(result))
    elif case in ('pre_only_dependency', 'no_dependency'):
        assert outcomes(result)[0]['reason_codes'] == ['RELATION_UNVERIFIED']
        assert not impact_findings(result)
    elif case == 'other_operation':
        assert outcomes(result)[0]['outcome'] == 'not_triggered'
        assert not impact_findings(result)
    else:
        assert not impact_findings(result)
    links = {l['link_id']: l for l in result['analytical']['correlations']}
    for f in impact_findings(result):
        link = links[f['entity_scope']['link_ref']]
        assert link['phase'] == link['detail']['parent_phase'] == link['detail']['child_phase'] == 'POST'


@pytest.mark.parametrize('case', ['missing_dependency', 'unknown_anchor', 'disabled_anchor', 'cycle'])
def test_invalid_dependency_configurations_remain_technical_errors(tmp_path, case):
    inputs = trace_capture(tmp_path/'capture')
    anchor = profile('R-CF', 'E', coverage(), 'anchor')
    impact = impact_profile(endpoint='parent')
    if case == 'missing_dependency': impact['depends_on'] = []
    elif case == 'unknown_anchor': impact['parameters']['anchor_rule_ids'] = ['missing']; impact['depends_on'] = ['missing']
    elif case == 'disabled_anchor': anchor.update(enabled=False, required=False)
    else: anchor['depends_on'] = ['impact']
    with pytest.raises(BundleError, match='CONFIG_INVALID'):
        evaluate_rules(*inputs, configuration(anchor, impact), registry_for(inputs, protocol=True, dependency=True), input_origin='synthetic')


def test_optional_incomplete_anchor_does_not_become_a_negative(tmp_path):
    inputs = trace_capture(tmp_path/'capture')
    cfg = configuration(profile('R-CF', 'E', {}, 'anchor', required=False), impact_profile(endpoint='parent'))
    result = evaluate_rules(*inputs, cfg, registry_for(inputs, protocol=True, dependency=True), input_origin='synthetic')
    assert not result['audit']['configuration_complete']
    assert any(e['outcome'] == 'skipped_optional' for e in result['analytical']['evaluations'])
    assert outcomes(result)[0]['outcome'] == 'blocked_data'
    assert not impact_findings(result)


def test_material_invalidation_propagates_from_admitted_anchor_to_impact(tmp_path):
    inputs = trace_capture(tmp_path/'capture', server_post=(19, 11))
    reg = registry_for(inputs, protocol=True, dependency=True)
    catalog = validate_catalog(*inputs)
    server = next(f for f in catalog.document['facts'] if f['population'] == 'server_total' and f['phase'] == 'POST')
    pred = dict(op='ge', left=dict(slot='post', statistic='min'), right=dict(constant=1.))
    params = dict(**coverage(), hypothesis_id='synthetic-necessary-premise', premise_id='synthetic-bound',
        predicate=pred, require_physical_unit=False, target_rule_id='anchor')
    attest(reg, catalog, 'hypothesis', dict(key=comparison_key(server), hypothesis_id=params['hypothesis_id'],
        premise_id=params['premise_id'], refutation_sha256=digest(pred), target_rule_id='anchor',
        target_premise_id='rule_assumption:anchor'), [server['source_alias']])
    cfg = configuration(profile('R-LA', 'S', change_parameters(), 'anchor'), impact_profile(endpoint='child'),
        profile('R-HC', 'refutation', params, 'refutation'))
    result = evaluate_rules(*inputs, cfg, reg, input_origin='synthetic')
    impact, = impact_findings(result)
    invalid = {x['finding_id']: x['contradiction_refs'] for x in result['analytical']['invalidations']}
    assert impact['finding_id'] in invalid
    assert any(ref in invalid for ref in impact['premise_refs'])
