"""Independent artificial graphs and publication integration; no historical incident values."""
import copy
import json
from pathlib import Path
import subprocess
import sys

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from rca_b0.errors import BundleError
from rca_b0.rule_models import digest
from rca_b0.v2.interpretation import VERSION, correlate_spans, explain_publication
from rca_b0.v2.interpretation_io import enrich_publication, fresh_read_authorization, validate_document, verify_interpretation
from rca_b0.v2.pilot_cli import run_pilot
from rca_b0.v2.pilot_transport import PilotPermit, sha
from test_v2_i5a import historical_shape, unit_bytes


@pytest.fixture
def scope():
    return dict(manifest_sha256='a' * 64, source_sha256='b' * 64, source_alias='src-bbbbbbbbbbbb',
        windows=dict(reference=dict(start=0, end_exclusive=10), analysis=dict(start=10, end_exclusive=20)))


def span(index, identity, parent=None, *, trace='001', tick=10**9, owner='alpha', operation='Call', duration=9):
    return dict(row_index=index, trace_id=trace, span_id=identity, parent_span_id=parent,
        owner=owner, operation=operation, timestamp_ns=tick, duration=duration)


def test_literal_id_parentage_does_not_infer_rpc_or_network_time(scope):
    records = [span(0, '0001'), span(1, '0002', '0001', owner='beta', tick=2 * 10**9)]
    before = copy.deepcopy(records)
    result = correlate_spans(records, scope)
    link = result['links'][0]
    assert records == before and link['parent_span_id'] == '0001'
    assert link['status'] == 'consistent_id_link' and link['unique_child_for_parent']
    assert link['role_status'] == 'unknown' and link['rpc_direction_status'] == 'not_established'
    assert link['duration_difference'] is None and link['duration_difference_status'] == 'not_assessable'
    assert link['score_contribution'] == 0 and link['independence_status'] == 'not_established'


def test_duplicate_transport_does_not_add_links_or_support(scope):
    p, c = span(0, 'p'), span(1, 'c', 'p')
    base = correlate_spans([p, c], scope)
    duplicated = correlate_spans([c, dict(p, row_index=7), p], scope)
    assert duplicated == correlate_spans([p, c, dict(p, row_index=7)], scope)
    assert duplicated['duplicate_rows'] == 1 and len(duplicated['links']) == 1
    assert duplicated['links'][0]['support_atoms'] == base['links'][0]['support_atoms']
    assert duplicated['links'][0]['parent_rows'] == [0, 7]


def test_conflicting_event_ids_are_technical_not_abstention(scope):
    with pytest.raises(BundleError, match='INTERPRETATION_EVENT_ID_CONFLICT'):
        correlate_spans([span(0, 'p'), span(1, 'p', duration=20)], scope)


def test_missing_ids_and_cross_trace_parent_never_join(scope):
    r = correlate_spans([span(0, None), span(1, 'p', trace='A'), span(2, 'c', 'p', trace='B')], scope)
    assert not r['links']
    assert {i['reason'] for i in r['issues']} == {'MISSING_EVENT_ID', 'PARENT_NOT_CAPTURED_IN_SAME_TRACE'}


def test_shared_parent_is_ambiguous_for_one_to_one_and_reuses_atom(scope):
    r = correlate_spans([span(0, 'p'), span(1, 'c', 'p'), span(2, 'd', 'p')], scope)
    assert len(r['links']) == 2 and r['coverage']['parents_with_multiple_children'] == 1
    assert all(not l['unique_child_for_parent'] for l in r['links'])
    assert len(set(r['links'][0]['support_atoms']) & set(r['links'][1]['support_atoms'])) == 1
    assert r['coverage']['linked_unique_atoms'] == 3


@pytest.mark.parametrize('records', [
    [span(0, 'a', 'a')],
    [span(0, 'a', 'b'), span(1, 'b', 'a')],
])
def test_cycles_are_reported_not_admitted_as_consistent_links(scope, records):
    r = correlate_spans(records, scope)
    assert r['coverage']['cyclic_events'] == len(records)
    assert all('CYCLIC_PARENTAGE' in l['reason_codes'] and l['status'] == 'not_assessable' for l in r['links'])


