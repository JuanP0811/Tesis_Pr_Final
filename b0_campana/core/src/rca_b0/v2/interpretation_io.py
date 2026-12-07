"""Isolated opt-in interpretation adapter over completed B0 pilot publications.

Only a separate fresh-phase authorization enables an additional raw trace read.
Existing pilot permits alone cannot reopen data through this entrypoint.
"""
from importlib.resources import files
import json
import os
from pathlib import Path
import shutil
import sys
import time
import uuid

from jsonschema import Draft202012Validator

from ..access import check_chain
from ..contracts import reject_private_metadata
from ..final_contracts import encode
from ..ingestion import reject_revealing_values
from ..publishing import _commit, safe_read
from ..rule_models import digest, require
from .contracts import ARTIFACTS
from .interpretation import VERSION, correlate_spans, explain_publication, render_interpretation
from .multimodal_pipeline import validate_multimodal_schema
from .pilot_cli import prepare_pilot_destination, verify_pilot_publication
from .pilot_guard import install_guard
from .pilot_transport import PilotPermit, project_manifest, read_json, sha

SCHEMA = json.loads(files('rca_b0').joinpath('resources/v2-interpretation.schema.json').read_bytes())
Draft202012Validator.check_schema(SCHEMA)
MAX_ARTIFACT = 268435456
OUTPUTS = {'interpretation_report.json', 'interpretation_audit.json', 'interpretation.md'}
DENIED_NAMES = ('egt', 'ground_truth', 'evaluator_private', 'cases.parquet', 'root_cause')


def _neutral_path(path):
    path = Path(path).absolute()
    require('..' not in path.parts and not path.anchor.startswith('\\\\') and
            not any(token in part.casefold() for part in path.parts for token in DENIED_NAMES), 'INTERPRETATION_PRIVATE_PATH')
    return path


def validate_document(kind, doc):
    schema = dict(SCHEMA, **{'$ref': '#/$defs/' + kind})
    require(not list(Draft202012Validator(schema).iter_errors(doc)), 'INTERPRETATION_SCHEMA')
    encode(doc)


def _load_publication(root, expected):
    require(sha(safe_read(root / 'completion_manifest.json', 1048576)) == expected, 'INTERPRETATION_PUBLICATION_PIN')
    manifest = verify_pilot_publication(root)
    views = {}
    for filename, record in manifest['files'].items():
        doc = read_json(safe_read(root / filename, record['bytes'], record['sha256']))
        view = doc if filename == 'evidence_package.json' else doc['frozen_contract_view']
        if filename not in ('facts.json', 'extraction_audit.json', 'run_report_v2.json'):
            validate_multimodal_schema(filename, view)
        views[filename[:-5]] = view
    return views


def fresh_read_authorization(doc, expected):
    require(type(doc) is dict and set(doc) == {'version', 'purpose', 'confirmed_for_this_phase',
        'authorization_basis', 'publication_completion_sha256', 'pilot_permit'}, 'INTERPRETATION_FRESH_AUTHORIZATION')
    require(doc['version'] == VERSION and doc['purpose'] == 'additional_factual_trace_read' and
        doc['confirmed_for_this_phase'] is True and type(doc['authorization_basis']) is str and
        bool(doc['authorization_basis']) and doc['publication_completion_sha256'] == expected,
        'INTERPRETATION_FRESH_AUTHORIZATION')
    permit = PilotPermit.from_document(doc['pilot_permit'])
    require('traces' in permit.document['sources'], 'INTERPRETATION_TRACES_REQUIRED')
    _neutral_path(permit.document['approved_root'])
    return permit


