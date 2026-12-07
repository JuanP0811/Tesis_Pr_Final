import copy
import hashlib
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pyarrow.parquet as pq
import pytest

from rca_b0.cli import main
from rca_b0.errors import BundleError
from rca_b0.final_contracts import encode
from rca_b0.launcher import run_pipeline
from p73_synthetic import fixture, pin_manifest, rewrite_config


@pytest.mark.parametrize('name', ['extraction_config', 'rule_configuration', 'ranking_policy', 'semantic_registry', 'technical_contracts', 'export_policy'])
def test_pinned_configuration_bytes_are_required(tmp_path, name):
    _, _, source, settings, destination = fixture(tmp_path/'capture')
    path = settings/(name+'.json')
    path.write_bytes(path.read_bytes()+b' ')
    with pytest.raises(BundleError, match='ARTIFACT_HASH_MISMATCH'):
        run_pipeline(source, settings, destination, synthetic_only=True)
    assert not destination.exists()


@pytest.mark.parametrize('name', ['extraction_config', 'rule_configuration', 'ranking_policy', 'semantic_registry', 'technical_contracts', 'export_policy'])
def test_private_artificial_metadata_rejected_even_when_transport_is_rehashed(tmp_path, name):
    _, cfg, source, settings, destination = fixture(tmp_path/'capture')
    value = copy.deepcopy(cfg[name])
    value['ground_truth'] = 'artificial-sentinel'
    rewrite_config(settings, name, value)
    with pytest.raises(BundleError, match='PRIVATE_METADATA'):
        run_pipeline(source, settings, destination, synthetic_only=True)
    assert not destination.exists()


@pytest.mark.parametrize('marker', ['root_cause_service', 'injection_time', 'target_service'])
def test_private_manifest_labels_never_become_provenance(tmp_path, marker):
    _, _, source, settings, destination = fixture(tmp_path/'capture')
    manifest = json.loads((source/'run_manifest.json').read_text(encoding='utf-8'))
    manifest[marker] = 'artificial-only'
    pin_manifest(source, settings, manifest)
    with pytest.raises(BundleError, match='PRIVATE_METADATA'):
        run_pipeline(source, settings, destination, synthetic_only=True)


@pytest.mark.parametrize('attack', ['config_traversal', 'source_traversal', 'manifest_name', 'root_traversal', 'private_root', 'overlap', 'missing_parent'])
def test_paths_cannot_extend_the_declared_roots(tmp_path, attack):
    _, _, source, settings, destination = fixture(tmp_path/'capture')
    kwargs = {}
    if attack == 'config_traversal':
        path = settings/'configuration_manifest.json'
        index = json.loads(path.read_text(encoding='utf-8'))
        index['files']['../artificial-private.json'] = '0'*64
        path.write_bytes(encode(index))
    elif attack == 'source_traversal':
        doc = json.loads((source/'run_manifest.json').read_text(encoding='utf-8'))
        next(s for s in doc['sources'] if s['source'] == 'metrics')['relative_path'] = '../artificial.parquet'
        pin_manifest(source, settings, doc)
    elif attack == 'manifest_name': kwargs['manifest_name'] = '../run_manifest.json'
    elif attack == 'root_traversal': source = source/'..'/'input'
    elif attack == 'private_root': source = tmp_path/'evaluator_private'
    elif attack == 'overlap': destination = source/'result'
    else: destination = tmp_path/'missing'/'result'
    with pytest.raises(BundleError):
        run_pipeline(source, settings, destination, synthetic_only=True, **kwargs)


@pytest.mark.parametrize('target', ['source', 'configuration'])
def test_actual_hardlinks_are_rejected_before_use(tmp_path, target):
    _, _, source, settings, destination = fixture(tmp_path/'capture')
    path = next((source/'data').iterdir()) if target == 'source' else settings/'ranking_policy.json'
    os.link(path, tmp_path/'artificial-hardlink')
    with pytest.raises(BundleError, match='UNEXPECTED_HARDLINK_OR_FILE'):
        run_pipeline(source, settings, destination, synthetic_only=True)


def test_windows_reparse_attribute_is_rejected_with_artificial_stat(tmp_path, monkeypatch):
    _, _, source, settings, destination = fixture(tmp_path/'capture')
    original = Path.lstat
    def lstat(path, *args, **kwargs):
        info = original(path, *args, **kwargs)
        if path == source:
            return SimpleNamespace(st_mode=info.st_mode, st_file_attributes=0x400)
        return info
    monkeypatch.setattr(Path, 'lstat', lstat)
    with pytest.raises(BundleError, match='REPARSE_POINT'):
        run_pipeline(source, settings, destination, synthetic_only=True)


def test_permission_denied_is_sanitized_without_success(tmp_path, monkeypatch):
    import rca_b0.publishing as publishing
    _, _, source, settings, destination = fixture(tmp_path/'capture')
    original = publishing._open_file
    def denied(path):
        if path.name == 'ranking_policy.json': raise PermissionError('artificial secret path')
        return original(path)
    monkeypatch.setattr(publishing, '_open_file', denied)
    with pytest.raises(BundleError, match='FILE_OPEN_DENIED'):
        run_pipeline(source, settings, destination, synthetic_only=True)
    assert not destination.exists()


