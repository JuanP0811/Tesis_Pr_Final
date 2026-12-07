import copy
import hashlib
import json

import pytest

from rca_b0 import final_contracts
from rca_b0.diagnosis import validate_diagnosis
from rca_b0.errors import BundleError
from rca_b0.evidence import validate_evidence
from rca_b0.pipeline import cross_reference_audit, finalize_pipeline
from rca_b0.semantic_registry import SemanticRegistry
from p73_synthetic import EXPORT, evaluate, fixture


def test_public_copy_is_exact_and_tampered_bytes_are_not_equivalent():
    from importlib.resources import files
    raw = files('rca_b0').joinpath('resources/evidence-package.schema.json').read_bytes()
    assert hashlib.sha256(raw).hexdigest() == final_contracts.PUBLIC_SCHEMA_SHA256
    assert final_contracts.verify_public_schema_bytes(raw)['properties']['schema_version']['const'] == '1.0.0-rc.1'
    with pytest.raises(BundleError, match='PUBLIC_SCHEMA_HASH_MISMATCH'):
        final_contracts.verify_public_schema_bytes(raw+b' ')


def test_absent_public_schema_blocks_export_honestly(tmp_path, monkeypatch):
    f, config, *_ = fixture(tmp_path/'capture')
    monkeypatch.setattr(final_contracts, 'PUBLIC_SCHEMA', None)
    with pytest.raises(BundleError, match='P6_7_PUBLIC_SCHEMA_NOT_AVAILABLE'):
        evaluate(f, config)


@pytest.mark.parametrize('mutation', ['extra', 'wrong_source', 'duplicate_id', 'dataset', 'alias', 'numeric_null', 'arithmetic', 'unit', 'mechanism', 'dangling_fact'])
def test_evidence_schema_and_independent_mapping_reject_tamper(tmp_path, mutation):
    f, cfg, *_ = fixture(tmp_path/'capture')
    out = evaluate(f, cfg)
    package, audit = copy.deepcopy((out['evidence_package'], out['evidence_audit']))
    row = package['evidences'][0]
    if mutation == 'extra': row['sample_size'] = 1
    elif mutation == 'wrong_source': row['source'] = 'network'
    elif mutation == 'duplicate_id': package['evidences'].append(copy.deepcopy(row))
    elif mutation == 'dataset': row['provenance']['dataset'] = 'another-collection'
    elif mutation == 'alias': row['provenance']['source_file'] = 'src-'+'f'*12
    elif mutation == 'numeric_null': row['comparisons'][0]['reference_value'] = None
    elif mutation == 'arithmetic': row['comparisons'][0]['absolute_change'] = 999
    elif mutation == 'unit': row['comparisons'][0]['unit'] = 'ms'
    elif mutation == 'mechanism': row['interpretation']['fault_family'] = 'loss'
    else: audit['bindings'][0]['fact_ids'] = ['fact-'+'0'*24]
    with pytest.raises(BundleError):
        validate_evidence(package, audit, f['catalog'], out['rule_run'], out['ranking_decision'],
            SemanticRegistry(f['semantic_registry'], f['catalog'], input_origin='synthetic'), cfg['export_policy'],
            semantic_registry=f['semantic_registry'], technical_contracts=f['technical_contracts'])


@pytest.mark.parametrize('mutation', ['selected', 'reason', 'probability', 'evidence', 'candidate', 'strategy'])
def test_diagnosis_never_reranks_or_adds_unpublished_references(tmp_path, mutation):
    f, cfg, *_ = fixture(tmp_path/'capture', 'tie')
    out = evaluate(f, cfg)
    diagnosis = copy.deepcopy(out['diagnosis'])
    if mutation == 'selected': diagnosis['selected_service'] = diagnosis['candidate_services'][0]['service_key']
    elif mutation == 'reason': diagnosis['abstention_reason'] = 'NO_SUFFICIENT_CANDIDATE'
    elif mutation == 'probability': diagnosis['confidence'] = .9
    elif mutation == 'evidence': diagnosis['evidence_refs'].append('evidence-fiction')
    elif mutation == 'candidate': diagnosis['candidate_services'].pop()
    else: diagnosis['strategy'] = 'lexicographic_v0.1_proposed'
    with pytest.raises(BundleError):
        validate_diagnosis(diagnosis, f['catalog'], out['rule_run'], out['ranking_decision'], out['evidence_package'], out['evidence_audit'], cfg['export_policy'])


@pytest.mark.parametrize('minimum', [0, 1])
def test_insufficient_evidence_budget_blocks_without_changing_ranking(tmp_path, minimum):
    f, cfg, *_ = fixture(tmp_path/'capture')
    original = copy.deepcopy(f['rule_run'])
    cfg['export_policy']['max_evidences'] = minimum
    with pytest.raises(BundleError, match='EXPORT_PREMISES_INCOMPLETE'):
        evaluate(f, cfg)
    assert f['rule_run'] == original


