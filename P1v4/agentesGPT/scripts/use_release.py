"""Activa las políticas de release B1/P1 de un modelo copiándolas a config/. Sin consumo de cuota."""
import shutil
import sys
from pathlib import Path

root = Path(__file__).resolve().parents[1]
tag = sys.argv[1] if len(sys.argv) == 2 else ""
if tag not in ("terra", "luna"):
    raise SystemExit("uso: use_release.py terra|luna")
for name in ("codex-release", "codex-release-p1"):
    shutil.copyfile(root / "config" / "release" / ("%s.%s.json" % (name, tag)), root / "config" / (name + ".json"))
print("políticas activas:", tag)
