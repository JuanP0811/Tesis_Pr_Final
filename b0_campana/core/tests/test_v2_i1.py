"""I1 only: artificial Metrics, exact oracles, missingness and source bindings."""
from dataclasses import replace
from fractions import Fraction
import json
from pathlib import Path
import sys

import pyarrow as pa
import pytest

from rca_b0.access import BundleAccess
from rca_b0.contracts import strict_json, validate_manifest
from rca_b0.errors import BundleError
from rca_b0.extraction import extract_bundle
from rca_b0.fact_catalog import validate_catalog
from rca_b0.models import canonical
from rca_b0.v2.detectors import evaluate_findings_v2, validate_findings_v2
from rca_b0.v2.models import (CounterRateRecipe, DetectorPolicy, MetricsSidecar,
    NativeComparisonBasis, ReadLimits, fraction, rational, signed_document)
from rca_b0.v2.observations import build_sidecar_v2, metric_groups, validate_sidecar_v2
from rca_b0.v2.units import UnitsContext

OFFSETS = [0, 1, 2, 240, 241, 242, 480, 481, 482]


@pytest.fixture(scope='module')
def units():
    # Existing metadata only: never follow occurrence/bundle/evidence/URL pointers.
    reports = Path(__file__).resolve().parents[1]/'reports'
    return UnitsContext.from_bytes((reports/'P7_units_v1/units_registry.v1.json').read_bytes(),
                                  (reports/'P7_units_v2/operational_units.v2.json').read_bytes())


@pytest.fixture
def run_i1(make_fact_bundle, units):
    def run(pre=None, post=None, *, values=None, times=None, field='service-a_load', kind='gauge',
            policy=None, recipe=None, basis=None, limits=None, long=False, origin='synthetic',
            timestamp_unit='s'):
        if values is None:
            pre = [10.]*9 if pre is None else pre
            post = [40.]*9 if post is None else post
            values = list(pre)+list(post)
            times = OFFSETS[:len(pre)] + [720+t for t in OFFSETS[:len(post)]]
        table = pa.table({'time':pa.array(times, type=pa.int64()),
                         field:pa.array(values, type=pa.float64())})
        if long:
            table = pa.table({'time':table['time'], 'entity':['service-a']*len(values),
                             'signal':['load']*len(values), 'value':table[field]})
        root, doc = make_fact_bundle({'metrics':table}, metric_kind=kind, metric_long=long)
        if timestamp_unit != 's':
            d = doc['sources'][0]
            d['timestamp']['unit'] = timestamp_unit
            next(u for u in d['units'] if u['field'] == 'time')['unit'] = timestamp_unit
            (root/'run_manifest.json').write_text(json.dumps(doc), encoding='utf-8')
        facts, audit = extract_bundle(root)
        raw = (root/'run_manifest.json').read_bytes()
        catalog = validate_catalog(facts, audit, raw)
        key = next(iter(metric_groups(catalog)))
        policy = policy or DetectorPolicy()
        sidecar = build_sidecar_v2(BundleAccess(root), validate_manifest(strict_json(raw)), catalog,
            policy, limits or ReadLimits(), units_context=units, input_origin=origin,
            basis_by_key={key:basis} if basis else None,
            counter_recipes={key:recipe} if recipe else None)
        result = evaluate_findings_v2(catalog, sidecar, units, policy)
        return dict(root=root, catalog=catalog, sidecar=sidecar, result=result, policy=policy, units=units)
    return run


def local(run):
    return next(e for e in run['result']['evaluations'] if e['family'] == 'R-LA')


def series(run):
    return run['sidecar'].document['analytical']['series'][0]


@pytest.mark.parametrize('before,after,grade,e', [
    (10,40,3,Fraction(3,5)), (10,30,2,Fraction(1,2)), (10,20,1,Fraction(1,3)),
    (0,1,3,Fraction(1)), (-10,10,3,Fraction(1)), (10,-10,3,Fraction(1)),
    (10,10,0,Fraction(0)), (0,0,0,Fraction(0)), (10,15,1,Fraction(1,5)),
    (10,12,0,Fraction(1,11)), (10,0,3,Fraction(1)),
])
def test_native_exact_effect_and_zero_fallback(run_i1, before, after, grade, e):
    run = run_i1([before]*9, [after]*9)
    obs = local(run)
    assert obs['status'] == ('triggered' if grade else 'not_triggered')
    assert obs['derived_values']['grade'] == grade
    assert fraction(obs['derived_values']['symmetric_effect']) == e
    assert obs['derived_values']['mad_ratio'] is None
    assert obs['derived_values']['zero_mad_fallback'] is True
    assert len(run['result']['findings']) == bool(grade)


