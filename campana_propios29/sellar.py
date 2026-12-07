"""Escribe el anexo de congelamiento de la campaña en los 29 casos propios, uno por versión."""
import hashlib, json
from datetime import datetime
from pathlib import Path
TESIS = Path(__file__).resolve().parents[1]
AGG = lambda f: hashlib.sha256(json.dumps(f, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")).hexdigest()
sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
for repo, arch, key in (("agentes_v2_luna", "p1-0.3.2", "p032"), ("P1v4", "p1-0.4.0", "p040")):
    root = TESIS / repo / "agentesGPT"
    prior = {}
    for name in ("CONGELAMIENTO_%s.json" % arch, "CONGELAMIENTO_%s-campana.json" % arch):
        prior.update(json.loads((root / name).read_text(encoding="utf-8"))["files"])
    changed = sorted(p for p, h in prior.items() if sha(root / p) != h)
    extra = ["docs/PREREGISTRO_PROPIOS29.md", "../../campana_propios29/lanzar.py"]
    extra += ["campaign_%s_propios29_r%d/%s" % (key, r, n) for r in (1, 2) for n in ("config.json", "cases.lock.json", "plan.json")]
    files = {p: sha(root / p) for p in changed + extra}
    value = {"frozen_at": datetime.now().astimezone().isoformat(timespec="seconds"), "architecture": arch,
             "preregistration": "docs/PREREGISTRO_PROPIOS29.md", "changed_from_previous": changed,
             "previous_files_otherwise_unchanged": True, "aggregate_sha256": AGG(files), "files": files}
    out = root / ("CONGELAMIENTO_%s-propios29.json" % arch)
    with out.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, indent=1, ensure_ascii=False)
    print(arch, value["aggregate_sha256"], "cambiados:", changed)
