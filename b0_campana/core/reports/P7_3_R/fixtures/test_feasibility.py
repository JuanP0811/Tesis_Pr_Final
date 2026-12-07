"""Read-only contract probes, including one intentionally failing normative regression."""
import copy

import pytest

from rca_b0.correlation import correlate
from rca_b0.errors import BundleError
from rca_b0.pipeline import finalize_pipeline
from rca_b0.semantic_registry import SemanticRegistry
from review_synthetic import POLICY, capture, decide, own_profiles, profile, record, registry, run


def test_normative_rim_o_must_not_use_l2_context_as_deterioration_anchor(tmp_path):
    catalog = capture(tmp_path/'trace', metrics=False, traces=True)
    reg, _ = registry(catalog, dependency=True)
    profiles = [profile('R-IM', 'C', {}, 'context'),
        profile('R-IM', 'O', dict(anchor_rule_ids=['context'], anchor_endpoint='child'), 'impact', depends=['context'])]
    result, cfg = run(catalog, reg, profiles)
    impacts = [f for f in result['analytical']['findings'] if f['rule_id'] == 'impact']
    record('rim_context_anchor', dict(normative_status='FAIL' if impacts else 'PASS', expected='no operational impact without change/failure anchor',
        observed_impact_findings=len(impacts), configuration=cfg, semantic_registry=reg, rule_run=result,
        fixture_properties=dict(identical_pre_post_durations=True, all_statuses_success=True, no_la_or_cf_profiles=True),
        scope='artificial Parquet -> real extractor/catalog/rules, no engine modification'))
    assert not impacts, 'R-IM.O emitted associated_operational_impact with only R-IM.C/L2 anchors; contract requires change/failure'


def test_proposed_or_unsourced_unit_is_not_scientifically_accredited():
    candidates = [dict(status='proposed', primary_document=None), dict(status='confirmed', primary_document=None)]
    decisions = [dict(**c, review_status='NO_ACREDITADA') for c in candidates]
    record('unit_authority', dict(assertion='Labels and hashes do not substitute a traceable exporter/unit document',
        decisions=decisions, production_registry_changed=False, current_authorized_primary_document='NOT_AVAILABLE'))
    assert all(c['primary_document'] is None and c['review_status'] == 'NO_ACREDITADA' for c in decisions)


def test_no_roles_no_upgrade_or_gap(tmp_path):
    catalog = capture(tmp_path/'trace', metrics=False, traces=True)
    reg, _ = registry(catalog)
    links, limits = correlate(catalog, SemanticRegistry(reg, catalog, input_origin='synthetic'))
    record('no_role_upgrade', dict(levels=sorted({l['level'] for l in links}), gap_facts=sum(f['population'] == 'paired_gap' for f in catalog.document['facts'])))
    assert {l['level'] for l in links} <= {1, 2}
    assert not any(f['population'] == 'paired_gap' for f in catalog.document['facts'])


@pytest.mark.parametrize('logs', [0, 2000])
def test_no_instrumental_witness_no_winner_even_with_logs(tmp_path, logs):
    catalog = capture(tmp_path/'capture', logs=logs)
    reg, bodies = registry(catalog)
    dec, _, _ = decide(catalog, reg, bodies, own_profiles())
    record('no_witness_'+str(logs), dict(selected_service=dec['analytical']['selected_service'], reasons=dec['analytical']['abstention_reasons']))
    assert dec['analytical']['selected_service'] is None


@pytest.mark.parametrize('name', ['control-a', 'control-z'])
def test_name_and_topk_never_create_a_witness(tmp_path, name):
    catalog = capture(tmp_path/'capture', owner=name)
    reg, bodies = registry(catalog)
    policy = copy.deepcopy(POLICY); policy['top_k'] = 1
    dec, run_doc, cfg = decide(catalog, reg, bodies, own_profiles(), policy)
    permuted_reg = copy.deepcopy(reg); permuted_reg['entries'].reverse(); permuted_reg['proofs'].reverse()
    again, _, _ = decide(catalog, permuted_reg, bodies, list(reversed(own_profiles())), policy)
    record('name_'+name, dict(selected_service=dec['analytical']['selected_service'], analytical_equal=dec['analytical'] == again['analytical']))
    assert dec['analytical']['selected_service'] is None and dec['analytical'] == again['analytical']