def test_robust_mad_against_independent_oracle(run_i1):
    run = run_i1([9,10,11]*3, [29,30,31]*3)
    d = local(run)['derived_values']
    assert fraction(d['reference']) == 10
    assert fraction(d['reference_mad']) == 1
    assert fraction(d['analysis']) == 30
    assert fraction(d['mad_ratio']) == 20
    assert fraction(d['symmetric_effect']) == Fraction(1,2)
    assert d['grade'] == 2 and d['supporting_post_blocks'] == 3


def test_noise_is_not_a_shift(run_i1):
    obs = local(run_i1([0,10,20]*3, [10,20,30]*3))
    assert obs['status'] == 'not_triggered'
    assert 'BELOW_MAD_EFFECT' in obs['reason_codes']


def test_mad_zero_does_not_imply_constant(run_i1):
    obs = local(run_i1([0]*6+[1,2,3], [10]*9))
    assert obs['derived_values']['reference_constant'] is False
    assert obs['derived_values']['zero_mad_fallback'] is True
    assert obs['derived_values']['grade'] == 3


@pytest.mark.parametrize('post,trigger', [([10]*6+[100]*3, False), ([30]*6+[10]*3, True)])
def test_persistence_is_temporal_not_event_count(run_i1, post, trigger):
    obs = local(run_i1([10]*9, post))
    assert (obs['status'] == 'triggered') is trigger
    if trigger:
        assert obs['derived_values']['supporting_post_blocks'] == 2


def test_even_median_exact_arithmetic(run_i1):
    run = run_i1(values=[0,2,4,6,12,14,16,18], times=[0,240,480,481,720,960,1200,1201])
    d = local(run)['derived_values']
    assert fraction(d['reference']) == 3
    assert fraction(d['reference_mad']) == 2
    assert fraction(d['analysis']) == 15
    assert fraction(d['mad_ratio']) == 6


def test_extreme_binary64_no_overflow_in_v2(run_i1):
    maximum = sys.float_info.max
    run = run_i1([-maximum]*9, [maximum]*9)
    assert local(run)['derived_values']['grade'] == 3
    delta = fraction(local(run)['derived_values']['delta'])
    assert delta == 2*Fraction.from_float(maximum)
    json.dumps(run['result'], allow_nan=False)
    json.dumps(run['sidecar'].document, allow_nan=False)


@pytest.mark.parametrize('values,expected_status', [
    ([10,10,10,10,None], 'triggered'), ([10,10,10,None,None], 'not_assessable')])
def test_valid_fraction_boundary_with_all_blocks(run_i1, values, expected_status):
    run = run_i1(values=values+[40]*5, times=[0,240,480,481,482,720,960,1200,1201,1202])
    assert local(run)['status'] == expected_status
    assert series(run)['phases']['PRE']['counts']['null'] == values.count(None)


@pytest.mark.parametrize('invalid', [None, float('nan'), float('inf'), float('-inf')])
def test_all_missing_or_nonfinite_is_not_zero(run_i1, invalid):
    run = run_i1([invalid]*9, [40]*9)
    obs = local(run)
    assert obs['status'] == 'not_assessable' and obs['derived_values'] == {}
    assert series(run)['phases']['PRE']['median'] is None
    assert 'MISSING_PRE' in obs['reason_codes']


def test_null_and_invalid_masks_kept_separate(run_i1):
    run = run_i1(values=[10]*9+[None,float('nan'),float('inf'),float('-inf')]+[40]*9,
                 times=OFFSETS+[3,4,5,6]+[720+t for t in OFFSETS])
    assert series(run)['phases']['PRE']['counts'] == dict(finite=9, null=1, invalid=3)
    assert local(run)['status'] == 'not_assessable'


def test_missing_block_does_not_masquerade_as_normal(run_i1):
    run = run_i1(values=[10]*9+[40]*3, times=OFFSETS+[720,721,722])
    assert local(run)['status'] == 'not_assessable'
    assert 'MISSING_TEMPORAL_BLOCK' in local(run)['reason_codes']


