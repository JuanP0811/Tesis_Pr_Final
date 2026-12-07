import copy

import pyarrow as pa
import pytest

from rca_b0.errors import BundleError
from rca_b0.fact_catalog import validate_catalog
from rca_b0.models import identity
from rca_b0.predicates import evaluate_predicate
from rca_b0.rule_models import comparison_key, digest, identifier
from rca_b0.rules import audit_findings, evaluate_rules
from p72_synthetic import (capture, metric_capture, trace_capture, trace_table, registry_for, empty_registry,
    profile, configuration, change_parameters, coverage, refutation, attest, refresh)


@pytest.mark.parametrize('case,reason', [('valid_samples', 'INSUFFICIENT_VALID_SAMPLES'),
    ('valid_fraction', 'INSUFFICIENT_VALID_SAMPLES'), ('bins', 'INSUFFICIENT_OBSERVED_BINS'),
    ('unknown_bins', 'COVERAGE_UNVERIFIED'), ('zero_post', 'MISSING_ANALYSIS')])
def test_la_sample_coverage_gates_and_missingness(tmp_path, case, reason):
    if case == 'unknown_bins':
        inputs = trace_capture(tmp_path/'capture')
    else:
        inputs = metric_capture(tmp_path/'capture', post=() if case == 'zero_post' else (5., None) if case == 'valid_fraction' else (5., 7.))
    params = change_parameters()
    if case == 'valid_samples': params['min_valid_samples'] = 3
    if case == 'valid_fraction': params['min_valid_samples'] = 1
    if case in ('bins', 'unknown_bins'):
        params.update(coverage_basis='captured_second_bins', min_observed_second_bins=3)
    result = evaluate_rules(*inputs, configuration(profile('R-LA', 'N', params)), registry_for(inputs), input_origin='synthetic')
    assert all(reason in e['reason_codes'] for e in result['analytical']['evaluations'])


@pytest.mark.parametrize('mode', ['unmapped', 'null', 'export', 'perspective'])
def test_cf_unknown_null_export_or_wrong_perspective_is_not_failure(tmp_path, mode):
    table = trace_table()
    if mode in ('unmapped', 'null'):
        table = table.set_column(table.schema.get_field_index('statusCode'), 'statusCode', pa.array([999 if mode == 'unmapped' else None]*len(table), type=pa.int64()))
    if mode == 'export':
        table = table.set_column(table.schema.get_field_index('operationName'), 'operationName', pa.array(['opentelemetry.proto.collector.trace.v1.TraceService/Export']*len(table)))
    inputs = capture(tmp_path/'capture', {'traces': table}, role_column='role', duration_unit='ms')
    reg = registry_for(inputs, protocol=True)
    if mode == 'perspective':
        # Supply a receipt for the wrong perspective; it must not reinterpret SERVER.
        reg = registry_for(inputs, protocol=False)
        c = validate_catalog(*inputs)
        seen = set()
        for f in c.document['facts']:
            if f['population'] not in ('client_total', 'server_total') or comparison_key(f) in seen:
                continue
            seen.add(comparison_key(f))
            attest(reg, c, 'protocol', dict(key=comparison_key(f), protocol='grpc', attribute='statusCode',
                mapping={'0': 'success', '14': 'communication_failure'}, perspective='client', purpose='business', terminal=True), [f['source_alias']])
    result = evaluate_rules(*inputs, configuration(profile('R-CF', 'E', coverage())), reg, input_origin='synthetic')
    es = result['analytical']['evaluations']
    assert any(e['eligibility'] == 'not_assessable' for e in es)
    if mode != 'perspective':
        assert not result['analytical']['findings']


