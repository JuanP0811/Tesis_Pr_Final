"""Lossless transport, hostile fragments and real CLI integration on artificial inputs."""
import copy
import json
from pathlib import Path
import subprocess
import sys

import pytest

from rca_b0.errors import BundleError
from rca_b0.final_contracts import encode
from rca_b0.rule_models import digest
from rca_b0.v2.interpretation import correlate_spans, explain_publication
from rca_b0.v2.interpretation_io import enrich_publication
from rca_b0.v2.interpretation_shards import VERSION, logical_digest, publish_fragmented, split_logical_report, verify_fragmented
from rca_b0.v2.interpretation_shards_cli import run_fragmented, transport_read_authorization
from rca_b0.v2.pilot_transport import sha
from test_v2_i5a import historical_shape
from test_v2_interpretation import published, span


@pytest.fixture
def logical(published):
    folder, receipt, auth = published
    views = {}
    for path in folder.glob('*.json'):
        if path.name == 'completion_manifest.json':
            continue
        doc = json.loads(path.read_bytes())
        views[path.stem] = doc if path.stem == 'evidence_package' else doc['frozen_contract_view']
    p = auth['pilot_permit']
    windows = views['run_report_v2']['source_adapter_receipt']['windows']
    s = next(x for x in views['run_report_v2']['source_adapter_receipt']['sources'] if x['source'] == 'traces')
    scope = dict(manifest_sha256=p['manifest_sha256'], source_sha256=p['sources']['traces']['sha256'], source_alias=s['normalized_alias'], windows=windows)
    tick = windows['reference']['start'] * 10**9
    rows = [span(0, '000p', tick=tick, owner='\u00e1lpha')]
    rows += [span(i, '000c' + str(i), '000p', tick=tick+i, owner=None if i == 2 else '\u03b2eta', duration=None if i == 3 else 9) for i in range(1, 7)]
    rows += [span(7, 'orphan', 'absent', tick=tick), span(8, None, tick=None)]
    graph = correlate_spans(rows, scope)
    report = explain_publication(views, publication_sha256=receipt['completion_manifest_sha256'], correlation=graph)
    audit = dict(baseline_completion_sha256=receipt['completion_manifest_sha256'],
        baseline_evidence_package_sha256=sha((folder / 'evidence_package.json').read_bytes()),
        baseline_mirror_sha256=digest(dict(report, correlation=None)), source_read_receipt={'fixture': True},
        fresh_authorization_sha256='c'*64, baseline_method_reexecuted=False, baseline_scoring_unchanged=True,
        controls=dict(os_security_boundary_verified=False), pairing_status='additional_authorized_factual_read',
        timings=dict(read_seconds=0, graph_seconds=0, wall_seconds_precommit=0, cpu_seconds_precommit=0))
    return report, audit, folder, receipt, auth


def read(path):
    return json.loads(path.read_bytes())


def reseal(folder, manifest):
    """Attacker updates per-file/manifest hashes; logical expected checksum stays fixed."""
    for name, record in manifest['files'].items():
        path = folder / name
        record.update(bytes=path.stat().st_size, sha256=sha(path.read_bytes()))
    raw = encode(manifest)
    (folder / 'completion_manifest.json').write_bytes(raw)
    (folder / 'COMPLETED').write_bytes((sha(raw) + '\n').encode())


def make(logical, tmp_path):
    report, audit, *_ = logical
    folder = tmp_path / 'fragmented'
    receipt = publish_fragmented(report, audit, folder, rows_per_shard=2)
    return folder, receipt


def test_streamed_reconstruction_is_exact_frozen_encode_including_unicode_and_nulls(logical):
    report, *_ = logical
    header, links, issues = split_logical_report(report)
    before = copy.deepcopy(report)
    assert logical_digest(header, iter(links), iter(issues)) == dict(bytes=len(encode(report)), sha256=sha(encode(report)))
    assert report == before


