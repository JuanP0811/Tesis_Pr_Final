"""Validate decisions against public descriptors and preserve prior audit bytes."""
from collections import Counter
import csv
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

from jsonschema import Draft202012Validator

OUT = Path(__file__).resolve().parent
ROOT = OUT.parents[2]
V1 = OUT.parent / 'P7_units_v1'


def load(path):
    return json.loads(path.read_text(encoding='utf-8'))


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


errors = []


def check(condition, message):
    if not condition:
        errors.append(message)


registry = load(OUT / 'operational_units.v2.json')
v1 = load(V1 / 'units_registry.v1.json')
schema = load(OUT / 'operational_units.v2.schema.json')
Draft202012Validator.check_schema(schema)
schema_errors = list(Draft202012Validator(schema).iter_errors(registry))
for error in schema_errors:
    errors.append(f'Schema {error.json_path}: {error.message}')
old_fields = {f['id']: f for f in v1['fields']}
new_fields = {f['id']: f for f in registry['fields']}
check(len(new_fields) == len(registry['fields']) == 81, 'Duplicate/missing field')
check(set(old_fields) == set(new_fields), 'Field identity coverage differs from v1')
for label in ('prior_registry', 'evidence_catalog', 'source_index'):
    ref = registry[label]
    check(sha(ROOT / ref['path']) == ref['sha256'], f'Drift in {label}')

public = load(ROOT / 'b0_baseline/reports/P7_1_A_real_publication_summary.json')
expected_occurrences = Counter()
source_docs = {}
for b in public['bundles']:
    manifest_path = ROOT / b['bundle_path'] / 'run_manifest.json'
    rel = manifest_path.relative_to(ROOT).as_posix()
    manifest = load(manifest_path)
    for source in manifest['sources']:
        source_docs[rel, source['alias']] = source
        if source['availability']['status'] != 'available':
            continue
        for c in source['schema_columns']:
            if c['logical_type'] in ('int64', 'float64') or (source['source'], c['name']) == ('traces', 'time'):
                expected_occurrences[(source['source'], c['name'], rel, source['alias'])] += 1

actual_occurrences = Counter()
native_ids = []
kind_counts = Counter()
status_counts = Counter()
confirmed = set()
v1_evidence = load(V1 / 'evidence.json')['evidence']
v1_sources = {s['id']: s for s in load(V1 / 'source_index.json')['sources']}
for key, field in new_fields.items():
    old = old_fields[key]
    status = field['physical_unit_status']
    kind = field['operational_kind']
    status_counts[status] += 1
    kind_counts[kind] += 1
    expected_status = 'not_applicable' if key == 'traces.statusCode' else old['status']
    check(status == expected_status, f'Unexpected physical promotion/reclassification: {key}')
    check(field['proposed_unit'] == old['proposed_unit'] and field['candidate_units'] == old['candidate_units'], f'Unbacked candidates changed: {key}')
    if status == 'confirmed':
        confirmed.add(key)
    if status in ('unknown', 'proposed'):
        check(field['exported_unit'] == 'unknown' and field['unit_verified'] is False, f'Unknown silently resolved: {key}')
    check(field['runtime_activation'] is False and field['promql'] is None, f'Activation or fabricated OB query: {key}')
    check(field['evidence_ids'] == old['evidence_ids'], f'Evidence drift: {key}')
    for ref in field['source_version']:
        e = v1_evidence[ref['evidence_id']]
        check(ref['source_id'] == e['source_id'], f'Source mapping mismatch: {key}')
        check(ref['snapshot_sha256'] == v1_sources[e['source_id']]['sha256'], f'Source version mismatch: {key}')
    policy = field['operational_policy']
    if kind == 'native_numeric_signal':
        check(policy['representation'] == 'source_scoped_native_numeric', f'Physical representation assigned to native field: {key}')
        check('physical_conversion' in policy['unit_sensitive_operations_pending'], f'Native conversion not gated: {key}')
        if field['source'] == 'metrics':
            check('same_capture_same_field_PRE_POST_native_comparison' in policy['implemented_operations'], f'Missing native comparison: {key}')
        else:
            check(field['id'] == 'traces.duration' and len(policy['prospective_operations']) == 1, 'Trace comparison incorrectly described as implemented')
    if kind == 'primary_timestamp':
        check(policy['representation'] in ('s', 'us'), f'Primary timestamp changed: {key}')
    for a in field['occurrences']:
        occurrence = (field['source'], field['field'], a['manifest'], a['source_alias'])
        actual_occurrences[occurrence] += 1
        source = source_docs[a['manifest'], a['source_alias']]
        u = next((u for u in source['units'] if u['field'] == field['field']), None)
        check(a['contract_unit'] == (u['unit'] if u else 'unknown'), f'Contract unit changed: {key}')
        check(a['contract_status'] == (u['status'] if u else 'missing_declaration'), f'Contract status changed: {key}')
        scope = dict(manifest_sha256=sha(ROOT / a['manifest']), source_sha256=source['sha256'], source_alias=source['alias'], field=field['field'])
        check(a['native_scope'] == scope, f'Incorrect native scope: {key}')
        if kind == 'native_numeric_signal':
            expected_id = 'native-' + hashlib.sha256(json.dumps(scope, sort_keys=True, separators=(',', ':')).encode()).hexdigest()[:24]
            check(a['native_identity'] == expected_id, f'Incorrect native identity: {key}')
            native_ids.append(a['native_identity'])
        else:
            check(a['native_identity'] is None, f'Native numeric identity attached to non-numeric-policy field: {key}')
        if kind == 'primary_timestamp':
            check(policy['representation'] == a['contract_unit'], f'Timestamp contract override: {key}')

