"""New opt-in sharded transport; original interpretation CLI/algorithms remain intact."""
import argparse
import json
from pathlib import Path
import sys
import time

from ..errors import BundleError
from ..extraction import memory_counters
from ..publishing import safe_read
from ..rule_models import digest, require
from .contracts import ARTIFACTS
from .interpretation import VERSION as LOGICAL_VERSION, correlate_spans, explain_publication
from .interpretation_io import _neutral_path, _load_publication, _trace_records, fresh_read_authorization
from .interpretation_shards import VERSION, publish_fragmented, verify_fragmented
from .pilot_guard import install_guard
from .pilot_transport import read_json


def transport_read_authorization(doc, expected):
    require(type(doc) is dict and doc.get('version') == VERSION, 'SHARDS_PHASE_AUTHORIZATION')
    # Explicit version adaptation of the authorization DTO only. The original doc is
    # hashed in audit; no global, policy, data-kind or authorization flag is changed.
    return fresh_read_authorization(dict(doc, version=LOGICAL_VERSION), expected)


def run_fragmented(publication, expected, output, *, interpretation_only, fragmented_publication,
                   authorization=None, fresh_read=False, guard=True):
    require(interpretation_only is True and fragmented_publication is True, 'SHARDS_OPT_IN_REQUIRED')
    require((authorization is None and not fresh_read) or (authorization is not None and fresh_read is True), 'SHARDS_PHASE_AUTHORIZATION')
    permit = transport_read_authorization(authorization, expected) if authorization is not None else None
    require(guard or permit is not None and permit.document['data_kind'] == 'synthetic_structure', 'SHARDS_GUARD_REQUIRED')
    source, out = _neutral_path(publication), _neutral_path(output)
    protected = [source] + ([Path(permit.document['approved_root'])] if permit else [])
    # Publisher's private staging needs a writable parent. Give this dedicated worker
    # only this new destination and its opaque staging prefix, not baseline write access.
    from .pilot_cli import prepare_pilot_destination
    import uuid
    staging = out.parent / ('.sharded-' + uuid.uuid4().hex)
    prepare_pilot_destination(out, protected)
    exact = [source / n for n in ARTIFACTS | {'completion_manifest.json', 'COMPLETED'}]
    if permit:
        p = permit.document
        exact += [Path(p['approved_root']) / p['manifest_file'], Path(p['approved_root']) / p['sources']['traces']['file']]
    controls = dict(os_security_boundary_verified=False, network='not_installed_synthetic_test_only')
    if guard:
        controls = install_guard(read_files=exact,
            read_roots=[Path(__file__).resolve().parents[1], Path(sys.prefix), Path(sys.base_prefix)], write_roots=[out, staging])
    start, cpu = time.monotonic(), time.process_time()
    def checkpoint():
        require(time.monotonic() - start <= 900, 'SHARDS_TIME_LIMIT')
    views = _load_publication(source, expected)
    original_manifest = read_json(safe_read(source / 'completion_manifest.json', 1048576), 1048576)
    correlation, source_receipt = None, None
    read_seconds, graph_seconds = 0.0, 0.0
    if permit:
        before = time.monotonic()
        records, scope, source_receipt = _trace_records(permit, views, checkpoint)
        read_seconds = time.monotonic() - before
        before = time.monotonic()
        correlation = correlate_spans(records, scope, checkpoint=checkpoint)
        graph_seconds = time.monotonic() - before
        del records
    report = explain_publication(views, publication_sha256=expected, correlation=correlation)
    mirror = explain_publication(views, publication_sha256=expected, correlation=None)
    require(dict(report, correlation=None) == mirror, 'SHARDS_BASELINE_MIRROR')
    audit = dict(baseline_completion_sha256=expected,
        baseline_evidence_package_sha256=original_manifest['files']['evidence_package.json']['sha256'],
        baseline_mirror_sha256=digest(mirror), source_read_receipt=source_receipt,
        fresh_authorization_sha256=digest(authorization) if permit else None,
        baseline_method_reexecuted=False, baseline_scoring_unchanged=True, controls=controls,
        pairing_status='additional_authorized_factual_read' if permit else 'NOT_RUN_NO_NEW_AUTHORIZATION',
        timings=dict(read_seconds=read_seconds, graph_seconds=graph_seconds,
                     wall_seconds_precommit=time.monotonic()-start, cpu_seconds_precommit=time.process_time()-cpu))
    result = publish_fragmented(report, audit, out, protected_roots=protected, checkpoint=checkpoint, _staging_root=staging)
    return dict(status='INTERPRETATION_SHARDED_COMPLETED', transport_version=VERSION, logical_version=LOGICAL_VERSION,
        completion_manifest_sha256=result['completion_manifest_sha256'], logical_report=result['logical_report'],
        fully_reconstructed=result['fully_reconstructed'], link_count=result['link_count'], issue_count=result['issue_count'],
        shards=result['shards'], physical_bytes=result['physical_bytes'], candidates=len(report['candidate_explanations']),
        baseline_evidence_package_sha256=audit['baseline_evidence_package_sha256'], baseline_mirror_sha256=audit['baseline_mirror_sha256'],
        scoring_changed=False, output_root=str(out), wall_seconds=time.monotonic()-start, cpu_seconds=time.process_time()-cpu,
        memory=memory_counters())


def main(argv=None):
    parser = argparse.ArgumentParser(prog='python -m rca_b0.v2.interpretation_shards_cli')
    sub = parser.add_subparsers(dest='operation', required=True)
    run = sub.add_parser('run')
    for name in ('publication', 'completion-sha256', 'output-root'):
        run.add_argument('--' + name, required=True)
    run.add_argument('--interpretation-only', action='store_true', required=True)
    run.add_argument('--fragmented-publication', action='store_true', required=True)
    run.add_argument('--fresh-read-permit')
    run.add_argument('--fresh-correlation-read', action='store_true')
    verify = sub.add_parser('verify')
    verify.add_argument('--output-root', required=True)
    verify.add_argument('--completion-sha256', required=True)
    args = parser.parse_args(argv)
    try:
        if args.operation == 'verify':
            result = verify_fragmented(args.output_root, expected_completion_sha256=args.completion_sha256)
            result = {k: v for k, v in result.items() if k not in ('report', 'header', 'audit')}
        else:
            auth = None if args.fresh_read_permit is None else read_json(safe_read(_neutral_path(args.fresh_read_permit), 1048576), 1048576)
            result = run_fragmented(args.publication, args.completion_sha256, args.output_root,
                interpretation_only=args.interpretation_only, fragmented_publication=args.fragmented_publication,
                authorization=auth, fresh_read=args.fresh_correlation_read)
    except (BundleError, PermissionError, ValueError, TypeError, KeyError) as exc:
        print(json.dumps(dict(status='TECHNICAL_FAILURE', code=exc.code if isinstance(exc, BundleError) else type(exc).__name__)), file=sys.stderr)
        return 2
    except (MemoryError, KeyboardInterrupt):
        print(json.dumps(dict(status='TECHNICAL_FAILURE', code='SHARDS_RESOURCE_OR_CANCELLED')), file=sys.stderr)
        return 3
    except Exception as exc:
        print(json.dumps(dict(status='TECHNICAL_FAILURE', code='SHARDS_INTERNAL_' + type(exc).__name__)), file=sys.stderr)
        return 3
    print(json.dumps(result, ensure_ascii=True, allow_nan=False))
    return 0


if __name__ == '__main__':
    sys.exit(main())
