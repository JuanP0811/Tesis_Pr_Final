"""Supplement official technical documentation; no dataset/case reads."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
from html.parser import HTMLParser
import json
from pathlib import Path
import urllib.request

OUT = Path(__file__).resolve().parent
index_path = OUT / 'source_index.json'
index = json.loads(index_path.read_text(encoding='utf-8'))


def get(item):
    key, url = item
    req = urllib.request.Request(url, headers={'User-Agent': 'RE2-OB-unit-provenance-audit/1.0'})
    with urllib.request.urlopen(req, timeout=90) as r:
        data = r.read()
        final = r.geturl()
    p = OUT / 'sources' / (key + '.txt')
    with p.open('xb') as f:
        f.write(data)
    return dict(id=key, url=url, resolved_url=final, path=p.relative_to(OUT).as_posix(),
                bytes=len(data), sha256=hashlib.sha256(data).hexdigest(),
                retrieved_utc=datetime.now(timezone.utc).isoformat(), status='retrieved')


commit = index['rcaeval_commit']
urls = {
    'jaeger_time': 'https://raw.githubusercontent.com/jaegertracing/jaeger/v1.50.0/model/time.go',
    'rcaeval_legacy_readme': f'https://raw.githubusercontent.com/phamquiluan/RCAEval/{commit}/legacy/README-ASE.md',
    'rcaeval_issue_80': 'https://api.github.com/repos/phamquiluan/RCAEval/issues/80',
    'rcaeval_unit_issues': 'https://api.github.com/search/issues?q=repo%3Aphamquiluan%2FRCAEval+units',
    'rcaeval_collection_issues': 'https://api.github.com/search/issues?q=repo%3Aphamquiluan%2FRCAEval+collection',
}
with ThreadPoolExecutor(max_workers=4) as pool:
    additions = list(pool.map(get, urls.items()))
failed = [r for r in index['sources'] if r['status'] == 'failed']
index['failed_attempts'] = failed
index['sources'] = [r for r in index['sources'] if r['status'] != 'failed'] + additions
index_path.write_text(json.dumps(index, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


class Text(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, data):
        data = ' '.join(data.split())
        if data:
            self.parts.append(data)


parser = Text()
parser.feed((OUT / 'sources/paper.txt').read_text(encoding='utf-8'))
with (OUT / 'paper_readable.txt').open('x', encoding='utf-8') as f:
    f.write('\n'.join(parser.parts) + '\n')
print('Supplemented sources:', len(additions))
