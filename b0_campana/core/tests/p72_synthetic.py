"""Observables and technical attestations constructed synthetically, never incident labels."""
from dataclasses import asdict
import hashlib
import json
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from bundle_support import absent, clean_table, descriptor, manifest, write_manifest
from rca_b0.extraction import extract_bundle
from rca_b0.fact_catalog import validate_catalog
from rca_b0.models import ExtractionConfig, TraceProfile, canonical
from rca_b0.rule_models import comparison_key, digest, identifier, pair_key
from rca_b0.semantic_registry import entry_claim


def capture(root, tables, *, metric_kind='unknown', metric_unit='unknown', duration_unit='unknown', role_column=None, status_protocol=None, duration_unit_column=None):
    root = Path(root)
    root.mkdir()
    (root/'data').mkdir()
    descriptors = []
    for source in ('metrics', 'logs', 'traces', 'kubernetes'):
        if source not in tables:
            descriptors.append(absent(source))
            continue
        table = clean_table(tables[source])
        path = root/'data'/('src-'+hashlib.sha256(source.encode()).hexdigest()[:12]+'.parquet')
        pq.write_table(table, path)
        mapping = {'timestamp': 'time'} if source == 'metrics' else (
            {'timestamp': 'timestamp', 'entity': 'container_name', 'message': 'message'} if source == 'logs' else
            {'timestamp': 'startTime', 'entity': 'serviceName', 'trace_id': 'traceID', 'span_id': 'spanID',
             'parent_span_id': 'parentSpanID', 'operation': 'operationName', 'duration': 'duration', 'status': 'statusCode'})
        d = descriptor(source, table, path, mapping, 's', 'metrics_wide_v1' if source == 'metrics' else source+'_table_v1')
        if source == 'metrics':
            d['semantics']['metric_kind'] = metric_kind
            if metric_unit != 'unknown':
                for u in d['units']:
                    if u['field'] != 'time':
                        u.update(unit=metric_unit, status='documented')
        if source == 'traces' and duration_unit != 'unknown':
            next(u for u in d['units'] if u['field'] == 'duration').update(unit=duration_unit, status='documented')
        descriptors.append(d)
    m = manifest(descriptors)
    m.update(run_id='run-00000000-0000-4000-8000-000000000001', case_id='case-12345678',
             dataset_alias='dataset-000000000001', system_entity=dict(type='cluster', name='system-000000000001'))
    write_manifest(root, m)
    config = ExtractionConfig(traces=TraceProfile(role_column=role_column, status_protocol=status_protocol,
                                                duration_unit_column=duration_unit_column))
    facts, audit = extract_bundle(root, config=config)
    raw = (root/'run_manifest.json').read_bytes()
    return facts, audit, raw


def metric_capture(root, pre=(1., 3.), post=(5., 7.), *, metric_kind='unknown', entity='service-a'):
    times = list(range(len(pre))) + list(range(720, 720+len(post)))
    return capture(root, {'metrics': pa.table({'time': pa.array(times, type=pa.int64()), entity+'_measurement': pa.array(list(pre)+list(post), type=pa.float64())})}, metric_kind=metric_kind)


def trace_table(*, roles=True, post_failure=True, client_post=(30, 300), server_post=(9, 1), operation='Call'):
    rows = []
    for phase, base in (('PRE', 0), ('POST', 720)):
        client = (10, 100) if phase == 'PRE' else client_post
        server = (9, 1) if phase == 'PRE' else server_post
        for i in range(2):
            trace = phase.lower()+'-trace-'+str(i)
            for side, owner, duration, status in (
                ('CLIENT', 'service-a', client[i], 14 if phase == 'POST' and post_failure else 0),
                ('SERVER', 'service-b', server[i], 0)):
                rows.append(dict(time='00:00', traceID=trace, spanID=trace+'-'+side,
                    parentSpanID=trace+'-CLIENT' if side == 'SERVER' else None,
                    serviceName=owner, operationName=operation, startTime=base+2*i+(side == 'SERVER'),
                    duration=duration, statusCode=status, role=side))
    columns = {}
    for key in rows[0]:
        if key == 'role' and not roles:
            continue
        dtype = pa.int64() if key in ('startTime', 'duration', 'statusCode') else pa.string()
        columns[key] = pa.array([r[key] for r in rows], type=dtype)
    return pa.table(columns)


def trace_capture(root, *, roles=True, duration_unit='ms', post_failure=True, client_post=(30, 300), server_post=(9, 1)):
    table = trace_table(roles=roles, post_failure=post_failure, client_post=client_post, server_post=server_post)
    return capture(root, {'traces': table}, duration_unit=duration_unit, role_column='role' if roles else None)


def empty_registry():
    return dict(registry_version='1.0.0', entries=[], proofs=[])