def test_text_match_without_structured_protocol_is_not_cf(tmp_path):
    inputs = capture(tmp_path/'capture', {'logs': pa.table({'timestamp': [0, 1, 720, 721],
        'container_name': ['service-a']*4, 'message': ['timeout unavailable error']*4})})
    result = evaluate_rules(*inputs, configuration(profile('R-CF', 'E', coverage())), registry_for(inputs), input_origin='synthetic')
    assert not result['analytical']['findings']
    assert all(e['eligibility'] == 'not_assessable' for e in result['analytical']['evaluations'])


@pytest.mark.parametrize('case,expected', [('duplicate', 'not_assessable'), ('missing_server', 'not_assessable'),
    ('unproven_roles', 'not_assessable'), ('different_pair_sample', 'not_assessable'), ('fraction', 'not_assessable')])
def test_ps_ambiguity_absence_or_coverage_never_network_loss(tmp_path, case, expected):
    if case in ('duplicate', 'missing_server', 'fraction'):
        table = trace_table()
        if case == 'duplicate':
            table = pa.concat_tables([table, table.slice(0, 1)])
        elif case == 'missing_server':
            table = table.take(pa.array([0, 2, 4, 6]))
        else:
            extra = table.take(pa.array([0, 4]))
            extra = extra.set_column(extra.schema.get_field_index('traceID'), 'traceID', pa.array(['unpaired-pre', 'unpaired-post']))
            extra = extra.set_column(extra.schema.get_field_index('spanID'), 'spanID', pa.array(['unpaired-pre-client', 'unpaired-post-client']))
            table = pa.concat_tables([table, extra])
        inputs = capture(tmp_path/'capture', {'traces': table}, duration_unit='ms', role_column='role')
    else:
        inputs = trace_capture(tmp_path/'capture')
    if case == 'different_pair_sample':
        doc, audit, raw = inputs
        f = next(f for f in doc['facts'] if f['population'] == 'paired_server' and f['phase'] == 'POST')
        f['filters']['paired_valid_duration_population_sha256'] = 'f'*64
        refresh(doc, audit)
    reg = registry_for(inputs, roles=case != 'unproven_roles')
    params = dict(**change_parameters(), min_paired_fraction=1., equivalence_tolerance=0.)
    result = evaluate_rules(*inputs, configuration(profile('R-PS', 'client_change_server_equivalent', params)), reg, input_origin='synthetic')
    assert all(e['eligibility'] == expected for e in result['analytical']['evaluations'])
    assert not result['analytical']['findings']
    assert all('loss' not in e['reason_codes'] for e in result['analytical']['evaluations'])


def test_gap_quantile_is_not_reconstructed_from_side_quantiles(tmp_path):
    inputs = trace_capture(tmp_path/'capture')
    gap_pre = next(f for f in inputs[0]['facts'] if f['population'] == 'paired_gap' and f['phase'] == 'PRE')
    assert gap_pre['value']['statistics']['p90'] == pytest.approx(89.2)
    params = change_parameters()
    params.update(min_paired_fraction=1., statistic='p90')
    result = evaluate_rules(*inputs, configuration(profile('R-PS', 'paired_gap_change', params)), registry_for(inputs), input_origin='synthetic')
    ev = result['analytical']['evaluations'][0]
    assert ev['predicate_results']['reference'] == pytest.approx(89.2)
    assert ev['predicate_results']['reference'] != pytest.approx(82.8)


def test_hc_unknown_reference_never_becomes_observed_contradiction(tmp_path):
    inputs = metric_capture(tmp_path/'capture', pre=())
    params = dict(**coverage(), hypothesis_id='tail', premise_id='tail-change', predicate=refutation(), require_physical_unit=False)
    result = evaluate_rules(*inputs, configuration(profile('R-HC', 'refutation', params)), registry_for(inputs), input_origin='synthetic')
    assert not result['analytical']['findings']
    assert 'NO_COMPARABLE_REFUTATION' in result['analytical']['evaluations'][0]['reason_codes']


