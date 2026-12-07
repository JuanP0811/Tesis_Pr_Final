"""New artificial review fixtures; no historical builders, bundles or private data."""
import hashlib
import json
from pathlib import Path
import sys

import pyarrow as pa
import pyarrow.parquet as pq

from rca_b0.extraction import extract_bundle
from rca_b0.fact_catalog import validate_catalog
from rca_b0.ingestion import logical_type
from rca_b0.models import ExtractionConfig, TraceProfile
from rca_b0.rule_models import comparison_key, digest, identifier, pair_key
from rca_b0.semantic_registry import entry_claim, RAW_KINDS
from rca_b0.rules import evaluate_catalog
from rca_b0.ranking import evaluate_decision

OUT = Path(__file__).resolve().parents[1]
ROOT = OUT.parents[2]
POLICY = json.loads((OUT.parents[1]/'configs/ranking_synthetic_v1.json').read_text(encoding='utf-8'))  # campana: core/configs (was ROOT/'b0_baseline/configs')


def record(name, value):
    folder = OUT/'probe_results'/('optimized' if sys.flags.optimize else 'normal')
    folder.mkdir(parents=True, exist_ok=True)
    with (folder/(name+'.json')).open('x', encoding='utf-8') as stream:
        json.dump(value, stream, indent=2, ensure_ascii=False, allow_nan=False)
        stream.write('\n')


def capture(root, *, metrics=True, traces=False, roles=False, failed=False, logs=0, owner='local-control'):
    root = Path(root)
    root.mkdir()
    (root/'data').mkdir()
    tables = {}
    if metrics:
        tables['metrics'] = pa.table({'time': pa.array([0, 1, 720, 721], type=pa.int64()), owner+'_state': [1., 3., 5., 7.]})
    if traces:
        rows = []
        for phase, base in (('PRE', 0), ('POST', 720)):
            for i in range(2):
                trace = phase.lower()+'-attempt-'+str(i)
                for side, entity, dur in (('CLIENT', 'caller-a', 20+i*10), ('SERVER', 'worker-b', 10+i*5)):
                    row = dict(time='00:00', traceID=trace, spanID=trace+'-'+side,
                        parentSpanID=trace+'-CLIENT' if side == 'SERVER' else None, serviceName=entity,
                        operationName='Work', startTime=base+2*i+(side == 'SERVER'), duration=dur,
                        statusCode=14 if failed and phase == 'POST' and side == 'CLIENT' else 0)
                    if roles: row['role'] = side
                    rows.append(row)
        tables['traces'] = pa.Table.from_pylist(rows)
    if logs:
        tables['logs'] = pa.table({'timestamp': pa.array([720]*logs, type=pa.int64()),
            'container_name': [owner]*logs, 'message': ['artificial captured record']*logs})
    descriptors = []
    for source in ('metrics', 'logs', 'traces', 'kubernetes'):
        alias = 'src-'+hashlib.sha256(('review-'+source).encode()).hexdigest()[:12]
        available = source in tables
        d = dict(source=source, alias=alias, format=None, relative_path=None, sha256=None, adapter_id=None,
            availability=dict(status='not_collected', reason_code='NOT_COLLECTED'), schema_columns=[], column_map={},
            timestamp=None, units=[], semantics={})
        if available:
            table = tables[source].replace_schema_metadata(None)
            path = root/'data'/(alias+'.parquet')
            pq.write_table(table, path)
            mapping = {'timestamp': 'time'} if source == 'metrics' else {'timestamp': 'timestamp', 'entity': 'container_name', 'message': 'message'} if source == 'logs' else {
                'timestamp': 'startTime', 'entity': 'serviceName', 'trace_id': 'traceID', 'span_id': 'spanID',
                'parent_span_id': 'parentSpanID', 'operation': 'operationName', 'duration': 'duration', 'status': 'statusCode'}
            roles_by_column = {v: k for k, v in mapping.items()}
            d.update(format='parquet', relative_path='data/'+path.name, sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                adapter_id='metrics_wide_v1' if source == 'metrics' else source+'_table_v1',
                availability=dict(status='available', reason_code='CAPTURED'), column_map=mapping,
                schema_columns=[dict(name=f.name, logical_type=logical_type(f.type), nullable=f.nullable,
                    role=roles_by_column.get(f.name, 'measurement' if source == 'metrics' else 'auxiliary')) for f in table.schema],
                timestamp=dict(column=mapping['timestamp'], encoding='unix_integer', unit='s', timezone='UTC'),
                units=[dict(field=f.name, unit='s' if f.name == mapping['timestamp'] else 'unknown',
                    status='documented' if f.name == mapping['timestamp'] else 'unknown', native_identity='field-'+f.name)
                    for f in table.schema if f.name == mapping['timestamp'] or source == 'metrics' or f.name == 'duration'],
                semantics=dict(instrumentation_profile='tabular-v1', **({'metric_kind': 'gauge'} if source == 'metrics' else {})))
        descriptors.append(d)
    manifest = dict(contract_version='0.1.0', mode='offline', run_id='run-11111111-1111-4111-8111-111111111111',
        case_id='case-87654321', dataset_alias='dataset-111111111111', system_entity=dict(type='cluster', name='system-111111111111'),
        observation_windows=dict(reference=dict(start=0, end_exclusive=720), analysis=dict(start=720, end_exclusive=1440)),
        sources=descriptors, read_capabilities=dict(listed_files_only=True, network=False, discovery=False, plugins=False),
        technical_limits=dict(max_input_bytes=1_000_000, max_rows_per_source=10000, max_context_records=5, max_wall_seconds=120))
    raw = (json.dumps(manifest, sort_keys=True)+'\n').encode()
    (root/'run_manifest.json').write_bytes(raw)
    doc, audit = extract_bundle(root, config=ExtractionConfig(traces=TraceProfile(role_column='role' if roles else None)))
    return validate_catalog(doc, audit, raw)