def attest(registry, catalog, kind, payload, aliases, status='verified'):
    entry = dict(kind=kind, version='1.0.0', scope=dict(manifest_sha256=catalog.document['manifest_sha256'], source_aliases=sorted(set(aliases))), payload=payload)
    entry['entry_id'] = identifier('entry-', entry_claim(entry))
    entry['status'] = status
    entry['proof_refs'] = []
    if status == 'verified':
        proof = dict(kind=kind, scope=entry['scope'], claim_sha256=digest(entry_claim(entry)),
                     evidence_sha256=digest(dict(technical_fixture_contract=payload, kind=kind)),
                     origin='synthetic_fixture', basis='Synthetic instrumentation contract, fixed by fixture construction, not a cause label.')
        proof['proof_id'] = identifier('proof-', proof)
        registry['proofs'].append(proof)
        entry['proof_refs'] = [proof['proof_id']]
    registry['entries'].append(entry)
    return entry


def registry_for(inputs, *, comparable=True, measurement=True, physical=True, roles=True, protocol=False, dependency=False, pairing=True, metric_kind='gauge'):
    catalog = validate_catalog(*inputs)
    registry = empty_registry()
    seen = set()
    for f in catalog.document['facts']:
        key = comparison_key(f)
        if f['statistic'] not in ('distribution_summary', 'text_record_summary') or key in seen:
            continue
        seen.add(key)
        if comparable:
            attest(registry, catalog, 'comparability', dict(key=key, stable_scale=True, stable_transform=True,
                stable_aggregation=True, stable_filters=True, stable_population=True, population_basis='captured_records'), [f['source_alias']])
        if measurement and f['statistic'] == 'distribution_summary':
            trace = f['source'] == 'traces'
            attest(registry, catalog, 'measurement', dict(key=key,
                metric_kind='duration' if trace else metric_kind,
                ownership='remote' if trace and f['population'] in ('client_total', 'paired_client', 'paired_gap', 'unknown_role_total') else 'own',
                purpose='business' if trace else 'resource', owner_kind='service', physical_unit=f['unit']['unit'],
                physical_status='confirmed' if physical and f['unit']['unit'] != 'unknown' else 'unknown'), [f['source_alias']])
        if protocol and f['source'] == 'traces' and f['population'] in ('client_total', 'server_total', 'unknown_role_total'):
            attest(registry, catalog, 'protocol', dict(key=key, protocol='grpc', attribute='statusCode',
                mapping={'0': 'success', '14': 'communication_failure'}, perspective='unknown', purpose='business', terminal=True), [f['source_alias']])
    aliases = [s['alias'] for s in catalog.manifest['sources'] if s['source'] == 'traces' and s['availability']['status'] == 'available']
    if roles and aliases and catalog.document['semantic_config']['traces']['role_column']:
        attest(registry, catalog, 'roles', dict(source_alias=aliases[0], column='role',
            mapping={'CLIENT': 'CLIENT', 'SERVER': 'SERVER'}), aliases)
    paired = set()
    for f in catalog.document['facts']:
        if dependency and f['statistic'] == 'relation_record_count':
            attest(registry, catalog, 'dependency', dict(relation_fact_id=f['fact_id'], level=3), [f['source_alias']])
        if pairing and f['population'] in ('paired_client', 'paired_server', 'paired_gap') and pair_key(f) not in paired:
            paired.add(pair_key(f))
            attest(registry, catalog, 'pairing', dict(pair_key=pair_key(f)), [f['source_alias']])
    return registry


def coverage():
    return dict(min_valid_samples=2, min_valid_fraction=1., coverage_basis='documented_population')


def change_parameters():
    return dict(**coverage(), statistic='mean', direction='increase', min_relative_effect=.5,
                min_standardized_effect=2., reference_guard='native_only')


def profile(family, variant, params, rule_id=None, *, enabled=True, required=True, depends_on=()):
    params = dict(params)
    if family == 'R-PS':
        # Explicit field in generated synthetic profiles, not a runtime default.
        params.setdefault('pairing_coverage_scope', 'source_phase')
    return dict(rule_id=rule_id or family+'-'+variant, profile_version='1.0.0', family=family, variant=variant,
        enabled=enabled, required=required, approval_status='fixture_defined', parameters=params, depends_on=list(depends_on))


def configuration(*profiles):
    return dict(config_version='1.0.0', purpose='synthetic_only', profiles=list(profiles))


def refutation():
    return dict(op='le', left=dict(slot='post', statistic='p90'), right=dict(slot='pre', statistic='p90'))


def refresh(facts, audit):
    """Resign artificial modifications for adversarial semantic tests, not integrity attacks."""
    from rca_b0.models import identity
    for f in facts['facts']:
        f['fact_id'] = identity('fact-', {k: v for k, v in f.items() if k != 'fact_id'})
    audit['analytical_sha256'] = digest(facts)
    audit['fact_count'] = len({f['fact_id'] for f in facts['facts']})
    for s in audit['sources']:
        s['facts'] = len({f['fact_id'] for f in facts['facts'] if f['source_alias'] == s['alias']})
