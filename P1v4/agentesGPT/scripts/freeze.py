"""Congelamiento con hashes: escribe o verifica un archivo CONGELAMIENTO_*.json. Sin modelo.

El hash agregado es el SHA-256 del JSON del mapa `files` con claves ordenadas, separadores compactos y
ensure_ascii=False, codificado en UTF-8 (AGGREGATE_METHOD). Las rutas son relativas a agentesGPT.

uso:
  python -B scripts/freeze.py write <salida.json> --architecture p1-0.3.2 --previous <anterior.json> [--note ...]
  python -B scripts/freeze.py verify <congelamiento.json>
"""

import argparse
from datetime import datetime
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
AGGREGATE_METHOD = "sha256(json.dumps(files, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode('utf-8'))"
PATTERNS = ("prompts/**/*.md", "schemas/*.json", "src/rca_gpt/*.py", "src/rca_gpt/p1/*.py", "scripts/*.py",
            "scripts/*.ps1", "scripts/*.sh", "config/*.json", "config/release/*.json", "config/archivo/*.json",
            "tests/*.py", "../agent_runtime/*.py", "../agent_runtime/tool_roles.json")
SINGLE = ("bootstrap.py", "bootstrap_p1.py", "pyproject.toml", "requirements.windows-py313.lock.txt",
          "docs/PREREGISTRO_ARREGLO_INFRA.md", "docs/AUDITORIA_PRECONGELAMIENTO.md", "local-validation/inspeccion-032.sh")
# p1-0.4.0: venv y análisis del piloto. PLAN_P040.md es bitácora viva y el preregistro F7 cita este congelamiento:
# ninguno de los dos entra aquí.
SINGLE_040 = ("requirements.venv-native.lock.txt", "analisis/piloto_p040.py",
              "analisis/datos/por_corrida_egt12_p032.csv")
EXTRA = ("../fixtures_rcaeval/case-%04d/offline_case.json" % i for i in range(1, 37))
INSPECTIONS = ("local-validation/p032-native/*/private/**/native-inspection/report.json",
               "local-validation/p040-native/*/private/**/native-inspection/report.json")


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def collect():
    paths = set()
    for pattern in PATTERNS + INSPECTIONS:
        paths.update(p for p in ROOT.glob(pattern) if p.is_file() and "__pycache__" not in p.parts)
    paths.update(ROOT / name for name in (*SINGLE, *EXTRA))
    paths.update(ROOT / name for name in SINGLE_040 if (ROOT / name).is_file())
    files = {}
    for path in sorted(paths, key=lambda p: p.resolve().as_posix()):
        rel = Path(*Path(path.resolve().relative_to(ROOT.parent.resolve())).parts)
        key = rel.relative_to("agentesGPT").as_posix() if rel.parts[0] == "agentesGPT" else "../" + rel.as_posix()
        files[key] = sha(path)
    return dict(sorted(files.items()))


def aggregate(files):
    return hashlib.sha256(json.dumps(files, sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=False).encode("utf-8")).hexdigest()


def write(out, architecture, previous, note):
    files = collect()
    old = json.loads((ROOT / previous).read_text(encoding="utf-8"))["files"] if previous else {}
    value = {"frozen_at": datetime.now().astimezone().isoformat(timespec="seconds"), "architecture": architecture,
             "dataset_variants": ["cluster", "rcaeval"], "baseline": "b1", "model": "gpt-6-luna", "reasoning": "high",
             "codex": "0.167.2", "previous_freeze": previous, "note": note,
             "changed_since_previous": sorted(k for k in files if k in old and old[k] != files[k]),
             "added_since_previous": sorted(k for k in files if k not in old),
             "removed_since_previous": sorted(k for k in old if k not in files),
             "aggregate_method": AGGREGATE_METHOD, "aggregate_sha256": aggregate(files), "files": files}
    target = ROOT / out
    if target.exists():
        raise SystemExit("ya existe: %s" % out)
    target.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(out, value["aggregate_sha256"], len(files), "archivos")


def verify(path):
    value = json.loads((ROOT / path).read_text(encoding="utf-8"))
    bad = [k for k, h in value["files"].items() if not (ROOT / k).is_file() or sha(ROOT / k) != h]
    ok = not bad and aggregate(value["files"]) == value["aggregate_sha256"]
    print("OK" if ok else "DISTINTO", len(value["files"]), "archivos", bad[:10])
    raise SystemExit(0 if ok else 1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    w = commands.add_parser("write")
    w.add_argument("out")
    w.add_argument("--architecture", required=True)
    w.add_argument("--previous")
    w.add_argument("--note", default="")
    v = commands.add_parser("verify")
    v.add_argument("path")
    args = parser.parse_args()
    write(args.out, args.architecture, args.previous, args.note) if args.command == "write" else verify(args.path)
