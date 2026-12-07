"""Exclusive staging and no-replace directory commit; completion hashes are acyclic."""
import ctypes
import errno
import hashlib
import os
from pathlib import Path
import re
import shutil
import stat
import uuid

from .access import BundleAccess, check_chain, _open_file, DENIED_ROOT_PARTS
from .contracts import strict_json
from .errors import BundleError
from .final_contracts import encode
from .rule_models import integer, require

ARTIFACTS = {'facts.json', 'extraction_audit.json', 'rule_run.json', 'ranking_decision.json',
             'evidence_package.json', 'evidence_audit.json', 'diagnosis.json', 'run_report.json', 'cross_reference_audit.json'}


def root_path(root):
    raw = Path(root)
    require('..' not in raw.parts, 'UNSAFE_ROOT')
    result = Path(os.path.abspath(raw))
    require(not result.anchor.startswith('\\\\') and not any(p.casefold() in DENIED_ROOT_PARTS or 're2ob_' in p.casefold() for p in result.parts), 'PRIVATE_ROOT')
    return result


def safe_read(path, maximum, expected=None):
    """Same verified handle backend as P7.1; fixed caller-authorized file name only."""
    check_chain(path)
    try:
        with _open_file(path) as stream:
            before = os.fstat(stream.fileno())
            require(stat.S_ISREG(before.st_mode) and before.st_nlink == 1, 'UNEXPECTED_HARDLINK_OR_FILE')
            require(before.st_size <= maximum, 'ARTIFACT_INPUT_LIMIT')
            check_chain(path)
            raw = stream.read(maximum+1)
            after = os.fstat(stream.fileno())
            require((before.st_ino, before.st_size, before.st_mtime_ns, before.st_nlink) ==
                    (after.st_ino, after.st_size, after.st_mtime_ns, after.st_nlink), 'INPUT_CHANGED')
    except OSError as exc:
        raise BundleError('FILE_OPEN_DENIED') from exc
    require(len(raw) <= maximum, 'ARTIFACT_INPUT_LIMIT')
    require(expected is None or hashlib.sha256(raw).hexdigest() == expected, 'ARTIFACT_HASH_MISMATCH')
    return raw


def prepare_destination(output_root, protected_roots):
    out = root_path(output_root)
    require(re.fullmatch(r'[A-Za-z0-9_-]{1,80}', out.name), 'OUTPUT_NAME')
    for root in protected_roots:
        source = root_path(root)
        require(not(out == source or out.is_relative_to(source) or source.is_relative_to(out)), 'OUTPUT_OVERLAPS_INPUT')
    require(not out.exists(), 'OUTPUT_ALREADY_EXISTS')
    require(out.parent.is_dir(), 'OUTPUT_PARENT_MISSING')
    check_chain(out.parent)
    require(os.access(out.parent, os.W_OK), 'OUTPUT_NOT_WRITABLE')
    return out


def _commit(staging, destination):
    if os.name == 'nt':
        os.rename(staging, destination)  # Windows MoveFile semantics: never replace an existing directory.
        return
    libc = ctypes.CDLL(None, use_errno=True)
    rename = getattr(libc, 'renameat2', None)
    require(rename is not None, 'ATOMIC_NOREPLACE_UNAVAILABLE')
    rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    rename.restype = ctypes.c_int
    if rename(-100, os.fsencode(staging), -100, os.fsencode(destination), 1) != 0:
        code = ctypes.get_errno()
        if code == errno.EEXIST:
            raise BundleError('OUTPUT_ALREADY_EXISTS')
        raise BundleError('DIRECTORY_COMMIT_FAILED')