def test_boundaries_outside_and_missing_timestamp(run_i1):
    run = run_i1(values=[10]*9+[40]*9+[99,99,99],
                 times=OFFSETS+[720+t for t in OFFSETS]+[None,1440,719])
    audit = run['sidecar'].document['audit']['series'][0]
    assert audit['discarded'] == dict(timestamp_missing=1, outside_windows=1)
    assert audit['phases']['PRE']['input_records'] == 10
    assert audit['phases']['POST']['input_records'] == 9


def test_timestamp_and_bin_medians_not_raw_median(run_i1):
    run = run_i1(values=[0,2,4,10,10,30,30,30],
                 times=[0,0,500,240000,480000,720000,960000,1200000], timestamp_unit='ms')
    bins = series(run)['phases']['PRE']['bins']
    # t=0 median(0,2)=1, t=.5s=4; bin median=2.5, distinct population from raw Facts.
    assert fraction(bins[0]['value']) == Fraction(5,2)
    assert fraction(series(run)['phases']['PRE']['median']) == 10


def test_duplicate_replication_cannot_change_derived_values(run_i1):
    base = run_i1()
    pairs = list(zip(OFFSETS+[720+t for t in OFFSETS], [10]*9+[40]*9))
    expanded = [p for p in pairs for _ in range(1000)]
    duplicate = run_i1(values=[v for _,v in expanded], times=[t for t,_ in expanded])
    assert local(base)['derived_values'] == local(duplicate)['derived_values']
    assert series(duplicate)['phases']['PRE']['counts']['finite'] == 9
    assert duplicate['sidecar'].document['audit']['series'][0]['phases']['PRE']['duplicates_ignored'] == 8991


def test_permutation_preserves_math_and_selection_semantics_only(run_i1):
    pairs = list(zip(OFFSETS+[720+t for t in OFFSETS], [10]*9+[40]*9))
    a = run_i1(values=[v for _,v in pairs], times=[t for t,_ in pairs])
    b = run_i1(values=[v for _,v in reversed(pairs)], times=[t for t,_ in reversed(pairs)])
    assert local(a)['derived_values'] == local(b)['derived_values']
    # Raw source hashes/selection refs legitimately differ; no ranking implemented.


def test_unknown_kind_and_unit_are_native_not_physical(run_i1):
    run = run_i1(kind='unknown')
    obs = local(run)
    assert obs['status'] == 'triggered'
    assert {'NATIVE_UNIT_UNKNOWN','COUNTER_NOT_EXCLUDED','OWNERSHIP_NOT_ESTABLISHED'} <= set(obs['quality_flags'])
    assert obs['claim_level'] == 'DESCRIPTIVE_NATIVE'
    assert run['result']['fault_family_hypothesis'] == 'unknown'
    assert run['result']['mechanism_claim_status'] == 'not_established'


def test_known_counter_never_uses_levels_without_recipe(run_i1):
    run = run_i1(kind='counter')
    assert local(run)['status'] == 'not_assessable'
    assert 'KNOWN_COUNTER_NO_RECIPE' in local(run)['reason_codes']


def test_counter_rates_reset_and_no_cross_phase_interval(run_i1):
    run = run_i1(values=[100,110,5,15,1000,1020,1040,1060], times=[0,1,2,3,720,721,722,723],
                 kind='counter', recipe=CounterRateRecipe('artificial counter instrument recipe'))
    pre, post = [series(run)['phases'][p] for p in ('PRE','POST')]
    assert pre['reset_intervals'] == 1
    assert pre['counts'] == dict(finite=2, null=0, invalid=1)
    assert [fraction(b['value']) for b in pre['bins']] == [10,10]
    assert [fraction(b['value']) for b in post['bins']] == [20,20,20]
    assert post['valid_bins'] == 3  # no 15->1000 interval crossing phase
    assert local(run)['status'] == 'not_assessable'  # missing temporal blocks, not a fake healthy result


def test_counter_rate_path_can_trigger_with_complete_coverage(run_i1):
    pre = [10*t for t in OFFSETS]
    post = [20*t for t in OFFSETS]
    run = run_i1(pre, post, kind='counter', recipe=CounterRateRecipe('artificial rate recipe'))
    assert local(run)['status'] == 'triggered'
    assert fraction(local(run)['derived_values']['reference']) == 10
    assert fraction(local(run)['derived_values']['analysis']) == 20


