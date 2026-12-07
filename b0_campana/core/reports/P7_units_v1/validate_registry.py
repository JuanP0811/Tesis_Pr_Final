"""Independent coverage/evidence validation; no telemetry value reads."""
from collections import Counter
import csv
import hashlib
import json
from pathlib import Path

from jsonschema import Draft202012Validator

OUT = Path(__file__).resolve().parent
ROOT = OUT.parents[2]


def load(path):
    return json.loads(path.read_text(encoding='utf-8'))


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


errors = []
registry = load(OUT / 'units_registry.v1.json')
schema = load(OUT / 'units_registry.v1.schema.json')
Draft202012Validator.check_schema(schema)
for error in Draft202012Validator(schema).iter_errors(registry):
    errors.append(f'schema:{error.json_path}:{error.message}')

sources = {s['id']: s for s in load(OUT / 'source_index.json')['sources']}
evidence = load(OUT / 'evidence.json')['evidence']
for key, e in evidence.items():
    if e['source_id'] not in sources:
        errors.append(f'Unknown evidence source:{key}')
    p = OUT / e['snapshot']
    if sha(p) != e['snapshot_sha256']:
        errors.append(f'Evidence snapshot hash:{key}')
    start, end = e['lines']
    actual = '\n'.join(p.read_text(encoding='utf-8').splitlines()[start - 1:end])
    if actual != e['excerpt']:
        errors.append(f'Evidence excerpt:{key}')

for key, s in sources.items():
    if sha(OUT / s['path']) != s['sha256']:
        errors.append(f'Source hash:{key}')
    if 'local_path' in s:
        expected = s.get('full_source_sha256', s['sha256'])
        if sha(ROOT / s['local_path']) != expected:
            errors.append(f'Local source drift:{key}')

expected = Counter()
declarations = {}
public = load(ROOT / 'b0_baseline/reports/P7_1_A_real_publication_summary.json')
expected_manifests = {(ROOT / b['bundle_path'] / 'run_manifest.json').relative_to(ROOT).as_posix() for b in public['bundles']}
if expected_manifests != {r['path'] for r in registry['manifest_references']}:
    errors.append('Public manifest coverage')
for r in registry['manifest_references']:
    p = ROOT / r['path']
    if sha(p) != r['sha256']:
        errors.append(f'Manifest hash:{r["path"]}')
    for source in load(p)['sources']:
        if source['availability']['status'] != 'available':
            continue
        units = {u['field']: u for u in source['units']}
        for col in source['schema_columns']:
            if col['logical_type'] not in ('int64', 'float64') and (source['source'], col['name']) != ('traces', 'time'):
                continue
            key = (source['source'], col['name'], r['path'], source['alias'])
            expected[key] += 1
            declarations[key] = (units.get(col['name'], {}).get('unit', 'unknown'), col['logical_type'],
                                 units.get(col['name'], {}).get('status', 'missing_declaration'))

actual = Counter()
ids = set()
for f in registry['fields']:
    if f['id'] in ids or f['id'] != f'{f["source"]}.{f["field"]}':
        errors.append(f'Duplicate or invalid field id:{f["id"]}')
    ids.add(f['id'])
    if not set(f['evidence_ids']) <= set(evidence):
        errors.append(f'Missing evidence ref:{f["id"]}')
    if f['status'] == 'confirmed' and (f['id'] != 'metrics.time' or f['verified_unit'] != 's' or not {'E01', 'E02'} <= set(f['evidence_ids'])):
        errors.append(f'Unsupported confirmation:{f["id"]}')
    for a in f['observed_in']:
        key = (f['source'], f['field'], a['manifest'], a['source_alias'])
        actual[key] += 1
        if declarations.get(key) != (a['contract_unit'], a['logical_type'], a['contract_status']):
            errors.append(f'Descriptor declaration mismatch:{f["id"]}')
if actual != expected:
    errors.append('Field occurrence coverage mismatch')

with (OUT / 'units_registry.v1.csv').open(encoding='utf-8-sig', newline='') as f:
    rows = list(csv.DictReader(f))
if {f'{r["source"]}.{r["field"]}' for r in rows} != ids or len(rows) != len(ids):
    errors.append('CSV field coverage')
for row in rows:
    f = next(f for f in registry['fields'] if f['id'] == f'{row["source"]}.{row["field"]}')
    if (row['status'], row['verified_unit'], row['proposed_unit']) != (f['status'], f['verified_unit'], f['proposed_unit'] or ''):
        errors.append(f'CSV interpretation mismatch:{f["id"]}')

result = dict(status='PASS' if not errors else 'FAIL', errors=errors,
    schema_valid=not any(e.startswith('schema:') for e in errors), unique_fields=len(ids),
    expected_field_occurrences=sum(expected.values()), registry_field_occurrences=sum(actual.values()),
    evidence_excerpts=len(evidence), source_snapshots=len(sources),
    unknowns_promoted_to_physical_units=False, transformations_executed=False,
    validation_scope='JSON Schema, exact descriptor coverage, evidence excerpts/hashes, CSV consistency, local source drift')
with (OUT / 'registry_validation.json').open('x', encoding='utf-8') as f:
    json.dump(result, f, ensure_ascii=False, indent=2)
    f.write('\n')
print(json.dumps(result, indent=2))
if errors:
    raise SystemExit(1)