check(confirmed == {'metrics.time'}, 'Unsupported physical confirmation')
check(expected_occurrences == actual_occurrences, 'Descriptor occurrence coverage mismatch')
check(len(native_ids) == len(set(native_ids)), 'Native identities shared across fields/captures')
check(registry['activated'] is False, 'Registry activated')
check(registry['comparison_contract']['shared_native_unit_across_sources'] is False, 'Cross-source native comparison enabled')
check(registry['comparison_contract']['cross_signal_ranking_authorized'] is False, 'Cross-signal ranking implicitly authorized')

with (OUT / 'operational_units.v2.csv').open(encoding='utf-8-sig', newline='') as f:
    rows = list(csv.DictReader(f))
check(len(rows) == 81 and {f'{r["source"]}.{r["field"]}' for r in rows} == set(new_fields), 'CSV coverage')
for row in rows:
    field = new_fields[f'{row["source"]}.{row["field"]}']
    check(row['physical_unit_status'] == field['physical_unit_status'], 'CSV status mismatch')
    check(row['exported_unit'] == (field['exported_unit'] if field['exported_unit'] is not None else 'not_applicable'), 'CSV exported unit mismatch')
    check(row['operational_representation'] == field['operational_policy']['representation'], 'CSV operational mismatch')
table = (OUT / 'CAMPOS_81_DECISION_OPERATIVA.md').read_text(encoding='utf-8')
for field in registry['fields']:
    check(f'| {field["source"]} | `{field["field"]}` |' in table, f'Markdown missing field: {field["id"]}')

research_records = load(OUT / 'research_sources.json') + load(OUT / 'related_sources.json')
for rec in research_records:
    check(rec['status'] == 'retrieved', f'Unretrieved research source: {rec["id"]}')
    if rec['status'] == 'retrieved':
        check(sha(OUT / rec['path']) == rec['sha256'], f'Research snapshot changed: {rec["id"]}')
for rec in load(OUT / 'local_technical_evidence.json'):
    p = OUT / rec['snapshot']
    check(sha(p) == rec['sha256'] == sha(ROOT / rec['source_path']), f'Local technical drift: {rec["id"]}')
    lines = p.read_text(encoding='utf-8').splitlines()
    for excerpt in rec['excerpts']:
        a, b = excerpt['lines']
        check(excerpt['text'] == '\n'.join(lines[a - 1:b]), f'Local excerpt mismatch: {rec["id"]}')

before = load(OUT / 'protected_before.json')
changed = [rel for rel, value in before.items() if not (ROOT / rel).is_file() or sha(ROOT / rel) != value]
historical = load(ROOT / 'b0_baseline/reports/P7_1_B/baseline.json')['protected_hashes']
historical_mismatch = [rel for rel, value in historical.items() if sha(ROOT / rel) != value]
check(not changed, 'Protected files changed')
check(not historical_mismatch, 'Historical hashes changed')
result = dict(status='PASS' if not errors else 'FAIL', errors=errors, schema_valid=not schema_errors,
    unique_fields=len(new_fields), field_occurrences=sum(actual_occurrences.values()),
    physical_unit_status_counts=dict(status_counts), operational_kind_counts=dict(kind_counts),
    distinct_native_signal_occurrences=len(native_ids), new_physical_confirmations=0,
    research_snapshots=len(research_records), local_technical_snapshots=4,
    protected_files=len(before), protected_changes=changed, historical_hashes=len(historical), historical_mismatch=historical_mismatch,
    parquet_values_read=False, original_artifacts_modified=False if not changed else None,
    runtime_activation=False, diagnosis_performed=False, isolation='OS_ISOLATION_NOT_VERIFIED')
with (OUT / 'validation_and_preservation.json').open('x', encoding='utf-8') as f:
    json.dump(result, f, ensure_ascii=False, indent=2)
    f.write('\n')
print(json.dumps(result, ensure_ascii=False, indent=2))
if errors:
    raise SystemExit(1)
paths = sorted(p for p in OUT.rglob('*') if p.is_file() and p.name != 'artifact_inventory.json' and '__pycache__' not in p.parts)
inventory = dict(generated_utc=datetime.now(timezone.utc).isoformat(), base='workspace root',
    excluded=['artifact_inventory.json itself', '__pycache__'],
    files=[dict(path=p.relative_to(ROOT).as_posix(), sha256=sha(p), bytes=p.stat().st_size) for p in paths])
with (OUT / 'artifact_inventory.json').open('x', encoding='utf-8') as f:
    json.dump(inventory, f, ensure_ascii=False, indent=2)
    f.write('\n')
for rec in load(OUT / 'artifact_inventory.json')['files']:
    if sha(ROOT / rec['path']) != rec['sha256']:
        raise SystemExit('Final artifact hash mismatch: ' + rec['path'])
print('Final artifact inventory: PASS (' + str(len(paths)) + ' files)')
