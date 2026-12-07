"""Capture only the relevant maintainer unit clarification, not campaign metadata."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import urllib.request

out = Path(__file__).resolve().parent
url = 'https://api.github.com/repos/phamquiluan/RCAEval/issues/comments/5870300859'
req = urllib.request.Request(url, headers={'User-Agent': 'RE2-OB-unit-provenance-audit/1.0'})
with urllib.request.urlopen(req, timeout=90) as r:
    data = r.read()
p = out / 'sources/rcaeval_latency_clarification.txt'
with p.open('xb') as f:
    f.write(data)
index_path = out / 'source_index.json'
index = json.loads(index_path.read_text(encoding='utf-8'))
index['sources'].append(dict(id='rcaeval_latency_clarification', url=url, path=p.relative_to(out).as_posix(),
    sha256=hashlib.sha256(data).hexdigest(), bytes=len(data), status='retrieved',
    retrieved_utc=datetime.now(timezone.utc).isoformat(), scope='RE2-TT only; not an RE2-OB confirmation'))
index_path.write_text(json.dumps(index, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
body = json.loads(data)['body']
with (out / 'latency_clarification_readable.txt').open('x', encoding='utf-8') as f:
    f.write(body)
print('Saved targeted unit clarification.')
