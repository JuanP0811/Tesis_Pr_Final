"""Inventario SHA-256 antes/despues; solo escribe evidencia dentro de scripts/."""
import difflib
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
SUFFIX = "_task2" if "--task2" in sys.argv else ""
EVIDENCE = ROOT / "scripts" / "tests" / f"scope_before{SUFFIX}.json"


def inventory():
    return {p.relative_to(ROOT).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in ROOT.rglob("*") if p.is_file()
            and not p.is_relative_to(ROOT / "scripts")}


if __name__ == "__main__":
    if sys.argv[1] == "before":
        EVIDENCE.write_text(json.dumps({"outside": inventory(), "verifier":
            (ROOT / "scripts/verificar_limpieza.py").read_text(encoding="utf-8")},
            indent=2), encoding="utf-8")
        print("Inventario inicial guardado dentro de scripts/.")
    elif sys.argv[1] == "after":
        before = json.loads(EVIDENCE.read_text(encoding="utf-8"))
        after = inventory()
        changed = [p for p in sorted(before["outside"].keys() | after.keys())
                   if before["outside"].get(p) != after.get(p)]
        result = {"outside_files_before": len(before["outside"]),
                  "outside_files_after": len(after), "outside_changes": changed,
                  "scripts_files": sorted(p.relative_to(ROOT).as_posix()
                                          for p in (ROOT / "scripts").rglob("*") if p.is_file())}
        (ROOT / f"scripts/tests/scope_after{SUFFIX}.json").write_text(
            json.dumps(result, indent=2), encoding="utf-8")
        diff = "".join(difflib.unified_diff(before["verifier"].splitlines(True),
            (ROOT / "scripts/verificar_limpieza.py").read_text(encoding="utf-8").splitlines(True),
            fromfile="antes/scripts/verificar_limpieza.py", tofile="despues/scripts/verificar_limpieza.py"))
        (ROOT / f"scripts/tests/verificar_limpieza{SUFFIX}.diff").write_text(diff, encoding="utf-8")
        print(json.dumps(result, indent=2))
        raise SystemExit(bool(changed))