def _trace_records(permit, views, checkpoint):
    import pyarrow as pa
    import pyarrow.parquet as pq
    p = permit.document
    baseline = views['run_report_v2']['authorization']
    for key in ('case_id', 'approved_root', 'manifest_file', 'manifest_sha256', 'sources', 'timestamp_units', 'data_kind'):
        require(p[key] == baseline[key], 'INTERPRETATION_SOURCE_SCOPE_MISMATCH')
    windows = project_manifest(permit)
    require(windows == views['run_report_v2']['source_adapter_receipt']['windows'], 'INTERPRETATION_WINDOW_MISMATCH')
    entry = p['sources']['traces']
    raw = safe_read(Path(p['approved_root']) / entry['file'], min(134217728, p['limits']['max_input_bytes']), entry['sha256'])
    parquet = pq.ParquetFile(pa.BufferReader(raw))
    require(parquet.metadata.num_rows <= min(1000000, p['limits']['max_rows_per_source']), 'INTERPRETATION_RECORD_LIMIT')
    require(not (set(parquet.metadata.metadata or {}) - {b'pandas', b'ARROW:schema'}), 'INTERPRETATION_FOOTER')
    for field in parquet.schema_arrow:
        reject_private_metadata({field.name: None})
    required = ('traceID', 'spanID', 'parentSpanID', 'serviceName', 'operationName', 'startTime', 'duration')
    require(set(required) <= set(parquet.schema_arrow.names), 'INTERPRETATION_REQUIRED_COLUMN')
    for name in required:
        t = parquet.schema_arrow.field(name).type
        require((pa.types.is_integer(t) if name == 'startTime' else pa.types.is_integer(t) or pa.types.is_floating(t)
            if name == 'duration' else pa.types.is_string(t) or pa.types.is_large_string(t)), 'INTERPRETATION_COLUMN_TYPE')
    checkpoint()
    table = parquet.read(columns=list(required), use_threads=False)
    require(table.nbytes <= min(536870912, p['limits']['max_decoded_bytes']), 'INTERPRETATION_DECODED_LIMIT')
    reject_revealing_values(table)
    columns = {name: table[name].to_pylist() for name in required}
    factor = {'s': 10**9, 'ms': 10**6, 'us': 10**3, 'ns': 1}[p['timestamp_units']['traces']]
    records = []
    for i in range(table.num_rows):
        if i % 1024 == 0:
            checkpoint()
        tick = columns['startTime'][i]
        records.append(dict(row_index=i, trace_id=columns['traceID'][i], span_id=columns['spanID'][i],
            parent_span_id=columns['parentSpanID'][i], owner=columns['serviceName'][i], operation=columns['operationName'][i],
            timestamp_ns=None if tick is None else tick * factor, duration=columns['duration'][i]))
    source = next(s for s in views['run_report_v2']['source_adapter_receipt']['sources'] if s['source'] == 'traces')
    scope = dict(manifest_sha256=p['manifest_sha256'], source_sha256=entry['sha256'],
                 source_alias=source['normalized_alias'], windows=windows)
    receipt = dict(original_file=entry['file'], original_sha256=entry['sha256'], bytes_read=len(raw), rows=len(records),
        projected_columns=list(required), timestamp_representation=p['timestamp_units']['traces'],
        timestamp_authority='existing_operational_representation_not_new_physical_confirmation',
        snapshot_source_sha256=source['normalized_sha256'], original_row_order_preserved=True)
    return records, scope, receipt


def _publish(root, staging, report, audit, checkpoint):
    objects = {'interpretation_report.json': report, 'interpretation_audit.json': audit}
    validate_document('report', report)
    validate_document('audit', audit)
    payloads = {n: encode(v) for n, v in objects.items()}
    payloads['interpretation.md'] = render_interpretation(report).encode('utf-8')
    require(all(len(v) <= MAX_ARTIFACT for v in payloads.values()) and sum(map(len, payloads.values())) <= 536870912,
            'INTERPRETATION_OUTPUT_LIMIT')
    manifest = dict(version=VERSION, files={n: dict(bytes=len(v), sha256=sha(v)) for n, v in sorted(payloads.items())})
    raw = encode(manifest)
    created = False
    try:
        staging.mkdir()
        created = True
        for name, value in payloads.items():
            checkpoint()
            with (staging / name).open('xb') as stream:
                stream.write(value)
                stream.flush()
                os.fsync(stream.fileno())
            reread = safe_read(staging / name, MAX_ARTIFACT, sha(value))
            if name == 'interpretation.md':
                require(reread.decode('utf-8') == render_interpretation(report), 'INTERPRETATION_PAYLOAD_REPLAY')
            else:
                decoded = read_json(reread)
                validate_document('report' if name == 'interpretation_report.json' else 'audit', decoded)
                require(decoded == objects[name], 'INTERPRETATION_PAYLOAD_REPLAY')
        for name, value in (('completion_manifest.json', raw), ('COMPLETED', (sha(raw) + '\n').encode())):
            with (staging / name).open('xb') as stream:
                stream.write(value)
                stream.flush()
                os.fsync(stream.fileno())
        checkpoint()
        _commit(staging, root)
    except BaseException:
        if created:
            shutil.rmtree(staging, ignore_errors=True)
        raise
    return sha(raw)