def test_every_link_attribute_reference_and_qa_roundtrips_without_truncation(logical, tmp_path):
    report, audit, base, *_ = logical
    original = {p.name: p.read_bytes() for p in base.iterdir()}
    folder, receipt = make(logical, tmp_path)
    checked = verify_fragmented(folder, expected_completion_sha256=receipt['completion_manifest_sha256'], reconstruct=True)
    assert checked['fully_reconstructed'] and checked['report'] == report
    assert checked['link_count'] == len(report['correlation']['links'])
    assert checked['issue_count'] == len(report['correlation']['issues'])
    assert checked['shards'] >= 4
    assert original == {p.name: p.read_bytes() for p in base.iterdir()}
    assert checked['audit']['baseline_evidence_package_sha256'] == audit['baseline_evidence_package_sha256']


@pytest.mark.parametrize('mode', ['bytes', 'missing', 'truncated', 'reordered', 'duplicate'])
def test_fragment_corruption_loss_order_and_duplicates_are_rejected(logical, tmp_path, mode):
    folder, _ = make(logical, tmp_path)
    manifest = read(folder / 'completion_manifest.json')
    entries = manifest['arrays']['links']['shards']
    first = folder / entries[0]['file']
    if mode == 'bytes':
        first.write_bytes(first.read_bytes() + b' ')
    elif mode == 'missing':
        first.unlink()
    elif mode == 'truncated':
        first.write_bytes(first.read_bytes()[:-1])
        reseal(folder, manifest)
    elif mode == 'reordered':
        manifest['arrays']['links']['shards'].reverse()
        reseal(folder, manifest)
    else:
        lines = first.read_bytes().splitlines(keepends=True)
        first.write_bytes(lines[0] + lines[0])
        reseal(folder, manifest)
    with pytest.raises(BundleError):
        verify_fragmented(folder)


def test_rehashed_header_change_still_fails_full_logical_checksum(logical, tmp_path):
    folder, _ = make(logical, tmp_path)
    header = read(folder / 'interpretation_header.json')
    header['report_fields']['limitations'].append('ARTIFICIAL_TAMPERING')
    (folder / 'interpretation_header.json').write_bytes(encode(header))
    reseal(folder, read(folder / 'completion_manifest.json'))
    with pytest.raises(BundleError, match='SHARDS_COMPLETE_LOGICAL_RECONSTRUCTION'):
        verify_fragmented(folder)


def test_rehashed_issue_attribute_change_is_detected_by_complete_reconstruction(logical, tmp_path):
    folder, _ = make(logical, tmp_path)
    manifest = read(folder / 'completion_manifest.json')
    path = folder / manifest['arrays']['issues']['shards'][0]['file']
    rows = [json.loads(line) for line in path.read_bytes().splitlines()]
    rows[0]['event_ref'] = 'artificial-changed-reference'
    path.write_bytes(b''.join(encode(row) for row in rows))
    reseal(folder, manifest)
    with pytest.raises(BundleError, match='SHARDS_COMPLETE_LOGICAL_RECONSTRUCTION'):
        verify_fragmented(folder)


def test_wrong_row_count_is_rejected_even_with_coherent_offsets(logical, tmp_path):
    folder, _ = make(logical, tmp_path)
    manifest = read(folder / 'completion_manifest.json')
    entries = manifest['arrays']['links']['shards']
    entries[0]['count'] -= 1
    for entry in entries[1:]:
        entry['start'] -= 1
    manifest['arrays']['links']['count'] -= 1
    reseal(folder, manifest)
    with pytest.raises(BundleError, match='SHARDS_ROW_COUNT'):
        verify_fragmented(folder)


def test_shards_cannot_enable_semantic_roles_or_add_points(logical, tmp_path):
    report, audit, *_ = logical
    changed = copy.deepcopy(report)
    changed['correlation']['links'][0]['role_status'] = 'SERVER'
    with pytest.raises(BundleError, match='SHARDS_LOGICAL_ROW_SCHEMA'):
        publish_fragmented(changed, audit, tmp_path / 'injected-role')
    assert not (tmp_path / 'injected-role').exists()


def test_unreferenced_files_in_global_manifest_are_rejected(logical, tmp_path):
    folder, _ = make(logical, tmp_path)
    manifest = read(folder / 'completion_manifest.json')
    (folder / 'extra.jsonl').write_bytes(b'{}\n')
    manifest['files']['extra.jsonl'] = dict(bytes=3, sha256=sha(b'{}\n'))
    reseal(folder, manifest)
    with pytest.raises(BundleError, match='SHARDS_FILE_SET'):
        verify_fragmented(folder)


