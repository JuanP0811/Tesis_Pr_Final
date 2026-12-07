import copy
import json
from pathlib import Path

import pytest

from rca_b0.errors import BundleError
from rca_b0.final_contracts import encode
from rca_b0.launcher import run_pipeline
from rca_b0.publishing import verify_published
from p73_synthetic import EXPORT, fixture, load_output, rewrite_config


@pytest.mark.parametrize('max_evidences', [0, 1])
def test_export_failure_has_no_completed_output(tmp_path, max_evidences):
    policy = copy.deepcopy(EXPORT)
    policy['max_evidences'] = max_evidences
    _, _, source, settings, destination = fixture(tmp_path/'capture', export=policy)
    with pytest.raises(BundleError, match='EXPORT_PREMISES_INCOMPLETE'):
        run_pipeline(source, settings, destination, synthetic_only=True)
    assert not destination.exists() and not list(destination.parent.glob('.p73-*'))


@pytest.mark.parametrize('field', ['max_output_bytes', 'max_artifact_bytes'])
def test_hard_output_limits_are_errors_not_abstentions(tmp_path, field):
    policy = copy.deepcopy(EXPORT)
    policy[field] = 1
    _, _, source, settings, destination = fixture(tmp_path/'capture', export=policy)
    with pytest.raises(BundleError, match='OUTPUT_.*LIMIT'):
        run_pipeline(source, settings, destination, synthetic_only=True)
    assert not destination.exists()


def test_output_collision_and_retry_never_overwrite_completed_run(tmp_path):
    _, _, source, settings, destination = fixture(tmp_path/'capture')
    first = run_pipeline(source, settings, destination, synthetic_only=True)
    before = (destination/'completion_manifest.json').read_bytes()
    with pytest.raises(BundleError, match='OUTPUT_ALREADY_EXISTS'):
        run_pipeline(source, settings, destination, synthetic_only=True)
    assert before == (destination/'completion_manifest.json').read_bytes()
    retry = run_pipeline(source, settings, destination.parent/'retry', synthetic_only=True)
    assert first['analytical_sha256'] == retry['analytical_sha256']


@pytest.mark.parametrize('failure', ['write', 'validation', 'commit', 'marker'])
def test_failures_mid_publication_never_expose_partial_success(tmp_path, monkeypatch, failure):
    import rca_b0.publishing as publishing
    _, _, source, settings, destination = fixture(tmp_path/'capture')
    original_open = Path.open
    def opening(path, *args, **kwargs):
        mode = args[0] if args else kwargs.get('mode', 'r')
        if '.p73-' in str(path) and 'x' in mode and (
            failure == 'write' and path.name == 'evidence_package.json' or failure == 'marker' and path.name == 'COMPLETED'):
            raise OSError('artificial write failure')
        return original_open(path, *args, **kwargs)
    monkeypatch.setattr(Path, 'open', opening)
    if failure == 'commit':
        monkeypatch.setattr(publishing, '_commit', lambda *_: (_ for _ in ()).throw(OSError('artificial commit failure')))
    if failure == 'validation':
        monkeypatch.setattr(publishing, '_verify_set', lambda *_: (_ for _ in ()).throw(BundleError('ARTIFICIAL_VALIDATION_FAILURE')))
    with pytest.raises(BundleError):
        run_pipeline(source, settings, destination, synthetic_only=True)
    assert not destination.exists()
    assert not list(destination.parent.glob('.p73-*'))


def test_no_reader_accepts_even_fully_written_staging_before_commit(tmp_path, monkeypatch):
    import rca_b0.publishing as publishing
    _, _, source, settings, destination = fixture(tmp_path/'capture')
    original = publishing._commit
    checked = []
    def commit(staging, target):
        with pytest.raises(BundleError, match='OUTPUT_STAGING_NOT_PUBLISHED'):
            verify_published(staging)
        checked.append(True)
        return original(staging, target)
    monkeypatch.setattr(publishing, '_commit', commit)
    run_pipeline(source, settings, destination, synthetic_only=True)
    assert checked and verify_published(destination)