@pytest.mark.parametrize('tick,reason', [(11 * 10**9, 'CROSS_PHASE_LINK'), (None, 'MISSING_OR_OUTSIDE_WINDOW_TIMESTAMP'),
                                       (20 * 10**9, 'MISSING_OR_OUTSIDE_WINDOW_TIMESTAMP'), (0, 'CHILD_STARTS_BEFORE_PARENT')])
def test_temporal_scope_failures_do_not_become_valid_pairs(scope, tick, reason):
    r = correlate_spans([span(0, 'p'), span(1, 'c', 'p', tick=tick)], scope)
    assert reason in r['links'][0]['reason_codes'] and r['links'][0]['status'] == 'not_assessable'


def test_operation_homonyms_and_prefixes_never_assign_roles(scope):
    r = correlate_spans([span(0, 'p', operation='Call'), span(1, 'c', 'p', operation='grpc.Call', owner='alpha')], scope)
    assert not r['links'][0]['same_literal_operation']
    assert r['links'][0]['role_status'] == 'unknown'
    with pytest.raises(BundleError, match='INTERPRETATION_ROW'):
        correlate_spans([dict(span(0, 'p'), role='SERVER')], scope)


@pytest.mark.parametrize('value,status', [(None, 'missing'), (-1, 'invalid'), (float('nan'), 'invalid'), (float('inf'), 'invalid')])
def test_null_invalid_duration_preserved_as_qa_not_numeric_gap(scope, value, status):
    r = correlate_spans([span(0, 'p'), span(1, 'c', 'p', duration=value)], scope)
    assert r['links'][0]['child_duration_status'] == status
    assert r['links'][0]['child_duration_native'] is None
    json.dumps(r, allow_nan=False)


def test_record_limit_and_invalid_locator_fail_closed(scope, monkeypatch):
    import rca_b0.v2.interpretation as module
    monkeypatch.setattr(module, 'MAX_RECORDS', 1)
    with pytest.raises(BundleError, match='INTERPRETATION_RECORD_LIMIT'):
        correlate_spans([span(0, 'a'), span(1, 'b')], scope)
    with pytest.raises(BundleError, match='INTERPRETATION_CLOCK_TYPE'):
        correlate_spans([span(0, 'a', tick=True)], scope)


@pytest.fixture
def published(historical_shape, tmp_path, request):
    root, original, tables = historical_shape()
    # Artificial ID linkage only; no historical pair or value is copied.
    traces = tables['traces'].set_column(tables['traces'].schema.get_field_index('parentSpanID'), 'parentSpanID',
        pa.array([None, 'span-0'] + [None] * 16, type=pa.large_string()))
    traces = traces.set_column(traces.schema.get_field_index('traceID'), 'traceID',
        pa.array(['trace-0', 'trace-0'] + ['trace-' + str(i) for i in range(2, 18)], type=pa.large_string()))
    path = root / original.document['sources']['traces']['file']
    pq.write_table(traces.replace_schema_metadata({b'pandas': b'{"fixture":"structure"}'}), path)
    p = original.document
    p['sources']['traces']['sha256'] = sha(path.read_bytes())
    if getattr(request, 'param', None) == 'tie':
        metrics = tables['metrics'].append_column('b_cpu', tables['metrics']['a_cpu'])
        metric_path = root / p['sources']['metrics']['file']
        pq.write_table(metrics, metric_path)
        p['sources']['metrics']['sha256'] = sha(metric_path.read_bytes())
    permit = PilotPermit.from_document(p)
    out = tmp_path / 'baseline'
    result = run_pilot(permit, tmp_path / 'job', out, *unit_bytes(), integration_pilot=True, guard=False)
    auth = dict(version=VERSION, purpose='additional_factual_trace_read', confirmed_for_this_phase=True,
        authorization_basis='Independent artificial test, not a historical authorization',
        publication_completion_sha256=result['completion_manifest_sha256'], pilot_permit=permit.document)
    return out, result, auth