def test_targeted_hc_requires_attested_necessary_premise_and_propagates(tmp_path):
    inputs = metric_capture(tmp_path/'capture')
    c = validate_catalog(*inputs)
    reg = registry_for(inputs)
    f = next(f for f in c.document['facts'] if f['statistic'] == 'distribution_summary')
    pred = dict(op='le', left=dict(slot='post', statistic='min'), right=dict(constant=6.))
    params = dict(**coverage(), hypothesis_id='all-values-above-fixture-limit', premise_id='minimum-bound',
        predicate=pred, require_physical_unit=False, target_rule_id='local')
    cfg = configuration(profile('R-LA', 'S', change_parameters(), 'local'),
        profile('R-HC', 'refutation', params, 'refute'),
        profile('R-QA', 'scope', dict(dimensions=['rule_eligibility']), 'quality'))
    blocked = evaluate_rules(*inputs, cfg, reg, input_origin='synthetic')
    assert any('HYPOTHESIS_UNSPECIFIED' in e['reason_codes'] for e in blocked['analytical']['evaluations'])
    # An extra necessary premise is a synthetic model contract, not a known cause.
    attest(reg, c, 'hypothesis', dict(key=comparison_key(f), hypothesis_id=params['hypothesis_id'],
        premise_id=params['premise_id'], refutation_sha256=digest(pred), target_rule_id='local',
        target_premise_id='rule_assumption:local'), [f['source_alias']])
    result = evaluate_rules(*inputs, cfg, reg, input_origin='synthetic')
    invalidated = result['analytical']['invalidations']
    assert len(invalidated) == 1
    local = next(f for f in result['analytical']['findings'] if f['rule_id'] == 'local')
    assert invalidated[0]['finding_id'] == local['finding_id']
    qa = next(f for f in result['analytical']['findings'] if f['family'] == 'R-QA')
    assert any(x['reason'] == 'CLAIM_PREMISE_REFUTED' for x in qa['value']['issues'])
    # Audit closure of genuinely used finding premises, independent of family dispatch.
    child = copy.deepcopy(local)
    child.update(rule_id='dependent-observation', premise_refs=[local['finding_id']])
    child['finding_id'] = identifier('finding-', {k: v for k, v in child.items() if k != 'finding_id'})
    all_findings = result['analytical']['findings'] + [child]
    child_eval = copy.deepcopy(next(e for e in result['analytical']['evaluations'] if e['rule_id'] == 'local'))
    child_eval.update(rule_id='dependent-observation', finding_refs=[child['finding_id']])
    child_eval['evaluation_id'] = identifier('evaluation-', {k: v for k, v in child_eval.items() if k != 'evaluation_id'})
    refs = {x for z in all_findings for x in z['factual_refs']}
    inv = audit_findings(all_findings, result['analytical']['evaluations'] + [child_eval], refs)
    assert {x['finding_id'] for x in inv} == {local['finding_id'], child['finding_id']}


def test_hc_alternative_requires_direct_positive_predicate_not_exclusion(tmp_path):
    inputs = metric_capture(tmp_path/'capture', post=(1., 3.))
    params = dict(**coverage(), hypothesis_id='no-captured-tail-increase', premise_id='tail', predicate=refutation(), require_physical_unit=False)
    result = evaluate_rules(*inputs, configuration(profile('R-HC', 'alternative', params)), registry_for(inputs), input_origin='synthetic')
    f = result['analytical']['findings'][0]
    assert f['value']['hypothesis_definition'] == params['predicate']
    assert f['value']['material_contradiction'] is False
    assert not result['analytical']['invalidations']


def test_hc_cannot_depend_on_target_or_its_descendants(tmp_path):
    inputs = metric_capture(tmp_path/'capture')
    params = dict(**coverage(), hypothesis_id='tail', premise_id='tail', predicate=refutation(),
        require_physical_unit=False, target_rule_id='local')
    cfg = configuration(profile('R-LA', 'N', change_parameters(), 'local'),
        profile('R-HC', 'refutation', params, 'refute', depends_on=['local']))
    with pytest.raises(BundleError, match='CONFIG_INVALID'):
        evaluate_rules(*inputs, cfg, registry_for(inputs), input_origin='synthetic')


