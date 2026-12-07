"""Look for technical collectors in relevant public repositories only."""
import json
from research_provenance import OUT, capture, dump

summary = json.loads((OUT / 'research_summary.json').read_text(encoding='utf-8'))
repos = {r['repo']: r for key, values in summary.items() if key.startswith('repositories_page') for r in values}
records, findings = [], {}
for name in ('baro', 'microservices-demo', 'sock-shop'):
    repo = 'phamquiluan/' + name
    rec, data = capture('related_tree_' + name,
        f'https://api.github.com/repos/{repo}/git/trees/{repos[repo]["branch"]}?recursive=1')
    records.append(rec)
    if data is None:
        print(name, rec['error'])
        continue
    paths = [x['path'] for x in data['tree'] if x['type'] == 'blob']
    # Only names, never fetch sample/experimental telemetry, labels, cases or outputs.
    candidates = [p for p in paths if any(word in p.lower() for word in
        ('collect', 'convert', 'prometheus', 'grafana', 'monitor', 'export', 'query', 'preprocess'))
        and not any(word in p.lower() for word in ('vendor/', 'node_modules/', 'package-lock', 'go.sum'))]
    findings[repo] = dict(commit=data['sha'], truncated=data.get('truncated'), candidates=candidates)
    print(repo, data['sha'], 'truncated=', data.get('truncated'))
    for path in candidates:
        print(' ', path)
dump(OUT / 'related_sources.json', records)
dump(OUT / 'related_findings.json', findings)