def _verify_set(folder, manifest):
    require(isinstance(manifest, dict) and set(manifest) == {'completion_version', 'status', 'files'} and manifest['completion_version'] == '1.0.0' and
            manifest['status'] == 'completed' and isinstance(manifest['files'], dict) and set(manifest['files']) == ARTIFACTS, 'COMPLETION_MANIFEST_INVALID')
    for name, record in manifest['files'].items():
        require(isinstance(record, dict) and set(record) == {'bytes', 'sha256'}, 'COMPLETION_MANIFEST_INVALID')
        require(integer(record['bytes']) and record['bytes'] <= 1_048_576 and isinstance(record['sha256'], str) and
                re.fullmatch(r'[a-f0-9]{64}', record['sha256']), 'COMPLETION_MANIFEST_INVALID')
        raw = safe_read(folder/name, record['bytes'], record['sha256'])
        require(len(raw) == record['bytes'], 'COMPLETION_SIZE_MISMATCH')
        strict_json(raw)


def verify_published(output_root):
    folder = root_path(output_root)
    require(re.fullmatch(r'[A-Za-z0-9_-]{1,80}', folder.name), 'OUTPUT_STAGING_NOT_PUBLISHED')
    check_chain(folder)
    marker = safe_read(folder/'COMPLETED', 65)
    manifest_bytes = safe_read(folder/'completion_manifest.json', 1_048_576)
    require(marker == (hashlib.sha256(manifest_bytes).hexdigest()+'\n').encode('ascii'), 'COMPLETION_MARKER_MISMATCH')
    manifest = strict_json(manifest_bytes)
    _verify_set(folder, manifest)
    return manifest


def publish(output_root, artifacts, policy, *, protected_roots, checkpoint, validate):
    out = prepare_destination(output_root, protected_roots)
    require(set(artifacts) == ARTIFACTS and all(type(raw) is bytes for raw in artifacts.values()), 'PUBLICATION_ARTIFACT_SET')
    require(all(len(raw) <= policy['max_artifact_bytes'] for raw in artifacts.values()), 'OUTPUT_ARTIFACT_LIMIT')
    manifest = dict(completion_version='1.0.0', status='completed', files={name: dict(bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest()) for name, raw in sorted(artifacts.items())})
    raw_manifest = encode(manifest)
    marker = (hashlib.sha256(raw_manifest).hexdigest()+'\n').encode('ascii')
    require(sum(map(len, artifacts.values()))+len(raw_manifest)+len(marker) <= policy['max_output_bytes'], 'OUTPUT_BYTE_LIMIT')
    check_chain(out.parent)
    staging = out.parent/('.p73-'+uuid.uuid4().hex)
    created = False
    try:
        try:
            staging.mkdir()
        except FileExistsError as exc:
            raise BundleError('STAGING_COLLISION') from exc
        created = True
        for name, raw in sorted(artifacts.items()):
            checkpoint()
            check_chain(staging)
            with (staging/name).open('xb') as stream:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
        validate({name: strict_json(safe_read(staging/name, policy['max_artifact_bytes'])) for name in sorted(artifacts)})
        with (staging/'completion_manifest.json').open('xb') as stream:
            stream.write(raw_manifest)
            stream.flush()
            os.fsync(stream.fileno())
        _verify_set(staging, manifest)
        checkpoint()
        with (staging/'COMPLETED').open('xb') as stream:
            stream.write(marker)
            stream.flush()
            os.fsync(stream.fileno())
        checkpoint()
        check_chain(out.parent)
        require(not out.exists(), 'OUTPUT_ALREADY_EXISTS')
        try:
            _commit(staging, out)
        except FileExistsError as exc:
            raise BundleError('OUTPUT_ALREADY_EXISTS') from exc
        except OSError as exc:
            raise BundleError('DIRECTORY_COMMIT_FAILED') from exc
    except BaseException as exc:
        # Only this invocation's opaque staging, never an input or completed output.
        if created and staging.exists():
            check_chain(staging)
            shutil.rmtree(staging)
        if isinstance(exc, OSError):
            raise BundleError('PUBLICATION_IO_ERROR') from exc
        raise
    return dict(status='COMPLETED', files=sorted(artifacts), completion_manifest_sha256=hashlib.sha256(raw_manifest).hexdigest())
