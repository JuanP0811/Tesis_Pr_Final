"""Bounded public-source search; no case, telemetry or label downloads."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys
import urllib.request

OUT = Path(__file__).resolve().parent
ROOT = OUT.parents[2]
SOURCES = OUT / 'sources'
sys.stdout.reconfigure(encoding='utf-8')


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def dump(path, value):
    with path.open('x', encoding='utf-8') as f:
        json.dump(value, f, ensure_ascii=False, indent=2, allow_nan=False)
        f.write('\n')


def capture(key, url):
    path = SOURCES / (key + '.json')
    if path.is_file():
        data = path.read_bytes()
        return dict(id=key, url=url, path=path.relative_to(OUT).as_posix(), sha256=sha(path), bytes=len(data),
            status='retrieved', recovered_from_partial_attempt=True,
            snapshot_mtime_utc=datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat()), json.loads(data)
    req = urllib.request.Request(url, headers={'User-Agent': 'RE2-OB-provenance-followup/2.0'})
    try:
        with urllib.request.urlopen(req, timeout=90) as r:
            data = r.read()
            resolved = r.geturl()
        with path.open('xb') as f:
            f.write(data)
        return dict(id=key, url=url, resolved_url=resolved, path=path.relative_to(OUT).as_posix(),
            sha256=sha(path), bytes=len(data), retrieved_utc=datetime.now(timezone.utc).isoformat(), status='retrieved'), json.loads(data)
    except Exception as e:
        return dict(id=key, url=url, status='failed', error=str(e)), None


def main():
    SOURCES.mkdir(exist_ok=True)
    protected = {}
    for folder in ('src', 'schemas', 'bundles', 'design', 'reports', 'tools'):
        for p in (ROOT / 'b0_baseline' / folder).rglob('*'):
            if p.is_file() and OUT not in p.parents and '__pycache__' not in p.parts:
                protected[p.relative_to(ROOT).as_posix()] = sha(p)
    for name in ('evidence-package.schema.json', 'B0_P7_1_B_revision.zip'):
        p = ROOT / name
        if p.is_file():
            protected[name] = sha(p)
    if not (OUT / 'protected_before.json').exists():
        dump(OUT / 'protected_before.json', protected)
    records, summary = [], {}
    for page in (1, 2):
        rec, data = capture(f'author_repositories_page_{page}',
            f'https://api.github.com/users/phamquiluan/repos?per_page=100&page={page}')
        records.append(rec)
        if data is None:
            continue
        repos = [dict(repo=x['full_name'], branch=x['default_branch'], description=x['description'], fork=x['fork']) for x in data]
        summary[f'repositories_page_{page}'] = repos
        for r in repos:
            print(r['repo'], '|', r['description'])
        if len(data) < 100:
            break
    for branch in ('www25', 'ase24', 'fse26'):
        rec, data = capture('rcaeval_tree_' + branch,
            f'https://api.github.com/repos/phamquiluan/RCAEval/git/trees/{branch}?recursive=1')
        records.append(rec)
        if data is None:
            continue
        paths = [x['path'] for x in data['tree'] if x['type'] == 'blob']
        candidates = [p for p in paths if any(word in p.lower() for word in
            ('collect', 'convert', 'prometheus', 'grafana', 'monitor', 'export', 'query', 'preprocess'))]
        summary[branch] = dict(commit=data['sha'], truncated=data.get('truncated'), candidates=candidates, paths=paths)
        print(branch, data['sha'], 'truncated=', data.get('truncated'), 'candidates=', candidates)
    dump(OUT / 'research_sources.json', records)
    dump(OUT / 'research_summary.json', summary)
    print('Protected files:', len(protected))


if __name__ == '__main__':
    main()
