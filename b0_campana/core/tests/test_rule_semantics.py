import copy

import pyarrow as pa
import pytest

from rca_b0.errors import BundleError
from rca_b0.fact_catalog import validate_catalog
from rca_b0.rule_models import comparison_key, digest, identifier
from rca_b0.semantic_registry import SemanticRegistry, entry_claim
from rca_b0.rules import evaluate_rules
from p72_synthetic import (capture, metric_capture, trace_capture, trace_table, attest, empty_registry,
                           registry_for, profile, configuration, change_parameters, coverage)


@pytest.mark.parametrize('status', ['proposed', 'unresolved', 'verified'])
def test_frontend_identity_only_fuses_with_bound_verified_proof(tmp_path, status):
    trace = trace_table(roles=False)
    idx = trace.schema.get_field_index('serviceName')
    trace = trace.set_column(idx, 'serviceName', pa.array(['frontendservice']*len(trace)))
    inputs = capture(tmp_path/'capture', {'metrics': pa.table({'time': [0, 1, 720, 721], 'frontend_load': [1., 3., 5., 7.]}), 'traces': trace})
    catalog = validate_catalog(*inputs)
    metrics = next(s['alias'] for s in catalog.manifest['sources'] if s['source'] == 'metrics')
    traces = next(s['alias'] for s in catalog.manifest['sources'] if s['source'] == 'traces')
    reg = empty_registry()
    attest(reg, catalog, 'identity', dict(canonical_name='frontend', canonical_kind='service', members=[
        dict(source_alias=metrics, raw_kind='metric_owner', raw_name='frontend'),
        dict(source_alias=traces, raw_kind='span_owner', raw_name='frontendservice')]), [metrics, traces], status=status)
    registry = SemanticRegistry(reg, catalog, input_origin='synthetic')
    a, b = registry.resolve(metrics, 'frontend'), registry.resolve(traces, 'frontendservice')
    assert a['local_key'] != b['local_key']
    if status == 'verified':
        assert a['canonical_key'] == b['canonical_key'] and a['canonical_key'] is not None
    else:
        assert a['canonical_key'] is None and b['canonical_key'] is None


def test_conflicting_verified_aliases_are_config_error(tmp_path):
    inputs = capture(tmp_path/'capture', {'metrics': pa.table({'time': [0, 1, 720, 721],
        'service-a_load': [1., 3., 5., 7.], 'service-b_load': [1., 3., 5., 7.]})})
    c = validate_catalog(*inputs)
    alias = next(s['alias'] for s in c.manifest['sources'] if s['source'] == 'metrics')
    members = [dict(source_alias=alias, raw_kind='metric_owner', raw_name=n) for n in ('service-a', 'service-b')]
    reg = empty_registry()
    for name in ('service-a', 'service-b'):
        attest(reg, c, 'identity', dict(canonical_name=name, canonical_kind='service', members=members), [alias])
    with pytest.raises(BundleError, match='CONFIG_INVALID'):
        SemanticRegistry(reg, c, input_origin='synthetic')


@pytest.mark.parametrize('change,code', [('proof_missing', 'REGISTRY_PROOF_REQUIRED'),
    ('payload_changed', 'REGISTRY_ENTRY_HASH'), ('scope_changed', 'REGISTRY_SCOPE_MISMATCH'),
    ('proof_claim_changed', 'REGISTRY_PROOF_HASH'), ('proof_reference_changed', 'REGISTRY_PROOF_REFERENCE')])
def test_receipts_are_bound_to_scope_claim_and_hash(tmp_path, change, code):
    inputs = metric_capture(tmp_path/'capture')
    c = validate_catalog(*inputs)
    reg = registry_for(inputs)
    if change == 'proof_missing': reg['entries'][0]['proof_refs'] = []
    elif change == 'payload_changed': reg['entries'][0]['payload']['stable_scale'] = False
    elif change == 'scope_changed': reg['entries'][0]['scope']['manifest_sha256'] = 'f'*64
    elif change == 'proof_claim_changed': reg['proofs'][0]['claim_sha256'] = 'f'*64
    else: reg['entries'][0]['proof_refs'] = ['proof-'+'f'*64]
    with pytest.raises(BundleError, match=code):
        SemanticRegistry(reg, c, input_origin='synthetic')