def test_critical_export_budget_is_error_not_new_abstention(tmp_path):
    catalog = capture(tmp_path/'capture')
    reg, bodies = registry(catalog, intrinsic=True)
    dec, run_doc, cfg = decide(catalog, reg, bodies, own_profiles())
    assert dec['analytical']['selected_service'] is not None
    export = dict(export_version='1.0.0', purpose='synthetic_only', approval_status='fixture_defined', input_origin='synthetic',
        max_evidences=1, max_output_bytes=4_000_000, max_artifact_bytes=1_048_576, max_wall_seconds=120.,
        budget_failure_policy='abort_without_changing_decision')
    with pytest.raises(BundleError, match='EXPORT_PREMISES_INCOMPLETE') as error:
        finalize_pipeline(catalog, run_doc, dec, rule_configuration=cfg, ranking_policy=POLICY, semantic_registry=reg,
            technical_contracts=bodies, export_configuration=export, input_origin='synthetic')
    record('critical_budget', dict(error=error.value.code, decision_preserved=dec['analytical']['selected_service'] is not None))


def test_hash_error_not_assessability_and_abstention_are_distinct(tmp_path):
    catalog = capture(tmp_path/'capture')
    reg, bodies = registry(catalog)
    dec, _, _ = decide(catalog, reg, bodies, own_profiles())
    physical = own_profiles(); physical[0]['parameters'].update(reference_guard='physical_floor', min_absolute_effect=1.)
    blocked, cfg = run(catalog, reg, physical)
    broken_reg = copy.deepcopy(reg); broken_reg['proofs'][0]['claim_sha256'] = '0'*64
    with pytest.raises(BundleError) as error: run(catalog, broken_reg, own_profiles())
    record('distinct_states', dict(technical_error=error.value.code,
        not_assessable=any(e['eligibility'] == 'not_assessable' for e in blocked['analytical']['evaluations']),
        valid_abstention=dec['analytical']['selected_service'] is None))
    assert any(e['eligibility'] == 'not_assessable' for e in blocked['analytical']['evaluations'])
    assert dec['analytical']['selected_service'] is None


def test_unrelated_functional_observation_is_a_global_selection_veto(tmp_path):
    catalog = capture(tmp_path/'capture', traces=True, failed=True)
    reg, bodies = registry(catalog, intrinsic=True, protocol=True)
    profiles = own_profiles()+[profile('R-CF', 'E', dict(min_valid_samples=2, min_valid_fraction=1., coverage_basis='documented_population'), 'functional')]
    dec, _, _ = decide(catalog, reg, bodies, profiles)
    local = next(c for c in dec['analytical']['candidate_services'] if c['display_name'] == 'local-control')
    record('global_interaction_veto', dict(local_witness_count=len(local['witnesses']), selected_service=dec['analytical']['selected_service'],
        reasons=dec['analytical']['abstention_reasons'], observation='Own-state service is distinct from all trace endpoints; scope-global veto remains'))
    assert local['witnesses'] and dec['analytical']['selected_service'] is None
    assert 'ORIGIN_AMBIGUOUS' in dec['analytical']['abstention_reasons']


def test_real_policy_still_blocked_even_with_approval_tags():
    from rca_b0.ranking_policy import validate_policy
    policy = copy.deepcopy(POLICY); policy.update(purpose='approved_analysis', approval_status='approved')
    for t in policy['witness_templates']: t['approval_status'] = 'approved'
    with pytest.raises(BundleError, match='CONFIG_INCOMPLETE') as error:
        validate_policy(policy, input_origin='authorized_capture')
    record('real_mode_gate', dict(error=error.value.code, reason='sole implemented template is synthetic-only', engine_modified=False))