@pytest.mark.parametrize('minimum,expected', [(3., 'triggered'), (100., 'not_triggered')])
def test_physical_floor_only_after_documented_fact_and_bound_receipt(tmp_path, minimum, expected):
    inputs = capture(tmp_path/'capture', {'metrics': pa.table({'time': [0, 1, 720, 721], 'service-a_measurement': [1., 3., 5., 7.]})}, metric_unit='bytes')
    params = change_parameters()
    params.update(reference_guard='physical_floor', min_absolute_effect=minimum)
    result = evaluate_rules(*inputs, configuration(profile('R-LA', 'S', params)), registry_for(inputs), input_origin='synthetic')
    assert result['analytical']['evaluations'][0]['outcome'] == expected


@pytest.mark.parametrize('field,value', [('ownership', 'remote'), ('owner_kind', 'unknown'), ('purpose', 'telemetry_export')])
def test_local_support_requires_own_interpretable_measurement(tmp_path, field, value):
    inputs = metric_capture(tmp_path/'capture')
    c = validate_catalog(*inputs)
    reg = registry_for(inputs, measurement=False)
    f = next(f for f in c.document['facts'] if f['statistic'] == 'distribution_summary')
    payload = dict(key=comparison_key(f), metric_kind='gauge', ownership='own', owner_kind='service',
                   purpose='resource', physical_unit='unknown', physical_status='unknown')
    payload[field] = value
    attest(reg, c, 'measurement', payload, [f['source_alias']])
    result = evaluate_rules(*inputs, configuration(profile('R-LA', 'S', change_parameters())), reg, input_origin='synthetic')
    assert 'OWN_MEASUREMENT_UNVERIFIED' in result['analytical']['evaluations'][0]['reason_codes']


def test_verified_receipt_cannot_relabel_declared_counter_as_gauge(tmp_path):
    inputs = metric_capture(tmp_path/'capture', metric_kind='counter')
    with pytest.raises(BundleError, match='CONFIG_INVALID'):
        evaluate_rules(*inputs, configuration(profile('R-LA', 'S', change_parameters())), registry_for(inputs, metric_kind='gauge'), input_origin='synthetic')


def test_ps_increased_server_refutes_equivalence_not_localizes_server(tmp_path):
    inputs = trace_capture(tmp_path/'capture', server_post=(19, 11))
    cfg = configuration(profile('R-PS', 'client_change_server_equivalent', dict(**change_parameters(), min_paired_fraction=1., equivalence_tolerance=0.)))
    result = evaluate_rules(*inputs, cfg, registry_for(inputs), input_origin='synthetic')
    assert result['analytical']['evaluations'][0]['outcome'] == 'not_triggered'
    assert result['analytical']['evaluations'][0]['predicate_results']['server_equivalent'] is False
    assert not result['analytical']['findings']


def test_cross_phase_relation_stays_context_not_operational_impact(tmp_path):
    table = trace_table()
    times = table['startTime'].to_pylist()
    times[0], times[1] = 719, 720
    table = table.set_column(table.schema.get_field_index('startTime'), 'startTime', pa.array(times, type=pa.int64()))
    inputs = capture(tmp_path/'capture', {'traces': table}, role_column='role', duration_unit='ms')
    cfg = configuration(profile('R-CF', 'E', coverage(), 'functional'),
        profile('R-IM', 'O', dict(anchor_rule_ids=['functional'], anchor_endpoint='parent'), 'impact', depends_on=['functional']))
    result = evaluate_rules(*inputs, cfg, registry_for(inputs, protocol=True, dependency=True), input_origin='synthetic')
    assert any('RELATION_PHASE_MISMATCH' in e['reason_codes'] for e in result['analytical']['evaluations'])


