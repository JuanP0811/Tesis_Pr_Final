"""I3 exclusive fixed-set publisher; v1's allowlist is never changed."""
import hashlib
import os
import re
import shutil
import uuid

from ..access import check_chain
from ..contracts import strict_json
from ..errors import BundleError
from ..final_contracts import encode
from ..publishing import _commit, prepare_destination, root_path, safe_read
from ..rule_models import require
from .contracts import ARTIFACTS, VERSION


def _verify(folder, manifest):
    require(set(manifest)=={'completion_version','files'} and manifest['completion_version']==VERSION and
        set(manifest['files'])==ARTIFACTS,'V2_COMPLETION_INVALID')
    for name,record in manifest['files'].items():
        require(set(record)=={'bytes','sha256'} and type(record['bytes']) is int and 0<record['bytes']<=1048576,
                'V2_COMPLETION_INVALID')
        raw = safe_read(folder/name,record['bytes'],record['sha256'])
        require(len(raw)==record['bytes'],'V2_COMPLETION_SIZE')
        strict_json(raw)


def verify_published_v2(root):
    folder = root_path(root)
    require(re.fullmatch(r'[A-Za-z0-9_-]{1,80}',folder.name),'V2_STAGING_NOT_PUBLISHED')
    marker = safe_read(folder/'COMPLETED',65)
    raw = safe_read(folder/'completion_manifest.json',1048576)
    require(marker==(hashlib.sha256(raw).hexdigest()+'\n').encode(),'V2_COMPLETION_MARKER')
    doc = strict_json(raw)
    _verify(folder,doc)
    return doc


def publish_v2(root, artifacts, policy, *, protected_roots, checkpoint, validate):
    out = prepare_destination(root,protected_roots)
    require(set(artifacts)==ARTIFACTS and all(type(b) is bytes and len(b)<=policy['max_artifact_bytes'] for b in artifacts.values()),
            'V2_OUTPUT_ARTIFACT_LIMIT')
    manifest = dict(completion_version=VERSION,files={n:dict(bytes=len(b),sha256=hashlib.sha256(b).hexdigest()) for n,b in sorted(artifacts.items())})
    raw = encode(manifest)
    marker = (hashlib.sha256(raw).hexdigest()+'\n').encode()
    require(sum(map(len,artifacts.values()))+len(raw)+len(marker)<=policy['max_output_bytes'],'V2_OUTPUT_BYTE_LIMIT')
    staging = out.parent/('.b0v2-'+uuid.uuid4().hex)
    created = False
    try:
        staging.mkdir()
        created = True
        for n,b in sorted(artifacts.items()):
            checkpoint()
            check_chain(staging)
            with (staging/n).open('xb') as stream:
                stream.write(b); stream.flush(); os.fsync(stream.fileno())
        validate({n:strict_json(safe_read(staging/n,policy['max_artifact_bytes'])) for n in artifacts})
        for n,b in [('completion_manifest.json',raw),('COMPLETED',marker)]:
            if n=='COMPLETED':
                _verify(staging,manifest)
            with (staging/n).open('xb') as stream:
                stream.write(b); stream.flush(); os.fsync(stream.fileno())
        checkpoint()
        _commit(staging,out)
    except BaseException:
        if created:
            shutil.rmtree(staging,ignore_errors=True)
        raise
    return dict(status='COMPLETED',files=sorted(artifacts),completion_manifest_sha256=hashlib.sha256(raw).hexdigest())