def test_counter_ambiguous_same_tick_not_arbitrary_first(run_i1):
    run = run_i1(values=[100,101,110,120,100,110,120], times=[0,0,1,2,720,721,722],
        kind='counter', recipe=CounterRateRecipe('artificial explicit recipe'))
    pre = series(run)['phases']['PRE']
    assert pre['ambiguous_timestamps'] == 1 and pre['invalid_intervals'] == 1
    assert [fraction(b['value']) for b in pre['bins']] == [10]


@pytest.mark.parametrize('flag', ['stable_scale','stable_transform','stable_filters','stable_population'])
def test_known_incomparability_blocks_only_that_series(run_i1, flag):
    run = run_i1(basis=replace(NativeComparisonBasis(), **{flag:False}))
    assert local(run)['status'] == 'not_assessable'
    assert 'SCALE_OR_POPULATION_MISMATCH' in local(run)['reason_codes']


def test_unattributable_raw_entity_is_not_invented(run_i1):
    run = run_i1(field='measurement')
    assert local(run)['status'] == 'not_assessable'
    assert series(run)['entity_key'] is None
    assert 'RAW_IDENTITY_UNATTRIBUTABLE' in local(run)['reason_codes']


def test_metrics_long_adapter_reused(run_i1):
    run = run_i1(long=True)
    assert local(run)['status'] == 'triggered'
    assert series(run)['field'] == 'value'


def test_remote_measurement_grade_is_capped_without_causal_claim(run_i1):
    run = run_i1(basis=NativeComparisonBasis(ownership='remote'))
    assert local(run)['derived_values']['grade'] == 3
    assert local(run)['derived_values']['effective_grade'] == 1


@pytest.mark.parametrize('direction,pre,post,trigger', [
    ('increase',10,40,True), ('decrease',10,40,False), ('decrease',40,10,True)])
def test_declared_direction_is_not_picked_after_observation(run_i1, direction, pre, post, trigger):
    obs = local(run_i1([pre]*9, [post]*9, policy=DetectorPolicy(direction=direction)))
    assert (obs['status'] == 'triggered') is trigger


def test_positive_scaling_is_invariant(run_i1):
    a = local(run_i1([9,10,11]*3, [29,30,31]*3))['derived_values']
    b = local(run_i1([72,80,88]*3, [232,240,248]*3))['derived_values']
    assert a['symmetric_effect'] == b['symmetric_effect'] and a['mad_ratio'] == b['mad_ratio']
    assert a['effective_grade'] == b['effective_grade']


def test_replay_refs_and_no_i2_i3_fields(run_i1):
    run = run_i1()
    before = canonical(run['catalog'].document)
    validate_findings_v2(run['result'], run['catalog'], run['sidecar'], run['units'], run['policy'])
    fact_ids = {f['fact_id'] for f in run['catalog'].document['facts']}
    finding = run['result']['findings'][0]
    assert set(finding['fact_refs']) <= fact_ids
    assert finding['derived_refs'] == [series(run)['observation_id']]
    assert finding['semantic_basis_refs'] == [series(run)['basis']['basis_id']]
    assert not {'selected_service','ranked_candidates','heuristic_score','top_k','diagnosis'} & set(run['result'])
    assert canonical(run['catalog'].document) == before


def test_pure_evaluator_needs_no_filesystem_or_network(run_i1, monkeypatch):
    run = run_i1()
    def denied(*args, **kwargs):
        raise AssertionError('I1 detector attempted I/O')
    import builtins
    import socket
    monkeypatch.setattr(builtins, 'open', denied)
    monkeypatch.setattr(Path, 'open', denied)
    monkeypatch.setattr(socket, 'socket', denied)
    assert evaluate_findings_v2(run['catalog'], run['sidecar'], run['units'], run['policy']) == run['result']


