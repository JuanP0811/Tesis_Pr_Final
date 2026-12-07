"""Evidence-only unit audit. Never imports upstream code or reads case labels.

Run from the workspace root: .../python.exe b0_baseline/tools/audit_units_v1.py capture
The versioned output is create-only. verify checks the pre-capture inventory.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import urllib.request

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'b0_baseline/reports/P7_units_v1'
COMMIT = '2fca61b9730a69c21ef72411844735634dbb010f'


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def dump(path, data):
    with path.open('x', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=2, allow_nan=False)
        f.write('\n')


def fetch(url):
    req = urllib.request.Request(url, headers={'User-Agent': 'RE2-OB-unit-provenance-audit/1.0'})
    with urllib.request.urlopen(req, timeout=90) as r:
        return r.read(), r.geturl()


def inventory():
    # Hash bytes only. No table/catalog deserialization, no evaluator_private access.
    paths = set()
    for folder in ('src', 'schemas', 'bundles', 'design', 'reports', 'tools'):
        for p in (ROOT / 'b0_baseline' / folder).rglob('*'):
            if p.is_file() and OUT not in p.parents and '__pycache__' not in p.parts:
                paths.add(p)
    for name in ('evidence-package.schema.json', 'B0_P7_1_B_revision.zip'):
        p = ROOT / name
        if p.is_file():
            paths.add(p)
    return {p.relative_to(ROOT).as_posix(): sha(p) for p in sorted(paths)}


def capture():
    OUT.mkdir(exist_ok=False)
    (OUT / 'sources').mkdir()
    dump(OUT / 'protected_before.json', inventory())
    raw = f'https://raw.githubusercontent.com/phamquiluan/RCAEval/{COMMIT}/'
    sources = {
        'rcaeval_readme': raw + 'README.md',
        'rcaeval_readers': raw + 'RCAEval/utility/__init__.py',
        'rcaeval_preprocessing': raw + 'RCAEval/io/time_series.py',
        'rcaeval_tracerca': raw + 'RCAEval/e2e/tracerca.py',
        'rcaeval_tree': f'https://api.github.com/repos/phamquiluan/RCAEval/git/trees/{COMMIT}?recursive=1',
        'prometheus_api': 'https://raw.githubusercontent.com/prometheus/prometheus/v2.48.0/docs/querying/api.md',
        'cadvisor_metrics': 'https://raw.githubusercontent.com/google/cadvisor/v0.47.2/docs/storage/prometheus.md',
        'istio_metrics': 'https://raw.githubusercontent.com/istio/istio.io/release-1.20/content/en/docs/reference/config/metrics/index.md',
        'jaeger_json_model': 'https://raw.githubusercontent.com/jaegertracing/jaeger/v1.50.0/model/json/model.go',
        'jaeger_es_conversion': 'https://raw.githubusercontent.com/jaegertracing/jaeger/v1.50.0/plugin/storage/es/spanstore/dbmodel/from_domain.go',
        'jaeger_time': 'https://raw.githubusercontent.com/jaegertracing/jaeger/v1.50.0/model/converter.go',
        'paper': 'https://arxiv.org/html/2412.17015v4',
    }
    # Use only the repository revision, not its case-file listing/card metadata.
    hf_info = json.loads(fetch('https://huggingface.co/api/datasets/phamquiluan/RCAEval?fields[]=sha')[0])
    hf_sha = hf_info['sha']
    sources['hf_card'] = f'https://huggingface.co/datasets/phamquiluan/RCAEval/raw/{hf_sha}/README.md'

    def one(item):
        key, url = item
        try:
            data, final = fetch(url)
            path = OUT / 'sources' / (key + '.txt')
            path.write_bytes(data)
            return dict(id=key, url=url, resolved_url=final, path=path.relative_to(OUT).as_posix(),
                        sha256=sha(path), bytes=len(data), retrieved_utc=datetime.now(timezone.utc).isoformat(), status='retrieved')
        except Exception as e:
            return dict(id=key, url=url, status='failed', error=str(e))

    with ThreadPoolExecutor(max_workers=5) as pool:
        records = list(pool.map(one, sources.items()))
    # Local technical source snapshots contain code only, never case metadata.
    for key, rel in {
        'local_neutralization': 'b0_baseline/tools/bundle_support.py',
        'local_adapter': 'b0_baseline/src/rca_b0/adapters/tabular_offline.py',
        'local_ingestion': 'b0_baseline/src/rca_b0/ingestion.py',
        'local_download': 'descargar_metricas.py',
    }.items():
        p = ROOT / rel
        data = p.read_bytes()
        dest = OUT / 'sources' / (key + '.txt')
        dest.write_bytes(data)
        records.append(dict(id=key, local_path=rel, path=dest.relative_to(OUT).as_posix(), sha256=sha(dest),
                            bytes=len(data), status='retrieved'))
    dump(OUT / 'source_index.json', dict(rcaeval_commit=COMMIT, hf_revision=hf_sha, sources=records,
         qualification='Upstream tags are reference versions; deployment versions are not established.'))
    for rec in records:
        print(rec['id'], rec['status'], rec.get('bytes', rec.get('error')))
    tree_file = OUT / 'sources/rcaeval_tree.txt'
    if tree_file.exists():
        tree = json.loads(tree_file.read_text(encoding='utf-8'))
        candidates = [x['path'] for x in tree['tree'] if x['type'] == 'blob' and
                      any(t in x['path'].lower() for t in ('collect', 'convert', 'prom', 'grafana', 'dataset', 'readme', 'data'))]
        dump(OUT / 'repository_candidates.json', dict(truncated=tree.get('truncated'), candidates=candidates))
        print('Repository candidates:', len(candidates))


def verify():
    before = json.loads((OUT / 'protected_before.json').read_text(encoding='utf-8'))
    changed = [rel for rel, digest in before.items() if not (ROOT / rel).is_file() or sha(ROOT / rel) != digest]
    old = json.loads((ROOT / 'b0_baseline/reports/P7_1_B/baseline.json').read_text(encoding='utf-8'))['protected_hashes']
    historical_mismatch = [rel for rel, digest in old.items() if sha(ROOT / rel) != digest]
    sources = json.loads((OUT / 'source_index.json').read_text(encoding='utf-8'))['sources']
    source_errors = [r['id'] for r in sources if r['status'] != 'retrieved' or sha(OUT / r['path']) != r['sha256']]
    result = dict(protected_files=len(before), changed=changed, historical_protected_files=len(old),
                  historical_mismatch=historical_mismatch, source_errors=source_errors,
                  isolation='OS_ISOLATION_NOT_VERIFIED', diagnosis_performed=False)
    dump(OUT / 'verification.json', result)
    print(json.dumps(result, indent=2))
    if changed or historical_mismatch or source_errors:
        raise SystemExit(1)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['capture', 'verify'])
    args = parser.parse_args()
    (capture if args.action == 'capture' else verify)()