def attest(reg, catalog, kind, payload, aliases, body=None):
    entry = dict(kind=kind, version='1.0.0', scope=dict(manifest_sha256=catalog.document['manifest_sha256'], source_aliases=sorted(set(aliases))), payload=payload)
    entry['entry_id'] = identifier('entry-', entry_claim(entry))
    proof = dict(kind=kind, scope=entry['scope'], claim_sha256=digest(entry_claim(entry)),
        evidence_sha256=digest(body if body is not None else payload), origin='synthetic_fixture',
        basis='Artificial review construction; not an assertion about a historical instrument.')
    proof['proof_id'] = identifier('proof-', proof)
    reg['proofs'].append(proof)
    entry.update(status='verified', proof_refs=[proof['proof_id']])
    reg['entries'].append(entry)
    return proof['proof_id']


def registry(catalog, *, intrinsic=False, dependency=False, protocol=False):
    reg = dict(registry_version='1.0.0', entries=[], proofs=[])
    bodies, seen, observed = {}, set(), {}
    for f in catalog.document['facts']:
        if f['entity']:
            observed.setdefault(f['entity'], set()).add((f['source_alias'], RAW_KINDS[f['source']]))
        key = comparison_key(f)
        if f['statistic'] in ('distribution_summary', 'text_record_summary') and key not in seen:
            seen.add(key)
            attest(reg, catalog, 'comparability', dict(key=key, stable_scale=True, stable_transform=True,
                stable_aggregation=True, stable_filters=True, stable_population=True, population_basis='captured_records'), [f['source_alias']])
            if f['source'] == 'metrics':
                body = dict(contract_version='1.0.0', kind='owned_state_localization', manifest_sha256=catalog.document['manifest_sha256'],
                    scope_key=key, predicate_sha256=digest(POLICY['witness_templates'][0]['predicate']),
                    property_semantics='intrinsic_internal_state_violation', intrinsic_owner_only=True, excludes_remote_outcomes=True,
                    provenance_group='review-acquisition', independent_of=[]) if intrinsic else None
                ref = attest(reg, catalog, 'measurement', dict(key=key, metric_kind='gauge', ownership='own', purpose='business',
                    owner_kind='service', physical_unit='unknown', physical_status='unknown'), [f['source_alias']], body=body)
                if body: bodies[ref] = body
            if protocol and f['source'] == 'traces' and f['population'] in ('client_total', 'server_total', 'unknown_role_total'):
                attest(reg, catalog, 'protocol', dict(key=key, protocol='fixture-protocol', attribute='statusCode',
                    mapping={'0': 'success', '14': 'communication_failure'}, perspective='unknown', purpose='business', terminal=True), [f['source_alias']])
        if dependency and f['statistic'] == 'relation_record_count':
            attest(reg, catalog, 'dependency', dict(relation_fact_id=f['fact_id'], level=3), [f['source_alias']])
    for name, members in sorted(observed.items()):
        attest(reg, catalog, 'identity', dict(canonical_name=name, canonical_kind='service', members=[
            dict(source_alias=a, raw_kind=k, raw_name=name) for a, k in sorted(members)]), [a for a, _ in members])
    return reg, bodies


def profile(family, variant, parameters, name, depends=()):
    return dict(rule_id=name, profile_version='1.0.0', family=family, variant=variant, enabled=True, required=True,
        approval_status='fixture_defined', parameters=parameters, depends_on=list(depends))


def own_profiles():
    coverage = dict(min_valid_samples=2, min_valid_fraction=1., coverage_basis='documented_population')
    return [profile('R-LA', 'S', dict(**coverage, statistic='mean', direction='increase', min_relative_effect=.5,
        min_standardized_effect=2., reference_guard='native_only'), 'own'),
        profile('R-HC', 'alternative', dict(**coverage, hypothesis_id='fixture-internal-property', premise_id='fixture-bound',
            predicate=POLICY['witness_templates'][0]['predicate'], require_physical_unit=False), 'positive')]


def run(catalog, reg, profiles):
    config = dict(config_version='1.0.0', purpose='synthetic_only', profiles=profiles)
    return evaluate_catalog(catalog, config, reg, input_origin='synthetic'), config


def decide(catalog, reg, bodies, profiles, policy=None):
    rule_run, cfg = run(catalog, reg, profiles)
    result = evaluate_decision(rule_run, policy or POLICY, catalog=catalog, rule_configuration=cfg,
        semantic_registry=reg, technical_contracts=bodies, input_origin='synthetic')
    return result, rule_run, cfg
