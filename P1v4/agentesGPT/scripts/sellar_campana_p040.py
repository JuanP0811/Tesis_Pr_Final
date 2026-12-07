"""Sella la campaña p1-0.4.0: preregistro, configuración, lock y plan de cada repetición, más el congelamiento del
código. Mismo formato que scripts/freeze.py, así que se verifica con `freeze.py verify`. Sin modelo.
uso: python -B scripts/sellar_campana_p040.py
"""

from datetime import datetime
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from freeze import AGGREGATE_METHOD, aggregate, sha  # noqa: E402

OUT = "CONGELAMIENTO_p1-0.4.0-campana.json"
FILES = ["CONGELAMIENTO_p1-0.4.0.json", "docs/PREREGISTRO_P040.md"] + [
    "campaign_p040_holdout_%s/%s" % (rep, name) for rep in ("r1", "r2")
    for name in ("config.json", "cases.lock.json", "plan.json")]


def main():
    target = ROOT / OUT
    if target.exists():
        raise SystemExit("ya existe: %s" % OUT)
    files = {name: sha(ROOT / name) for name in sorted(FILES)}
    value = {"frozen_at": datetime.now().astimezone().isoformat(timespec="seconds"), "architecture": "p1-0.4.0",
             "campaign": "holdout RCAEval case-0013..0036 x 2 repeticiones", "preregistro": "docs/PREREGISTRO_P040.md",
             "aggregate_method": AGGREGATE_METHOD, "aggregate_sha256": aggregate(files), "files": files}
    target.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(OUT, value["aggregate_sha256"], len(files), "archivos")


if __name__ == "__main__":
    main()