def test_enrichment_replays_preserves_baseline_and_explains_all_candidates(published, tmp_path):
    base, receipt, auth = published
    before = {p.name: p.read_bytes() for p in base.iterdir()}
    out = tmp_path / 'interpretation'
    r = enrich_publication(base, receipt['completion_manifest_sha256'], out, interpretation_only=True,
        fresh_authorization=auth, allow_fresh_read=True, guard=False)
    assert r['status'] == 'INTERPRETATION_COMPLETED' and r['linked_spans'] == 1 and not r['scoring_changed']
    verify_interpretation(out)
    assert before == {p.name: p.read_bytes() for p in base.iterdir()}
    report = json.loads((out / 'interpretation_report.json').read_bytes())
    narrative = (out / 'interpretation.md').read_text(encoding='utf-8')
    assert 'Explicación de todos los candidatos' in narrative and 'roles CLIENT/SERVER' in narrative
    baseline = json.loads((base / 'ranking_decision_v2.json').read_bytes())['frozen_contract_view']['analytical']
    assert len(report['candidate_explanations']) == len(baseline['ranked_candidates'])
    assert report['selected_service'] == baseline['selected_service']
    assert report['candidate_explanations'][0]['observations']
    assert all(c['physical_fault_family'] == 'unknown' for c in report['candidate_explanations'])
    with pytest.raises(BundleError, match='OUTPUT_ALREADY_EXISTS'):
        enrich_publication(base, receipt['completion_manifest_sha256'], out, interpretation_only=True,
            fresh_authorization=auth, allow_fresh_read=True, guard=False)


@pytest.mark.parametrize('change', [{'confirmed_for_this_phase': False}, {'purpose': 'integration_pilot'},
    {'publication_completion_sha256': '0' * 64}])
def test_old_or_wrong_phase_permits_do_not_authorize_reopening(published, change):
    _, receipt, auth = published
    with pytest.raises(BundleError, match='INTERPRETATION_FRESH_AUTHORIZATION'):
        fresh_read_authorization(auth | change, receipt['completion_manifest_sha256'])
    with pytest.raises(BundleError, match='INTERPRETATION_FRESH_AUTHORIZATION'):
        fresh_read_authorization(auth['pilot_permit'], receipt['completion_manifest_sha256'])