def test_tampered_derived_statistic_is_rejected_even_after_rehash(run_i1):
    run = run_i1()
    doc = run['sidecar'].document
    doc['analytical']['series'][0]['phases']['PRE']['median'] = rational(Fraction(999))
    # Repair both transport-level hashes: semantic replay of bins must still reject.
    row = doc['analytical']['series'][0]
    from rca_b0.rule_models import identifier
    row['observation_id'] = identifier('observation-', {k:v for k,v in row.items() if k!='observation_id'})
    payload = {k:v for k,v in doc.items() if k not in ('analytical_sha256','document_id')}
    forged = MetricsSidecar(canonical(signed_document(payload, 'sidecar-')))
    with pytest.raises(BundleError, match='V2_DERIVED_STATISTICS'):
        validate_sidecar_v2(forged, run['catalog'], run['policy'], run['units'])


def test_source_changes_and_real_origin_are_technical_errors(run_i1):
    run = run_i1()
    raw = run['catalog'].manifest_bytes
    args = (BundleAccess(run['root']), validate_manifest(strict_json(raw)), run['catalog'], run['policy'], ReadLimits())
    with pytest.raises(BundleError, match='V2_SYNTHETIC_ONLY_REQUIRED'):
        build_sidecar_v2(*args, units_context=run['units'], input_origin='authorized_capture')
    descriptor = run['catalog'].manifest['sources'][0]
    (run['root']/descriptor['relative_path']).write_bytes(b'artificial corrupted fixture')
    with pytest.raises(BundleError, match='HASH_MISMATCH'):
        build_sidecar_v2(*args, units_context=run['units'])


@pytest.mark.parametrize('limits', [ReadLimits(max_total_read_bytes=1), ReadLimits(max_second_pass_bytes=1),
                                  ReadLimits(max_records_per_series=1), ReadLimits(max_rows_per_source=1)])
def test_limits_are_errors_not_abstention(run_i1, limits):
    with pytest.raises(BundleError):
        run_i1(limits=limits)


@pytest.mark.parametrize('changes', [dict(min_bins=True), dict(min_valid_fraction=0.8),
    dict(min_effect=Fraction(0)), dict(direction='automatic'), dict(persistence_blocks=4),
    dict(grade_thresholds=(Fraction(1,5),Fraction(1,5),Fraction(3,5))), dict(purpose='approved_analysis')])
def test_policy_rejects_invalid_and_unapproved_config(changes):
    with pytest.raises(BundleError):
        replace(DetectorPolicy(), **changes).validate()


def test_policy_roundtrip_is_exact_and_closed():
    p = DetectorPolicy()
    assert DetectorPolicy.from_dict(json.loads(canonical(p.to_dict()))) == p
    bad = p.to_dict() | {'extra':True}
    with pytest.raises(BundleError):
        DetectorPolicy.from_dict(bad)


def test_existing_units_are_reused_without_activation(units, run_i1):
    ref = units.field_reference('metrics', 'adservice_cpu')
    assert ref['registry_sha256'] == '91e5b3251bce9826e04954a4ac61d85a124564f1a9296d9eac7063422354ea39'
    assert ref['operational_sha256'] == '78bf9ec0125cc605bb1c81963d14e998b15dc041a0538837ccc19c1d6a6c1a8d'
    assert ref['matched_field']['verified_unit'] == 'unknown'
    assert ref['applied_conversion'] is False and ref['physical_certification'] is False
    run = run_i1(field='adservice_cpu', kind='unknown')
    assert local(run)['status'] == 'triggered'
    assert series(run)['units_reference']['matched_field']['id'] == 'metrics.adservice_cpu'
    assert series(run)['unit']['unit'] == 'unknown'


def test_units_missing_field_is_not_guessed(units):
    ref = units.field_reference('metrics', 'service-a_load')
    assert ref['matched_field'] is None and ref['physical_certification'] is False


def _from_artificial_root(root, units, **options):
    facts, audit = extract_bundle(root)
    raw = (root/'run_manifest.json').read_bytes()
    catalog = validate_catalog(facts, audit, raw)
    policy = DetectorPolicy()
    sidecar = build_sidecar_v2(BundleAccess(root), validate_manifest(strict_json(raw)), catalog,
        policy, ReadLimits(), units_context=units, **options)
    return catalog, sidecar, evaluate_findings_v2(catalog, sidecar, units, policy)


@pytest.mark.parametrize('status,reason', [('unknown','NOT_VERIFIED'),('not_collected','NOT_COLLECTED'),
                                          ('unavailable','MISSING_CAPTURE')])
