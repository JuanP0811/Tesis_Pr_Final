"""Capture public code/docs and only the four bundles named by neutral summary."""
from pathlib import Path
import hashlib
import json


def digest(p):
    h=hashlib.sha256()
    with p.open('rb') as f:
        for b in iter(lambda:f.read(1024*1024),b''):h.update(b)
    return h.hexdigest()


def main():
    base=Path(__file__).resolve().parents[1];root=base.parent
    out=base/'reports/P7_1_B';out.mkdir(exist_ok=True)
    target=out/'baseline.json'
    if target.exists():raise FileExistsError('Preserve P7.1-B baseline')
    summary=json.loads((base/'reports/P7_1_A_real_publication_summary.json').read_text(encoding='utf-8'))
    roots=[];protected={};source_before=[]
    for entry in summary['bundles']:
        p=(root/entry['bundle_path']).resolve()
        if not p.is_relative_to((base/'bundles').resolve()):raise ValueError('Not a neutral bundle')
        roots.append(str(p.relative_to(root)))
        manifest=p/'run_manifest.json'
        protected[str(manifest.relative_to(root))]=digest(manifest)
        doc=json.loads(manifest.read_text(encoding='utf-8'))
        for s in doc['sources']:
            if s['relative_path'] is not None:
                data=p/s['relative_path'];actual=digest(data)
                if actual!=s['sha256']:raise ValueError('Bundle hash mismatch')
                protected[str(data.relative_to(root))]=actual
    for folder in [base/'design',base/'schemas',base/'reports']:
        for p in folder.iterdir():
            if p.is_file():protected[str(p.relative_to(root))]=digest(p)
    protected['evidence-package.schema.json']=digest(root/'evidence-package.schema.json')
    for p in [base/'src/rca_b0/ingestion.py',base/'src/rca_b0/cli.py',base/'README.md']:
        copy=out/'source_snapshots'/p.relative_to(base)
        copy.parent.mkdir(parents=True,exist_ok=True)
        with copy.open('xb') as f:f.write(p.read_bytes())
        source_before.append(dict(file=str(p.relative_to(root)),sha256=digest(p),snapshot=str(copy.relative_to(root))))
    with target.open('x',encoding='utf-8') as f:json.dump(dict(bundle_roots=roots,protected_hashes=protected,source_before=source_before),f,indent=2)
    print(json.dumps(dict(neutral_bundles=len(roots),protected_files=len(protected),baseline=str(target.relative_to(root))),indent=2))


if __name__=='__main__':main()