def test_guarded_cli_explanation_never_opens_raw_sources(published, tmp_path):
    base, receipt, auth = published
    # Remove permitted raw input after publication: explanation mode must not need it.
    trace = Path(auth['pilot_permit']['approved_root']) / auth['pilot_permit']['sources']['traces']['file']
    trace.unlink()
    out = tmp_path / 'guarded-explanation'
    result = subprocess.run([sys.executable, '-B', '-m', 'rca_b0.v2.interpretation_cli',
        '--publication', str(base), '--completion-sha256', receipt['completion_manifest_sha256'],
        '--output-root', str(out), '--interpretation-only'], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    verify_interpretation(out)
    report = json.loads((out / 'interpretation_report.json').read_bytes())
    assert report['correlation'] is None
    assert json.loads(result.stdout)['pairing_status'] == 'NOT_RUN_NO_NEW_AUTHORIZATION'


def test_guarded_cli_fresh_artificial_trace_read(published, tmp_path):
    base, receipt, auth = published
    permit = tmp_path / 'phase-permit.json'
    permit.write_text(json.dumps(auth), encoding='utf-8')
    out = tmp_path / 'guarded-pairs'
    result = subprocess.run([sys.executable, '-B', '-m', 'rca_b0.v2.interpretation_cli',
        '--publication', str(base), '--completion-sha256', receipt['completion_manifest_sha256'],
        '--output-root', str(out), '--interpretation-only', '--fresh-read-permit', str(permit),
        '--fresh-correlation-read'], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)['linked_spans'] == 1
    verify_interpretation(out)


def test_rehashed_mirror_tampering_and_injected_semantics_are_rejected(published, tmp_path):
    base, receipt, auth = published
    views = {}
    for p in base.glob('*.json'):
        if p.name == 'completion_manifest.json':
            continue
        d = json.loads(p.read_bytes())
        views[p.stem] = d if p.stem == 'evidence_package' else d['frozen_contract_view']
    before = digest(views)
    report = explain_publication(views, publication_sha256=receipt['completion_manifest_sha256'])
    assert digest(views) == before
    validate_document('report', report)
    with pytest.raises(BundleError, match='INTERPRETATION_SCHEMA'):
        validate_document('report', report | {'scoring_changed': True})
    changed = copy.deepcopy(views)
    changed['ranking_decision_v2']['analytical']['ranked_candidates'][0]['heuristic_score'] += 1
    with pytest.raises(BundleError, match='INTERPRETATION_SCORE_MIRROR'):
        explain_publication(changed, publication_sha256=receipt['completion_manifest_sha256'])
    changed = copy.deepcopy(views)
    changed['evidence_audit_v2']['bindings'][0]['evidence_sha256'] = '0' * 64
    with pytest.raises(BundleError, match='INTERPRETATION_EVIDENCE_HASH'):
        explain_publication(changed, publication_sha256=receipt['completion_manifest_sha256'])


@pytest.mark.parametrize('published', ['tie'], indirect=True)
def test_tie_and_all_candidates_are_preserved_by_optional_enrichment(published, tmp_path):
    base, receipt, auth = published
    assert receipt['selected_service'] is None and receipt['abstention_reason'] == 'TOP_PRIORITY_TIE'
    result = enrich_publication(base, receipt['completion_manifest_sha256'], tmp_path / 'tie-explained',
        interpretation_only=True, fresh_authorization=auth, allow_fresh_read=True, guard=False)
    report = json.loads((Path(result['output_root']) / 'interpretation_report.json').read_bytes())
    assert report['selected_service'] is None and report['abstention_reason'] == 'TOP_PRIORITY_TIE'
    assert len(report['candidate_explanations']) >= 2
    assert len(report['presentation']['candidate_refs']) >= 2
    assert all(c['required_reference_ids'] and c['evidence_ids'] for c in report['candidate_explanations'])


def test_fresh_read_checks_original_hash_and_never_publishes_on_failure(published, tmp_path):
    base, receipt, auth = published
    p = auth['pilot_permit']
    (Path(p['approved_root']) / p['sources']['traces']['file']).write_bytes(b'changed artificial source')
    out = tmp_path / 'must-not-publish'
    with pytest.raises(BundleError, match='ARTIFACT_HASH_MISMATCH'):
        enrich_publication(base, receipt['completion_manifest_sha256'], out, interpretation_only=True,
            fresh_authorization=auth, allow_fresh_read=True, guard=False)
    assert not out.exists()


def test_completion_pin_is_checked_before_extra_source_read(published, tmp_path):
    base, _, auth = published
    p = auth['pilot_permit']
    (Path(p['approved_root']) / p['sources']['traces']['file']).unlink()
    auth = auth | {'publication_completion_sha256': '0' * 64}
    with pytest.raises(BundleError, match='INTERPRETATION_PUBLICATION_PIN'):
        enrich_publication(base, '0' * 64, tmp_path / 'bad-pin', interpretation_only=True,
            fresh_authorization=auth, allow_fresh_read=True, guard=False)


def test_historical_read_cannot_disable_guard(published, tmp_path):
    base, receipt, auth = published
    auth = auth | {'pilot_permit': auth['pilot_permit'] | {'data_kind': 'historical'}}
    with pytest.raises(BundleError, match='INTERPRETATION_GUARD_REQUIRED'):
        enrich_publication(base, receipt['completion_manifest_sha256'], tmp_path / 'unguarded-historical',
            interpretation_only=True, fresh_authorization=auth, allow_fresh_read=True, guard=False)


def test_opt_in_and_separate_read_flag_are_required_before_io(published, tmp_path):
    base, receipt, auth = published
    with pytest.raises(BundleError, match='INTERPRETATION_OPT_IN_REQUIRED'):
        enrich_publication(base, receipt['completion_manifest_sha256'], tmp_path / 'no-opt-in', interpretation_only=False)
    with pytest.raises(BundleError, match='INTERPRETATION_FRESH_AUTHORIZATION'):
        enrich_publication(base, receipt['completion_manifest_sha256'], tmp_path / 'no-read-flag', interpretation_only=True,
            fresh_authorization=auth, allow_fresh_read=False)