def test_metrics_absence_is_source_qa_not_zero(make_fact_bundle, units, status, reason):
    root, doc = make_fact_bundle({})
    doc['sources'][0]['availability'] = dict(status=status, reason_code=reason)
    (root/'run_manifest.json').write_text(json.dumps(doc), encoding='utf-8')
    _, sidecar, result = _from_artificial_root(root, units)
    assert sidecar.document['analytical']['series'] == []
    assert result['findings'] == [] and result['evaluations'] == []
    assert result['source_qa'][0]['availability']['status'] == status
    assert result['source_qa'][0]['absence_is_not_health'] is True
    assert sidecar.document['audit']['second_pass_compressed_bytes'] == 0


def test_unusable_service_does_not_block_other_raw_identity(make_fact_bundle, units):
    table = pa.table({'time':pa.array(OFFSETS+[720+t for t in OFFSETS], type=pa.int64()),
        'frontend_load':[10.]*9+[40.]*9, 'frontendservice_load':pa.array([None]*9+[30.]*9, type=pa.float64())})
    root, _ = make_fact_bundle({'metrics':table}, metric_kind='gauge')
    _, sidecar, result = _from_artificial_root(root, units)
    assert {r['entity'] for r in sidecar.document['analytical']['series']} == {'frontend','frontendservice'}
    assert {f['entity'] for f in result['findings']} == {'frontend'}
    assert len({r['entity_key'] for r in sidecar.document['analytical']['series']}) == 2


def test_snapshot_copy_cannot_mutate_sidecar(run_i1):
    run = run_i1()
    doc = run['sidecar'].document
    doc['analytical']['series'].clear()
    assert len(run['sidecar'].document['analytical']['series']) == 1


def test_changed_policy_is_dependency_error(run_i1):
    run = run_i1()
    with pytest.raises(BundleError, match='V2_DEPENDENCY_MISMATCH'):
        evaluate_findings_v2(run['catalog'], run['sidecar'], run['units'], DetectorPolicy(min_bins=4))


def test_checkpoint_cancellation_is_not_diagnostic(run_i1):
    run = run_i1()
    def cancel():
        raise BundleError('ARTIFICIAL_CANCELLED')
    with pytest.raises(BundleError, match='ARTIFICIAL_CANCELLED'):
        build_sidecar_v2(BundleAccess(run['root']), validate_manifest(strict_json(run['catalog'].manifest_bytes)),
            run['catalog'], run['policy'], ReadLimits(), cancel, units_context=run['units'])


def test_counter_recipe_needs_explicit_basis_and_correct_kind(run_i1):
    with pytest.raises(BundleError, match='V2_COUNTER_RECIPE'):
        run_i1(kind='counter', recipe=CounterRateRecipe(''))
    with pytest.raises(BundleError, match='V2_COUNTER_RECIPE_KIND'):
        run_i1(kind='gauge', recipe=CounterRateRecipe('artificial recipe'))


def test_units_prior_binding_checked_without_rediscovery():
    reports = Path(__file__).resolve().parents[1]/'reports'
    raw = (reports/'P7_units_v1/units_registry.v1.json').read_bytes()
    op = json.loads((reports/'P7_units_v2/operational_units.v2.json').read_text(encoding='utf-8'))
    op['prior_registry']['sha256'] = '0'*64
    with pytest.raises(BundleError, match='V2_UNITS_PRIOR_HASH'):
        UnitsContext.from_bytes(raw, canonical(op).encode('utf-8'))


def test_counter_does_not_bridge_null_timestamp_value(run_i1):
    run = run_i1(values=[100,None,120,130,100,110,120], times=[0,1,2,3,720,721,722],
        kind='counter', recipe=CounterRateRecipe('artificial explicit recipe'))
    pre = series(run)['phases']['PRE']
    assert pre['invalid_intervals'] == 2
    assert [fraction(b['value']) for b in pre['bins']] == [10]


def test_second_pass_accounting_and_replay(run_i1):
    run = run_i1()
    second = build_sidecar_v2(BundleAccess(run['root']), validate_manifest(strict_json(run['catalog'].manifest_bytes)),
        run['catalog'], run['policy'], ReadLimits(), units_context=run['units'])
    assert second == run['sidecar']
    audit = second.document['audit']
    assert audit['first_pass_compressed_bytes'] == audit['second_pass_compressed_bytes'] > 0
    assert len(audit['sources']) == 1  # only Metrics