def test_nonnull_correlation_with_no_links_preserves_all_missing_id_issues(logical, tmp_path):
    report, audit, *_ = logical
    changed = copy.deepcopy(report)
    changed['correlation'] = correlate_spans([span(0, None, tick=None)], report['correlation']['scope'])
    out = tmp_path / 'issues-only'
    publish_fragmented(changed, audit, out)
    checked = verify_fragmented(out, reconstruct=True)
    assert checked['report'] == changed and checked['link_count'] == 0 and checked['issue_count'] == 1


def test_unsafe_fragment_paths_fail_before_any_escape_read(logical, tmp_path):
    folder, _ = make(logical, tmp_path)
    manifest = read(folder / 'completion_manifest.json')
    manifest['arrays']['links']['shards'][0]['file'] = '../unapproved.jsonl'
    reseal(folder, manifest)
    with pytest.raises(BundleError, match='SHARDS_SCHEMA'):
        verify_fragmented(folder)


def test_missing_range_and_wrong_record_count_cannot_hide_links(logical, tmp_path):
    folder, _ = make(logical, tmp_path)
    manifest = read(folder / 'completion_manifest.json')
    manifest['arrays']['links']['shards'][1]['start'] += 1
    reseal(folder, manifest)
    with pytest.raises(BundleError, match='SHARDS_SEQUENCE'):
        verify_fragmented(folder)


def test_expected_global_pin_and_completion_marker_are_enforced(logical, tmp_path):
    folder, _ = make(logical, tmp_path)
    with pytest.raises(BundleError, match='SHARDS_COMPLETION_PIN'):
        verify_fragmented(folder, expected_completion_sha256='0'*64)
    (folder / 'COMPLETED').write_bytes(b'0'*64 + b'\n')
    with pytest.raises(BundleError, match='SHARDS_COMPLETION'):
        verify_fragmented(folder)


def test_qa_fields_cannot_be_dropped_from_header(logical, tmp_path):
    folder, _ = make(logical, tmp_path)
    header = read(folder / 'interpretation_header.json')
    del header['correlation_fields']['duplicate_rows']
    (folder / 'interpretation_header.json').write_bytes(encode(header))
    reseal(folder, read(folder / 'completion_manifest.json'))
    with pytest.raises(BundleError, match='SHARDS_LOGICAL_HEADER_SCHEMA'):
        verify_fragmented(folder)


def test_oversize_record_and_total_abort_instead_of_truncating(logical, tmp_path, monkeypatch):
    import rca_b0.v2.interpretation_shards as module
    report, audit, *_ = logical
    with pytest.raises(BundleError, match='SHARDS_RECORD_LIMIT'):
        publish_fragmented(report, audit, tmp_path / 'record-too-large', shard_bytes=5)
    assert not (tmp_path / 'record-too-large').exists()
    monkeypatch.setattr(module, 'MAX_TOTAL', 100)
    with pytest.raises(BundleError, match='SHARDS_TOTAL_LIMIT'):
        publish_fragmented(report, audit, tmp_path / 'total-too-large')
    assert not (tmp_path / 'total-too-large').exists()


def test_create_only_and_protected_root_no_overwrite(logical, tmp_path):
    report, audit, base, *_ = logical
    folder, _ = make(logical, tmp_path)
    pin = (folder / 'completion_manifest.json').read_bytes()
    with pytest.raises(BundleError, match='OUTPUT_ALREADY_EXISTS'):
        publish_fragmented(report, audit, folder)
    assert (folder / 'completion_manifest.json').read_bytes() == pin
    with pytest.raises(BundleError, match='OUTPUT_OVERLAPS_INPUT'):
        publish_fragmented(report, audit, base / 'new-child', protected_roots=[base])


def test_frozen_markdown_preview_preserves_total_without_invented_or_lost_rows(logical, tmp_path):
    report, audit, *_ = logical
    report = copy.deepcopy(report)
    scope = report['correlation']['scope']
    tick = scope['windows']['reference']['start'] * 10**9
    records = [span(0, 'p', tick=tick)] + [span(i, str(i), 'p', tick=tick+i) for i in range(1, 206)]
    report['correlation'] = correlate_spans(records, scope)
    folder = tmp_path / 'large-preview'
    publish_fragmented(report, audit, folder, rows_per_shard=100)
    checked = verify_fragmented(folder, reconstruct=True)
    assert checked['report'] == report and checked['link_count'] == 205
    assert 'limitada a 200' in (folder / 'interpretation.md').read_text(encoding='utf-8')