def test_source_tamper_is_not_missing_observability(tmp_path):
    _, _, source, settings, destination = fixture(tmp_path/'capture')
    next((source/'data').iterdir()).write_bytes(b'changed')
    with pytest.raises(BundleError, match='HASH_MISMATCH'):
        run_pipeline(source, settings, destination, synthetic_only=True)


def test_source_footer_private_annotation_is_rejected(tmp_path):
    _, _, source, settings, destination = fixture(tmp_path/'capture')
    doc = json.loads((source/'run_manifest.json').read_text(encoding='utf-8'))
    descriptor = next(s for s in doc['sources'] if s['source'] == 'metrics')
    path = source/descriptor['relative_path']
    table = pq.read_table(path).replace_schema_metadata({b'ground_truth': b'artificial-only'})
    pq.write_table(table, path)
    descriptor['sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()
    pin_manifest(source, settings, doc)
    with pytest.raises(BundleError, match='UNEXPECTED_FOOTER'):
        run_pipeline(source, settings, destination, synthetic_only=True)


@pytest.mark.parametrize('kind', ['missing_parameter', 'pending_approval', 'approved_analysis', 'invalid_ast', 'bad_config_type', 'bad_receipt'])
def test_configuration_and_receipts_fail_technically(tmp_path, kind):
    _, cfg, source, settings, destination = fixture(tmp_path/'capture')
    name = 'ranking_policy'
    value = copy.deepcopy(cfg[name])
    if kind == 'missing_parameter': del value['minimum_independent_support']
    elif kind == 'pending_approval': value['approval_status'] = 'pending_approval'
    elif kind == 'approved_analysis': value.update(purpose='approved_analysis', approval_status='approved')
    elif kind == 'invalid_ast': value['witness_templates'][0]['predicate'] = dict(op='eval', expression='True')
    elif kind == 'bad_config_type':
        name = 'rule_configuration'
        value = copy.deepcopy(cfg[name]); value['profiles'][0]['variant'] = []
    else:
        name = 'semantic_registry'
        value = copy.deepcopy(cfg[name]); value['proofs'][0]['proof_id'] = 'proof-'+'0'*64
    rewrite_config(settings, name, value)
    with pytest.raises(BundleError):
        run_pipeline(source, settings, destination, synthetic_only=True)
    assert not destination.exists()


@pytest.mark.parametrize('error,code', [(BundleError('HASH_MISMATCH'), 2), (BundleError('PIPELINE_TIME_LIMIT'), 3),
    (MemoryError('artificial private'), 3), (RuntimeError('artificial private'), 3), (KeyboardInterrupt(), 3)])
def test_cli_errors_are_typed_and_redacted(monkeypatch, capsys, error, code):
    import rca_b0.launcher as launcher
    def fail(*args, **kwargs): raise error
    monkeypatch.setattr(launcher, 'run_pipeline', fail)
    result = main(['run', '--input-root', 'artificial-input', '--configuration-root', 'artificial-settings',
                   '--output-root', 'artificial-output', '--synthetic-only'])
    captured = capsys.readouterr()
    assert result == code and captured.out == ''
    assert json.loads(captured.err)['status'] == 'FAILED'
    assert 'artificial private' not in captured.err and 'Traceback' not in captured.err


def test_cooperative_decode_limit_is_not_a_diagnosis(tmp_path):
    _, cfg, source, settings, destination = fixture(tmp_path/'capture')
    value = copy.deepcopy(cfg['extraction_config']); value['max_decoded_bytes'] = 1
    rewrite_config(settings, 'extraction_config', value)
    with pytest.raises(BundleError, match='DECODED_TABLE_LIMIT'):
        run_pipeline(source, settings, destination, synthetic_only=True)
    assert not destination.exists()


def test_no_network_or_llm_path_during_actual_launcher(tmp_path, monkeypatch):
    import socket
    _, _, source, settings, destination = fixture(tmp_path/'capture')
    def denied(*args, **kwargs): raise AssertionError('Network/LLM forbidden')
    monkeypatch.setattr(socket, 'socket', denied)
    monkeypatch.setattr(socket, 'create_connection', denied)
    result = run_pipeline(source, settings, destination, synthetic_only=True)
    assert result['llm_calls'] == result['llm_tokens'] == 0


def test_duplicate_json_config_keys_are_not_silently_overwritten(tmp_path):
    _, _, source, settings, destination = fixture(tmp_path/'capture')
    (settings/'configuration_manifest.json').write_bytes(b'{"purpose":"synthetic_only","purpose":"synthetic_only"}')
    with pytest.raises(BundleError, match='DUPLICATE_JSON_KEY'):
        run_pipeline(source, settings, destination, synthetic_only=True)


def test_config_path_swap_before_handle_read_detects_changed_bytes(tmp_path, monkeypatch):
    import rca_b0.publishing as publishing
    _, _, source, settings, destination = fixture(tmp_path/'capture')
    original = publishing._open_file
    def change_then_open(path):
        if path.name == 'ranking_policy.json': path.write_bytes(path.read_bytes()+b' ')
        return original(path)
    monkeypatch.setattr(publishing, '_open_file', change_then_open)
    with pytest.raises(BundleError, match='ARTIFACT_HASH_MISMATCH'):
        run_pipeline(source, settings, destination, synthetic_only=True)
    assert not destination.exists()