def test_exact_premise_budget_publishes_selection_without_filling_quota(tmp_path):
    f, cfg, *_ = fixture(tmp_path/'capture')
    cfg['export_policy']['max_evidences'] = 2
    out = evaluate(f, cfg)
    assert len(out['evidence_package']['evidences']) == 2
    assert out['diagnosis']['selected_service']
    assert out['evidence_audit']['all_selection_premises_represented']
    assert not any('fault_identification' in e['interpretation']['diagnostic_function'] for e in out['evidence_package']['evidences'])


def test_abstained_pipeline_can_export_zero_evidences_and_no_dangling_refs(tmp_path):
    f, cfg, *_ = fixture(tmp_path/'capture', 'tie')
    cfg['export_policy']['max_evidences'] = 0
    out = evaluate(f, cfg)
    assert not out['evidence_package']['evidences']
    assert out['diagnosis']['abstention_reason'] == 'SUBSTANTIVE_TIE'
    assert not out['diagnosis']['evidence_refs']
    assert out['evidence_audit']['omitted_evidence_ids']


def test_zero_baseline_omits_relative_change_and_unknown_unit(tmp_path):
    f, cfg, *_ = fixture(tmp_path/'capture', 'insufficiency', states={'service-a': (0., 0., 5., 7.)})
    out = evaluate(f, cfg)
    comparisons = [c for e in out['evidence_package']['evidences'] for c in e.get('comparisons', [])]
    assert comparisons and all(c['reference_value'] == 0 and 'relative_change' not in c and 'unit' not in c for c in comparisons)
    assert out['diagnosis']['selected_service'] is None


def test_nonfinite_observations_remain_quality_not_json_numbers(tmp_path):
    f, cfg, *_ = fixture(tmp_path/'capture', 'insufficiency', states={'service-a': (1., float('inf'), None, 5.)})
    out = evaluate(f, cfg)
    raw = json.dumps(out, allow_nan=False)
    assert 'Infinity' not in raw and 'NaN' not in raw
    assert out['diagnosis']['selected_service'] is None
    assert any(recipe['scopes'][0]['n_invalid'] for b in out['evidence_audit']['bindings'] for recipe in b['recipes'])


@pytest.mark.parametrize('artifact', ['run', 'decision', 'proof'])
def test_actual_intermediate_integrity_is_required_not_just_shape(tmp_path, artifact):
    f, cfg, *_ = fixture(tmp_path/'capture')
    out = evaluate(f, cfg)
    run, decision, registry = copy.deepcopy((out['rule_run'], out['ranking_decision'], f['semantic_registry']))
    if artifact == 'run': run['analytical']['findings'][0]['finding_id'] = 'invalid'
    elif artifact == 'decision': decision['analytical']['selected_service'] = 'service-'+'0'*64
    else: registry['proofs'][0]['claim_sha256'] = '0'*64
    with pytest.raises(BundleError):
        finalize_pipeline(f['catalog'], run, decision, rule_configuration=f['rule_configuration'], ranking_policy=f['policy'],
            semantic_registry=registry, technical_contracts=f['technical_contracts'], export_configuration=cfg['export_policy'], input_origin='synthetic')


def test_cross_reference_checker_rejects_a_forged_binding(tmp_path):
    f, cfg, *_ = fixture(tmp_path/'capture')
    out = evaluate(f, cfg)
    out['evidence_audit']['bindings'][0]['represented_refs'].append('proof-fiction')
    with pytest.raises(BundleError, match='EVIDENCE_REFERENCE_MISMATCH'):
        cross_reference_audit(f['catalog'], out)


@pytest.mark.parametrize('mutation', ['extra_property', 'negative_resource', 'source_hash', 'self_hash'])
def test_run_report_schema_and_mapping_are_independently_checked(tmp_path, mutation):
    from rca_b0.final_contracts import encode
    from rca_b0.launcher import run_pipeline
    from rca_b0.run_report import validate_run_report
    from p73_synthetic import load_output
    f, cfg, source, settings, destination = fixture(tmp_path/'capture')
    run_pipeline(source, settings, destination, synthetic_only=True)
    loaded = load_output(destination)
    result = evaluate(f, cfg)
    report = copy.deepcopy(loaded['run_report'])
    resources = copy.deepcopy(report['resources'])
    outputs = {name+'.json': encode(obj) for name, obj in loaded.items() if name != 'run_report'}
    if mutation == 'extra_property': report['annotation'] = 'not part of contract'
    elif mutation == 'negative_resource': report['resources']['wall_seconds'] = -1
    elif mutation == 'source_hash': report['sources'][0]['sha256'] = '0'*64
    else: report['outputs']['run_report.json'] = '0'*64
    with pytest.raises(BundleError):
        validate_run_report(report, loaded['facts'], loaded['extraction_audit'], f['catalog'].manifest,
                            result, cfg, outputs, resources, loaded['run_report']['configuration_transport'])