def test_new_transport_has_same_complete_logical_report_as_accepted_extension(published, tmp_path):
    base, baseline, old_auth = published
    before = {p.name: p.read_bytes() for p in base.iterdir()}
    old = tmp_path / 'accepted-format'
    enrich_publication(base, baseline['completion_manifest_sha256'], old, interpretation_only=True,
        fresh_authorization=old_auth, allow_fresh_read=True, guard=False)
    new = tmp_path / 'new-format'
    result = run_fragmented(base, baseline['completion_manifest_sha256'], new,
        interpretation_only=True, fragmented_publication=True, authorization=old_auth | {'version': VERSION}, fresh_read=True, guard=False)
    reconstructed = verify_fragmented(new, expected_completion_sha256=result['completion_manifest_sha256'], reconstruct=True)['report']
    assert reconstructed == read(old / 'interpretation_report.json')
    assert before == {p.name: p.read_bytes() for p in base.iterdir()}


def test_guarded_new_cli_and_independent_verifier(published, tmp_path):
    base, receipt, auth = published
    permit = tmp_path / 'new-phase.json'
    permit.write_bytes(encode(auth | {'version': VERSION}))
    out = tmp_path / 'guarded-shards'
    p = subprocess.run([sys.executable, '-B', '-m', 'rca_b0.v2.interpretation_shards_cli', 'run',
        '--publication', str(base), '--completion-sha256', receipt['completion_manifest_sha256'], '--output-root', str(out),
        '--interpretation-only', '--fragmented-publication', '--fresh-read-permit', str(permit), '--fresh-correlation-read'],
        capture_output=True, text=True)
    assert p.returncode == 0, p.stderr
    result = json.loads(p.stdout)
    p = subprocess.run([sys.executable, '-B', '-m', 'rca_b0.v2.interpretation_shards_cli', 'verify',
        '--output-root', str(out), '--completion-sha256', result['completion_manifest_sha256']], capture_output=True, text=True)
    assert p.returncode == 0, p.stderr
    assert json.loads(p.stdout)['fully_reconstructed']


def test_no_fresh_mode_does_not_require_original_source(published, tmp_path):
    base, receipt, auth = published
    p = auth['pilot_permit']
    (Path(p['approved_root']) / p['sources']['traces']['file']).unlink()
    out = tmp_path / 'no-fresh'
    result = subprocess.run([sys.executable, '-B', '-m', 'rca_b0.v2.interpretation_shards_cli', 'run',
        '--publication', str(base), '--completion-sha256', receipt['completion_manifest_sha256'], '--output-root', str(out),
        '--interpretation-only', '--fragmented-publication'], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    checked = verify_fragmented(out, reconstruct=True)
    assert checked['report']['correlation'] is None and checked['shards'] == 0


def test_old_authorization_or_missing_new_opt_in_is_rejected(published, tmp_path):
    base, receipt, auth = published
    with pytest.raises(BundleError, match='SHARDS_PHASE_AUTHORIZATION'):
        transport_read_authorization(auth, receipt['completion_manifest_sha256'])
    with pytest.raises(BundleError, match='SHARDS_OPT_IN_REQUIRED'):
        run_fragmented(base, receipt['completion_manifest_sha256'], tmp_path / 'no-opt',
            interpretation_only=True, fragmented_publication=False)


@pytest.mark.parametrize('published', ['tie'], indirect=True)
def test_shards_keep_full_tie_selection_and_original_evidence_package(published, tmp_path):
    base, receipt, auth = published
    ep = (base / 'evidence_package.json').read_bytes()
    out = tmp_path / 'tie'
    run_fragmented(base, receipt['completion_manifest_sha256'], out, interpretation_only=True,
        fragmented_publication=True, authorization=auth | {'version': VERSION}, fresh_read=True, guard=False)
    checked = verify_fragmented(out, reconstruct=True)
    assert checked['report']['selected_service'] is None
    assert checked['report']['abstention_reason'] == 'TOP_PRIORITY_TIE'
    assert checked['audit']['baseline_evidence_package_sha256'] == sha(ep)
    assert (base / 'evidence_package.json').read_bytes() == ep
