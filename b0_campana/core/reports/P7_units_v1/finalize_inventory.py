"""Seal this advisory audit with an artifact inventory after successful checks."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

out = Path(__file__).resolve().parent
root = out.parents[2]
validation = json.loads((out / 'registry_validation.json').read_text(encoding='utf-8'))
preservation = json.loads((out / 'verification.json').read_text(encoding='utf-8'))
if validation['status'] != 'PASS' or any(preservation[k] for k in ('changed', 'historical_mismatch', 'source_errors')):
    raise SystemExit('Cannot finalize an audit with failed checks')
target = out / 'artifact_inventory.json'
paths = sorted(p for p in out.rglob('*') if p.is_file() and p != target and '__pycache__' not in p.parts)
paths.append(root / 'b0_baseline/tools/audit_units_v1.py')
records = []
for path in paths:
    data = path.read_bytes()
    records.append(dict(path=path.relative_to(root).as_posix(), bytes=len(data), sha256=hashlib.sha256(data).hexdigest()))
with target.open('x', encoding='utf-8') as f:
    json.dump(dict(version='1.0.0', generated_utc=datetime.now(timezone.utc).isoformat(),
        path_base='workspace root', excludes=['artifact_inventory.json itself', '__pycache__'],
        files=records), f, ensure_ascii=False, indent=2)
    f.write('\n')
# Check what was written, so encoding/path mistakes do not pass silently.
restored = json.loads(target.read_text(encoding='utf-8'))
for rec in restored['files']:
    if hashlib.sha256((root / rec['path']).read_bytes()).hexdigest() != rec['sha256']:
        raise SystemExit('Artifact inventory verification failed: ' + rec['path'])
print(f'Final artifact inventory: PASS ({len(records)} files)')