def test_pre_only_relation_does_not_inherit_post_functional_failure(tmp_path):
    inputs = trace_capture(tmp_path/'capture', post_failure=True)
    cfg = configuration(profile('R-CF', 'E', coverage(), 'functional'),
        profile('R-IM', 'O', dict(anchor_rule_ids=['functional'], anchor_endpoint='parent'), 'impact', depends_on=['functional']))
    result = evaluate_rules(*inputs, cfg, registry_for(inputs, protocol=True, dependency=True), input_origin='synthetic')
    links = {l['link_id']: l for l in result['analytical']['correlations']}
    impact = [f for f in result['analytical']['findings'] if f['family'] == 'R-IM']
    assert len(impact) == 1
    assert all(links[f['entity_scope']['link_ref']]['phase'] == 'POST' for f in impact)
    assert all(links[f['entity_scope']['link_ref']]['detail']['parent_phase'] == 'POST' for f in impact)
    reg = registry_for(inputs, protocol=True, dependency=False)
    c = validate_catalog(*inputs)
    pre_link = next(f for f in c.document['facts'] if f['statistic'] == 'relation_record_count' and f['phase'] == 'PRE')
    attest(reg, c, 'dependency', dict(relation_fact_id=pre_link['fact_id'], level=3), [pre_link['source_alias']])
    limited = evaluate_rules(*inputs, cfg, reg, input_origin='synthetic')
    assert not any(f['family'] == 'R-IM' for f in limited['analytical']['findings'])
    assert any('RELATION_UNVERIFIED' in e['reason_codes'] for e in limited['analytical']['evaluations'])


def test_ps_zero_eligible_reference_fraction_is_unknown_not_zero(tmp_path):
    table = trace_table().take(pa.array([4, 5, 6, 7]))
    inputs = capture(tmp_path/'capture', {'traces': table}, duration_unit='ms', role_column='role')
    params = dict(**change_parameters(), min_paired_fraction=1., equivalence_tolerance=0.)
    result = evaluate_rules(*inputs, configuration(profile('R-PS', 'client_change_server_equivalent', params)), registry_for(inputs), input_origin='synthetic')
    assert 'PAIRING_COVERAGE_UNKNOWN' in result['analytical']['evaluations'][0]['reason_codes']
    source = next(s for s in inputs[1]['sources'] if s['source'] == 'traces')
    pre = next(row for row in source['details']['coverage_by_phase'] if row['phase'] == 'PRE')
    assert pre['paired_fraction'] is None
    assert not result['analytical']['findings']


def test_ps_documented_but_different_duration_units_are_not_converted(tmp_path):
    table = trace_table()
    table = table.append_column('durationUnit', pa.array(['ms' if role == 'CLIENT' else 'us' for role in table['role'].to_pylist()]))
    inputs = capture(tmp_path/'capture', {'traces': table}, role_column='role', duration_unit_column='durationUnit')
    params = dict(**change_parameters(), min_paired_fraction=1., equivalence_tolerance=0.)
    result = evaluate_rules(*inputs, configuration(profile('R-PS', 'client_change_server_equivalent', params)), registry_for(inputs), input_origin='synthetic')
    assert 'DURATION_UNIT_UNVERIFIED' in result['analytical']['evaluations'][0]['reason_codes']
    assert not result['analytical']['findings']
    assert {'ms', 'us'} <= {f['unit']['unit'] for f in inputs[0]['facts']}


def test_la_own_semantics_not_inferred_from_metric_name(tmp_path):
    inputs = metric_capture(tmp_path/'capture')
    result = evaluate_rules(*inputs, configuration(profile('R-LA', 'S', change_parameters())),
        registry_for(inputs, measurement=False), input_origin='synthetic')
    assert result['analytical']['evaluations'][0]['reason_codes'] == ['METRIC_KIND_UNVERIFIED']