def test_proposed_dependency_does_not_upgrade_observed_parent_child(tmp_path):
    from rca_b0.correlation import correlate
    inputs = trace_capture(tmp_path/'capture', roles=False)
    c = validate_catalog(*inputs)
    reg = empty_registry()
    f = next(f for f in c.document['facts'] if f['statistic'] == 'relation_record_count')
    attest(reg, c, 'dependency', dict(relation_fact_id=f['fact_id'], level=3), [f['source_alias']], status='proposed')
    links, _ = correlate(c, SemanticRegistry(reg, c, input_origin='synthetic'))
    assert {l['level'] for l in links} == {1, 2}


def test_false_stability_flag_blocks_comparison(tmp_path):
    inputs = metric_capture(tmp_path/'capture')
    c = validate_catalog(*inputs)
    reg = empty_registry()
    f = next(f for f in c.document['facts'] if f['statistic'] == 'distribution_summary')
    attest(reg, c, 'comparability', dict(key=comparison_key(f), stable_scale=False, stable_transform=True,
        stable_aggregation=True, stable_filters=True, stable_population=True, population_basis='captured_records'), [f['source_alias']])
    result = evaluate_rules(*inputs, configuration(profile('R-LA', 'N', change_parameters())), reg, input_origin='synthetic')
    assert result['analytical']['evaluations'][0]['reason_codes'] == ['NATIVE_COMPARABILITY_UNVERIFIED']


def test_no_cross_capture_attestation_reuse(tmp_path):
    a = metric_capture(tmp_path/'a')
    b = metric_capture(tmp_path/'b', post=(6., 8.))
    with pytest.raises(BundleError, match='REGISTRY_SCOPE_MISMATCH'):
        evaluate_rules(*b, configuration(profile('R-LA', 'N', change_parameters())), registry_for(a), input_origin='synthetic')


def test_physical_receipt_cannot_promote_unknown_fact_unit(tmp_path):
    inputs = trace_capture(tmp_path/'capture', duration_unit='unknown')
    c = validate_catalog(*inputs)
    reg = registry_for(inputs, measurement=False)
    seen = set()
    for f in c.document['facts']:
        if f['statistic'] != 'distribution_summary' or comparison_key(f) in seen:
            continue
        seen.add(comparison_key(f))
        attest(reg, c, 'measurement', dict(key=comparison_key(f), metric_kind='duration', ownership='own',
            purpose='business', owner_kind='service', physical_unit='us', physical_status='confirmed'), [f['source_alias']])
    cfg = configuration(profile('R-PS', 'client_change_server_equivalent', dict(**change_parameters(), min_paired_fraction=1., equivalence_tolerance=0.)))
    result = evaluate_rules(*inputs, cfg, reg, input_origin='synthetic')
    assert 'DURATION_UNIT_UNVERIFIED' in result['analytical']['evaluations'][0]['reason_codes']
    assert all(f['unit']['unit'] == 'unknown' for f in inputs[0]['facts'] if f['statistic'] == 'distribution_summary')


def test_operation_pairing_coverage_is_not_invented_from_source_fraction(tmp_path):
    inputs = trace_capture(tmp_path/'capture')
    params = dict(**change_parameters(), min_paired_fraction=1., equivalence_tolerance=0., pairing_coverage_scope='operation')
    result = evaluate_rules(*inputs, configuration(profile('R-PS', 'client_change_server_equivalent', params)), registry_for(inputs), input_origin='synthetic')
    assert 'PAIRING_COVERAGE_SCOPE_UNAVAILABLE' in result['analytical']['evaluations'][0]['reason_codes']
    assert not result['analytical']['findings']
