"""Copiado como rca_exporter.py en una carpeta temporal por la suite."""
import json
import sys
from pathlib import Path

if "--help" in sys.argv:
    print("usage: rca_exporter --case-id --t-inject --output-dir")
else:
    args = sys.argv[1:]
    case = args[args.index("--case-id") + 1]
    output = Path(args[args.index("--output-dir") + 1]) / case
    output.mkdir(parents=True, exist_ok=True)
    (output / "manifest.json").write_text("{}", encoding="utf-8")
    (output / "metrics.json").write_text(json.dumps({"services": {
        svc: {"PRE": {"cpu": [10] * 3, "mem": [10] * 3}}
        for svc in ("checkoutservice", "currencyservice", "productcatalogservice")},
        "log_volume": {svc: {ph: {"lines": 1, "exacto": True} for ph in ("PRE", "POST")}
                       for svc in ("checkoutservice", "currencyservice", "productcatalogservice")}}), encoding="utf-8")
    with (Path(__file__).parent / "exports.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"argv": args, "cwd": str(Path.cwd())}) + "\n")
