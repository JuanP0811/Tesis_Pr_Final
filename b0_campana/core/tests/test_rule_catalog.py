import copy
import hashlib
import json

import pytest

from rca_b0.errors import BundleError
from rca_b0.fact_catalog import load_catalog_bytes, validate_catalog
from rca_b0.models import canonical, identity
from rca_b0.rule_models import digest
from p72_synthetic import metric_capture, trace_capture, refresh


def test_catalog_current_extractor_contract_and_immutable_snapshot(tmp_path):
    inputs = metric_capture(tmp_path/'capture')
    c = validate_catalog(*inputs)
    before = c.catalog_sha256
    inputs[0]['facts'][0]['entity'] = 'modified-after-validation'
    assert c.catalog_sha256 == before
    assert all(f['entity'] == 'service-a' for f in c.document['facts'])
    mutable_view = c.document
    mutable_view['facts'].clear()
    assert c.document['facts']


@pytest.mark.parametrize('mutation,code', [
    ('root', 'FACT_ROOT_SCHEMA'), ('version', 'FACT_VERSION'), ('hash', 'FACT_ANALYTICAL_HASH'),
    ('id', 'FACT_ID_MISMATCH'), ('source', 'FACT_SOURCE_REFERENCE'), ('window', 'FACT_WINDOW'),
    ('counts', 'FACT_SCOPE_COUNTS'), ('scope_digest', 'FACT_SCOPE_DIGEST'), ('rows', 'FACT_ROW_REFERENCE'),
    ('entity', 'FACT_ENTITY'), ('extra_value', 'PRIVATE_METADATA'), ('semantic_config', 'FACT_SEMANTIC_CONFIG'),
    ('audit_counts', 'FACT_SOURCE_COUNTS'), ('audit_alias', 'FACT_SOURCE_REFERENCE'),
])
def test_catalog_integrity_and_semantic_invariants(tmp_path, mutation, code):
    doc, audit, raw = metric_capture(tmp_path/'capture')
    f = next(f for f in doc['facts'] if f['statistic'] == 'distribution_summary' and f['phase'] == 'PRE')
    if mutation == 'root': doc['unexpected_annotation'] = 'not allowed'
    elif mutation == 'version': doc['facts_format_version'] = '99.0'
    elif mutation == 'hash': audit['analytical_sha256'] = '0'*64
    elif mutation == 'id': f['fact_id'] = 'fact-'+'0'*24
    elif mutation == 'source': f['source_alias'] = 'src-'+'f'*12
    elif mutation == 'window': f['scopes'][0]['window']['start'] += 1
    elif mutation == 'counts': f['scopes'][0]['n_valid'] += 1
    elif mutation == 'scope_digest': f['scopes'][0]['selection_sha256'] = 'bad'
    elif mutation == 'rows': f['scopes'][0]['row_index_examples'] = [999999]
    elif mutation == 'entity': f['entity'] = 'another-owner'
    elif mutation == 'extra_value': f['value']['expected_service'] = 'not allowed'
    elif mutation == 'semantic_config': audit['execution_config']['context_records'] += 1
    elif mutation == 'audit_counts': next(s for s in audit['sources'] if s['source'] == 'metrics')['rows_outside'] += 1
    elif mutation == 'audit_alias': audit['sources'][0]['alias'] = 'src-'+'f'*12
    if mutation not in ('hash',):
        audit['analytical_sha256'] = digest(doc)
    if mutation not in ('id', 'root', 'version', 'hash'):
        refresh(doc, audit)
    with pytest.raises(BundleError, match=code):
        validate_catalog(doc, audit, raw)


def test_catalog_manifest_bytes_altered_is_technical_error(tmp_path):
    doc, audit, raw = metric_capture(tmp_path/'capture')
    with pytest.raises(BundleError, match='FACT_MANIFEST_HASH'):
        validate_catalog(doc, audit, raw+b' ')


def test_catalog_exact_duplicate_dedup_without_losing_input_hash(tmp_path):
    doc, audit, raw = metric_capture(tmp_path/'capture')
    original = validate_catalog(doc, audit, raw)
    doc['facts'].append(copy.deepcopy(doc['facts'][0]))
    audit['analytical_sha256'] = digest(doc)
    changed = validate_catalog(doc, audit, raw)
    assert changed.exact_duplicates_ignored == 1
    assert changed.catalog_sha256 == original.catalog_sha256
    assert changed.input_analytical_sha256 != original.input_analytical_sha256