def verify_interpretation(root):
    root = _neutral_path(root)
    raw = safe_read(root / 'completion_manifest.json', 1048576)
    require(safe_read(root / 'COMPLETED', 65) == (sha(raw) + '\n').encode(), 'INTERPRETATION_COMPLETION')
    manifest = read_json(raw, 1048576)
    require(manifest['version'] == VERSION and set(manifest['files']) == OUTPUTS, 'INTERPRETATION_COMPLETION')
    for name, record in manifest['files'].items():
        require(type(record['bytes']) is int and 0 < record['bytes'] <= MAX_ARTIFACT, 'INTERPRETATION_OUTPUT_LIMIT')
        raw_doc = safe_read(root / name, record['bytes'], record['sha256'])
        require(len(raw_doc) == record['bytes'], 'INTERPRETATION_COMPLETION')
        if name != 'interpretation.md':
            validate_document('report' if name == 'interpretation_report.json' else 'audit', read_json(raw_doc))
    report = read_json(safe_read(root / 'interpretation_report.json', MAX_ARTIFACT))
    audit = read_json(safe_read(root / 'interpretation_audit.json', MAX_ARTIFACT))
    require(audit['report_sha256'] == digest(report), 'INTERPRETATION_REPORT_HASH')
    require(safe_read(root / 'interpretation.md', MAX_ARTIFACT).decode('utf-8') == render_interpretation(report), 'INTERPRETATION_PAYLOAD_REPLAY')
    return manifest


def enrich_publication(publication, expected, output, *, interpretation_only, fresh_authorization=None,
                       allow_fresh_read=False, guard=True):
    require(interpretation_only is True, 'INTERPRETATION_OPT_IN_REQUIRED')
    source = _neutral_path(publication)
    permit = None
    require((fresh_authorization is None and not allow_fresh_read) or
            (fresh_authorization is not None and allow_fresh_read is True), 'INTERPRETATION_FRESH_AUTHORIZATION')
    if fresh_authorization is not None:
        permit = fresh_read_authorization(fresh_authorization, expected)
    require(guard or permit is not None and permit.document['data_kind'] == 'synthetic_structure', 'INTERPRETATION_GUARD_REQUIRED')
    protected = [source] + ([Path(permit.document['approved_root'])] if permit else [])
    out = prepare_pilot_destination(_neutral_path(output), protected)
    check_chain(source)
    staging = out.parent / ('.interpretation-' + uuid.uuid4().hex)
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
        require(time.monotonic() - start <= 900, 'INTERPRETATION_TIME_LIMIT')
    views = _load_publication(source, expected)
    correlation, receipt, records, scope = None, None, None, None
    if permit:
        records, scope, receipt = _trace_records(permit, views, checkpoint)
        correlation = correlate_spans(records, scope, checkpoint=checkpoint)
    report = explain_publication(views, publication_sha256=expected, correlation=correlation)
    # Deterministic factual replay, separate from frozen B0's numerical replay.
    repeated = correlate_spans(records, scope, checkpoint=checkpoint) if permit else None
    require(report == explain_publication(views, publication_sha256=expected, correlation=repeated), 'INTERPRETATION_REPLAY')
    audit = dict(version=VERSION, report_sha256=digest(report), baseline_completion_sha256=expected,
        source_read_receipt=receipt, fresh_authorization_sha256=digest(fresh_authorization) if permit else None,
        baseline_method_reexecuted=False, baseline_scoring_unchanged=True, controls=controls,
        pairing_status='additional_authorized_factual_read' if permit else 'NOT_RUN_NO_NEW_AUTHORIZATION',
        reference_policy='all_candidates_support_checked_no_new_public_evidence_items',
        wall_seconds_precommit=time.monotonic() - start, cpu_seconds_precommit=time.process_time() - cpu)
    pin = _publish(out, staging, report, audit, checkpoint)
    return dict(status='INTERPRETATION_COMPLETED', version=VERSION, completion_manifest_sha256=pin,
        candidates=len(report['candidate_explanations']), scoring_changed=False,
        linked_spans=0 if correlation is None else len(correlation['links']), pairing_status=audit['pairing_status'],
        output_root=str(out), wall_seconds=time.monotonic() - start, cpu_seconds=time.process_time() - cpu)
