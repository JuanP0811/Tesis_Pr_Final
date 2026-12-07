"""Self-contained artificial pilot inputs; no historical registry or observations."""
import hashlib
import json

import pyarrow as pa
import pyarrow.parquet as pq

from rca_b0.v2.pilot_transport import PilotPermit, VERSION


def unit_bytes():
    registry = json.dumps(dict(registry_version='1.0.0', activated=False, fields=[])).encode()
    operational = json.dumps(dict(version='2.0.0', activated=False,
        supersedes_physical_confirmations=False,
        prior_registry=dict(sha256=hashlib.sha256(registry).hexdigest()), fields=[])).encode()
    return registry, operational


def artificial_pilot(root, pre=720, post=720, case='case-7001', multimodal=False, **extra):
    root.mkdir()
    start = 1700000000
    times = [start + block * duration // 3 + offset
        for base, duration in ((0, pre), (pre, post))
        for block in range(3) for offset in range(3)]
    # Include the phase origin independently of each phase's duration.
    times[9:] = [t + pre for t in times[9:]]
    table = pa.table({'time': pa.array(times, type=pa.int64()), 'a_cpu': [10.] * 9 + [40.] * 9})
    source_file = case + '_metrics.parquet'
    pq.write_table(table, root / source_file)
    records = {'metrics': dict(file=source_file, sha256=hashlib.sha256((root / source_file).read_bytes()).hexdigest())}
    if multimodal:
        tables = {
            'logs': pa.table({'timestamp': times, 'container_name': ['a']*18,
                'message': ['artificial baseline']*9 + ['artificial timeout']*9}),
            'traces': pa.table({'startTime': times, 'traceID': [f'trace-{i}' for i in range(18)],
                'spanID': [f'span-{i}' for i in range(18)], 'parentSpanID': pa.array([None]*18,type=pa.string()),
                'serviceName': ['a']*18, 'operationName': ['Call']*18, 'duration': [10]*9+[30]*9, 'statusCode': [0]*18})}
        for name, values in tables.items():
            file = case+'_'+name+'.parquet'
            pq.write_table(values, root/file)
            records[name] = dict(file=file, sha256=hashlib.sha256((root/file).read_bytes()).hexdigest())
    manifest = dict(case_id=case, manifest_version='0.1.0', sources={s:r['file'] for s,r in records.items()},
        temporal_policy=dict(interval_convention='[start,end)',
            reference=dict(start=start, end=start+pre), analysis=dict(start=start+pre, end=start+pre+post)))
    manifest_file = case + '_experiment_manifest.json'
    (root / manifest_file).write_bytes(json.dumps(manifest).encode())
    doc = dict(version=VERSION, case_id=case, approved_root=str(root.absolute()), manifest_file=manifest_file,
        manifest_sha256=hashlib.sha256((root / manifest_file).read_bytes()).hexdigest(),
        sources=records,
        excluded_from_reserved=True, authorization_basis='Artificial campaign regression fixture',
        data_kind='synthetic_structure', timestamp_units={s:'s' for s in records},
        limits=dict(max_input_bytes=134217728, max_rows_per_source=1000000, max_decoded_bytes=536870912,
            max_artifact_bytes=16777216, max_output_bytes=67108864, max_wall_seconds=120))
    doc.update(extra)
    return PilotPermit.from_document(doc), times


def deterministic_legacy(monkeypatch):
    """Freeze runtime telemetry and machine-specific authorization location before encoding."""
    import time
    import rca_b0.extraction as extraction
    import rca_b0.v2.pilot_cli as cli
    monkeypatch.setattr(time, 'monotonic', lambda: 100.)
    monkeypatch.setattr(time, 'process_time', lambda: 100.)
    memory = lambda: dict(working_set_bytes=None, peak_working_set_bytes=None, measurement='synthetic_fixture')
    monkeypatch.setattr(extraction, 'memory_counters', memory)
    monkeypatch.setattr(cli, 'memory_counters', memory)
    original_digest, original_envelope = cli.digest, cli.envelope
    def stable_digest(value):
        if isinstance(value, dict) and 'approved_root' in value:
            value = value | {'approved_root': 'SYNTHETIC_ROOT'}
        return original_digest(value)
    def stable_envelope(name, view, provenance):
        if name == 'run_report_v2':
            view = view | {'authorization': view['authorization'] | {'approved_root': 'SYNTHETIC_ROOT'}}
        return original_envelope(name, view, provenance)
    monkeypatch.setattr(cli, 'digest', stable_digest)
    monkeypatch.setattr(cli, 'envelope', stable_envelope)