def test_commit_collision_race_preserves_competitors_output(tmp_path, monkeypatch):
    import rca_b0.publishing as publishing
    _, _, source, settings, destination = fixture(tmp_path/'capture')
    original = publishing._commit
    def commit(staging, target):
        target.mkdir()
        (target/'sentinel').write_text('competitor', encoding='utf-8')
        return original(staging, target)
    monkeypatch.setattr(publishing, '_commit', commit)
    with pytest.raises(BundleError):
        run_pipeline(source, settings, destination, synthetic_only=True)
    assert (destination/'sentinel').read_text(encoding='utf-8') == 'competitor'
    assert not (destination/'COMPLETED').exists()


@pytest.mark.parametrize('artifact', ['diagnosis.json', 'completion_manifest.json', 'COMPLETED'])
def test_completed_artifact_tamper_is_detected(tmp_path, artifact):
    _, _, source, settings, destination = fixture(tmp_path/'capture')
    run_pipeline(source, settings, destination, synthetic_only=True)
    (destination/artifact).write_bytes(b'{}\n')
    with pytest.raises(BundleError):
        verify_published(destination)


def test_cancel_during_staging_cleans_only_own_staging(tmp_path, monkeypatch):
    import rca_b0.publishing as publishing
    _, _, source, settings, destination = fixture(tmp_path/'capture')
    original = publishing.publish
    def cancel_after_write(*args, **kwargs):
        check = kwargs['checkpoint']
        count = 0
        def checkpoint():
            nonlocal count
            count += 1
            if count == 3: raise BundleError('PIPELINE_CANCELLED')
            check()
        kwargs['checkpoint'] = checkpoint
        return original(*args, **kwargs)
    monkeypatch.setattr('rca_b0.launcher.publish', cancel_after_write)
    with pytest.raises(BundleError, match='PIPELINE_CANCELLED'):
        run_pipeline(source, settings, destination, synthetic_only=True)
    assert not destination.exists() and not list(destination.parent.glob('.p73-*'))


def test_time_budget_and_explicit_cancellation_are_not_diagnoses(tmp_path):
    policy = copy.deepcopy(EXPORT)
    policy['max_wall_seconds'] = 1e-12
    _, cfg, source, settings, destination = fixture(tmp_path/'capture', export=policy)
    with pytest.raises(BundleError, match='PIPELINE_TIME_LIMIT'):
        run_pipeline(source, settings, destination, synthetic_only=True)
    with pytest.raises(BundleError, match='PIPELINE_CANCELLED'):
        run_pipeline(source, settings, destination, synthetic_only=True, cancelled=lambda: True)
    assert not destination.exists()


def test_staging_uuid_collision_does_not_cleanup_someone_elses_directory(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import rca_b0.publishing as publishing
    _, _, source, settings, destination = fixture(tmp_path/'capture')
    stage = destination.parent/('.p73-'+'0'*32)
    stage.mkdir()
    (stage/'sentinel').write_text('preexisting', encoding='utf-8')
    monkeypatch.setattr(publishing.uuid, 'uuid4', lambda: SimpleNamespace(hex='0'*32))
    with pytest.raises(BundleError, match='STAGING_COLLISION'):
        run_pipeline(source, settings, destination, synthetic_only=True)
    assert (stage/'sentinel').read_text(encoding='utf-8') == 'preexisting'
    assert not destination.exists()


def test_unwritable_destination_is_rejected_during_preflight(tmp_path, monkeypatch):
    import rca_b0.publishing as publishing
    _, _, source, settings, destination = fixture(tmp_path/'capture')
    monkeypatch.setattr(publishing.os, 'access', lambda *args: False)
    with pytest.raises(BundleError, match='OUTPUT_NOT_WRITABLE'):
        run_pipeline(source, settings, destination, synthetic_only=True)
    assert not destination.exists()
