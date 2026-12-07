import hashlib
import json
import os
from pathlib import Path
import subprocess

import pytest
from rca_b0.access import BundleAccess
from rca_b0.contracts import validate_manifest
from rca_b0.errors import BundleError
from rca_b0.ingestion import inspect_bundle


def test_authorized_hash_snapshot(bundle):
    root,doc=bundle; access=BundleAccess(root);access.authorize(validate_manifest(doc))
    payload=access.source_bytes(doc['sources'][0],134217728)
    assert hashlib.sha256(payload).hexdigest()==doc['sources'][0]['sha256']
    assert access.audit==[doc['sources'][0]['relative_path']]


def test_hash_changed_fails(bundle):
    root,doc=bundle
    with (root/doc['sources'][0]['relative_path']).open('ab') as f:f.write(b'changed')
    with pytest.raises(BundleError,match='HASH_MISMATCH'):inspect_bundle(root)


def test_unlisted_file_not_read(bundle):
    root,doc=bundle; forbidden=root/'data/src-111111111111.parquet'
    forbidden.write_bytes(b'artificial secret')
    access=BundleAccess(root);access.authorize(validate_manifest(doc))
    changed=dict(doc['sources'][0],alias='src-111111111111',relative_path='data/'+forbidden.name)
    with pytest.raises(BundleError,match='UNLISTED_FILE'):access.source_bytes(changed,100)
    assert access.audit==[]


@pytest.mark.parametrize('path',['../secret.json','/secret','C:\\secret','\\\\host\\share','run_manifest.json/../secret','%2e%2e/secret','data/x:stream'])
def test_untrusted_manifest_name(bundle,path):
    root,_=bundle
    with pytest.raises(BundleError,match='MANIFEST_NAME'):BundleAccess(root).manifest_bytes(path)


def test_private_root_rejected_without_open(tmp_path):
    root=tmp_path/'evaluator_private';root.mkdir()
    with pytest.raises(BundleError,match='PRIVATE_ROOT'):BundleAccess(root)


def test_byte_limit(bundle):
    root,doc=bundle;access=BundleAccess(root);access.authorize(validate_manifest(doc))
    with pytest.raises(BundleError,match='INPUT_LIMIT'):access.source_bytes(doc['sources'][0],2)


def test_missing_available_file_fails(bundle):
    root,doc=bundle;(root/doc['sources'][0]['relative_path']).unlink()
    with pytest.raises(BundleError):inspect_bundle(root)


def test_symlink_rejected(tmp_path):
    original=tmp_path/'original';original.mkdir()
    link=tmp_path/'linked'
    try: link.symlink_to(original,target_is_directory=True)
    except OSError as exc:pytest.skip('Windows symlink privilege unavailable: '+str(exc.winerror))
    try:
        with pytest.raises(BundleError,match='REPARSE_POINT'):BundleAccess(link)
    finally:link.unlink()


@pytest.mark.skipif(os.name!='nt',reason='Windows junction test')
def test_windows_junction_rejected(tmp_path):
    original=tmp_path/'original';original.mkdir()
    link=tmp_path/'junction'
    result=subprocess.run(['cmd','/c','mklink','/J',str(link),str(original)],capture_output=True,text=True)
    if result.returncode:pytest.skip('Junction creation unavailable in this account')
    try:
        with pytest.raises(BundleError,match='REPARSE_POINT'):BundleAccess(link)
    finally:os.rmdir(link)


def test_snapshot_still_verified_if_disk_changes_after_read(bundle):
    root,doc=bundle;access=BundleAccess(root);access.authorize(validate_manifest(doc))
    d=doc['sources'][0];payload=access.source_bytes(d,134217728)
    (root/d['relative_path']).write_bytes(b'replaced after snapshot')
    assert hashlib.sha256(payload).hexdigest()==d['sha256']
    with pytest.raises(BundleError):access.source_bytes(d,134217728)


@pytest.mark.skipif(os.name!='nt',reason='Windows share locking test')
def test_windows_handle_denies_write(bundle):
    from rca_b0.access import _open_file
    root,doc=bundle;path=root/doc['sources'][0]['relative_path']
    with _open_file(path):
        with pytest.raises(OSError):
            with path.open('wb') as f:f.write(b'not allowed while read handle held')


@pytest.mark.skipif(os.name!='nt',reason='Windows ancestor junction race')
def test_ancestor_swap_between_path_check_and_open(bundle,tmp_path,monkeypatch):
    import rca_b0.access as module
    root,doc=bundle
    external=tmp_path/'external';external.mkdir()
    source=doc['sources'][0]
    (external/Path(source['relative_path']).name).write_bytes(b'artificial outside content')
    original_open=module._open_file
    saved=root/'saved_data'
    def swapped(path):
        (root/'data').rename(saved)
        result=subprocess.run(['cmd','/c','mklink','/J',str(root/'data'),str(external)],capture_output=True,text=True)
        if result.returncode:
            saved.rename(root/'data')
            pytest.skip('Junction race fixture unavailable')
        return original_open(path)
    access=BundleAccess(root);access.authorize(validate_manifest(doc))
    monkeypatch.setattr(module,'_open_file',swapped)
    try:
        with pytest.raises(BundleError,match='HANDLE_PATH_MISMATCH|REPARSE_POINT'):
            access.source_bytes(source,134217728)
        assert access.audit==[]
    finally:
        if saved.exists():
            os.rmdir(root/'data')
            saved.rename(root/'data')