def test_catalog_bad_json_or_changed_artifact_is_not_not_assessable(tmp_path):
    doc, audit, raw = metric_capture(tmp_path/'capture')
    facts_bytes, audit_bytes = canonical(doc).encode(), canonical(audit).encode()
    kwargs = dict(facts_sha256=hashlib.sha256(facts_bytes).hexdigest(),
                  audit_sha256=hashlib.sha256(audit_bytes).hexdigest(), max_artifact_bytes=1_000_000)
    assert load_catalog_bytes(facts_bytes, audit_bytes, raw, **kwargs).document['facts']
    with pytest.raises(BundleError, match='FACT_ARTIFACT_HASH'):
        load_catalog_bytes(facts_bytes+b' ', audit_bytes, raw, **kwargs)
    duplicate = b'{"x":1,"x":2}'
    kwargs['facts_sha256'] = hashlib.sha256(duplicate).hexdigest()
    with pytest.raises(BundleError, match='FACT_DUPLICATE_JSON_KEY'):
        load_catalog_bytes(duplicate, audit_bytes, raw, **kwargs)
    kwargs['max_artifact_bytes'] = 1
    with pytest.raises(BundleError, match='FACT_ARTIFACT_LIMIT'):
        load_catalog_bytes(duplicate, audit_bytes, raw, **kwargs)


@pytest.mark.parametrize('raw_json', [b'{"n":NaN}', b'{"n":Infinity}', b'\xff'])
def test_catalog_rejects_nonfinite_and_invalid_encoding(tmp_path, raw_json):
    doc, audit, raw = metric_capture(tmp_path/'capture')
    audit_bytes = canonical(audit).encode()
    with pytest.raises(BundleError):
        load_catalog_bytes(raw_json, audit_bytes, raw, facts_sha256=hashlib.sha256(raw_json).hexdigest(),
            audit_sha256=hashlib.sha256(audit_bytes).hexdigest(), max_artifact_bytes=1_000_000)


def test_pair_phase_samples_differ_but_comparison_recipe_is_the_same(tmp_path):
    from rca_b0.rule_models import comparison_key
    inputs = trace_capture(tmp_path/'capture')
    paired = [f for f in inputs[0]['facts'] if f['population'] == 'paired_client']
    assert paired[0]['filters']['paired_valid_duration_population_sha256'] != paired[1]['filters']['paired_valid_duration_population_sha256']
    assert comparison_key(paired[0]) == comparison_key(paired[1])
    altered = copy.deepcopy(paired[0])
    altered['source_sha256'] = 'f'*64
    assert comparison_key(altered) != comparison_key(paired[0])
    altered = copy.deepcopy(paired[0])
    altered['population'] = 'client_total'
    assert comparison_key(altered) != comparison_key(paired[0])


def test_persisted_catalog_boundary_preserves_hashes_under_fact_permutation(tmp_path):
    from rca_b0.rules import evaluate_catalog, evaluate_rules
    from p72_synthetic import profile, configuration, change_parameters, registry_for
    doc, audit, raw = metric_capture(tmp_path/'capture')
    registry = registry_for((doc, audit, raw))
    config = configuration(profile('R-LA', 'N', change_parameters()))
    expected = evaluate_rules(doc, audit, raw, config, registry, input_origin='synthetic')
    doc['facts'].reverse()
    refresh(doc, audit)
    facts_bytes, audit_bytes = canonical(doc).encode(), canonical(audit).encode()
    catalog = load_catalog_bytes(facts_bytes, audit_bytes, raw,
        facts_sha256=hashlib.sha256(facts_bytes).hexdigest(), audit_sha256=hashlib.sha256(audit_bytes).hexdigest(), max_artifact_bytes=1_000_000)
    got = evaluate_catalog(catalog, config, registry, input_origin='synthetic')
    assert got['analytical'] == expected['analytical']
    assert got['audit']['input_analytical_sha256'] == digest(doc)


def test_forged_catalog_snapshot_is_not_a_validation_bypass(tmp_path):
    from dataclasses import replace
    from rca_b0.rules import evaluate_catalog
    from p72_synthetic import configuration
    catalog = validate_catalog(*metric_capture(tmp_path/'capture'))
    forged = replace(catalog, catalog_sha256='f'*64)
    with pytest.raises(BundleError, match='FACT_CATALOG_HASH'):
        evaluate_catalog(forged, configuration(), {'registry_version': '1.0.0', 'entries': [], 'proofs': []}, input_origin='synthetic')


def test_audit_root_does_not_accept_extra_annotations(tmp_path):
    doc, audit, raw = metric_capture(tmp_path/'capture')
    audit['unexpected_annotation'] = 'not part of the factual contract'
    with pytest.raises(BundleError, match='FACT_AUDIT_SCHEMA'):
        validate_catalog(doc, audit, raw)


def test_nested_private_audit_metadata_is_rejected_without_reading_any_private_file(tmp_path):
    doc, audit, raw = metric_capture(tmp_path/'capture')
    audit['environment']['target_service'] = 'artificial-forbidden-label'
    with pytest.raises(BundleError, match='PRIVATE_METADATA'):
        validate_catalog(doc, audit, raw)
