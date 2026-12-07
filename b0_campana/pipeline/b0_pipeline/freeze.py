"""Execution-independent freeze, including base verification."""
import ast
import hashlib
import importlib
import json
from pathlib import Path
import sys

from .official import read_json, write_new
from .profile import PIPELINE_PROFILE as P
from .steps import ROOT, run_command, verify_base


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def metadata(root=ROOT):
    versions = {}
    profiles = {}
    for name, relative in P["packages"].items():
        package = Path(root) / relative
        init = package / "__init__.py"
        versions[name] = None
        if init.is_file():
            tree = ast.parse(init.read_text(encoding="utf-8"))
            for node in tree.body:
                if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "__version__" for t in node.targets):
                    versions[name] = ast.literal_eval(node.value)
        if name in P["profile_modules"]:
            # Import only code, from the selected tree (including fixture copies).
            prefix = package.name
            saved = {k: v for k, v in sys.modules.items() if k == prefix or k.startswith(prefix + ".")}
            for key in saved:
                del sys.modules[key]
            sys.path.insert(0, str(package.parent))
            try:
                module = importlib.import_module(prefix + "." + P["profile_modules"][name])
                profiles[name] = module.profile_sha256()
            finally:
                sys.path.pop(0)
                for key in list(sys.modules):
                    if key == prefix or key.startswith(prefix + "."):
                        del sys.modules[key]
                sys.modules.update(saved)
    return versions, profiles


def snapshot(root=ROOT, run_command=run_command):
    root = Path(root)
    base = verify_base(root, run_command)
    try:
        status = json.loads(base.stdout)
    except (ValueError, TypeError):
        raise ValueError("BASE_FREEZE_FAILED") from None
    if base.returncode != 0 or status != {"status": "OK"}:
        raise ValueError("BASE_FREEZE_FAILED")
    paths = []
    for name in P["profile_modules"]:
        paths.extend((root / P["packages"][name]).rglob("*.py"))
    paths.extend(root / p for p in P["topologies"] + P["freeze_files"])
    _, profiles = metadata(root)
    return {"files": {p.relative_to(root).as_posix(): sha256(p) for p in sorted(paths)},
            "profile_sha256": profiles, "base_freeze_status": status}


def create(out, root=ROOT, run_command=run_command):
    if Path(out).exists():
        raise FileExistsError("OUTPUT_EXISTS")
    doc = snapshot(root, run_command)
    write_new(out, doc)
    return {"status": "OK"}


def verify(freeze, root=ROOT, run_command=run_command):
    expected = read_json(freeze)
    try:
        actual = snapshot(root, run_command)
    except (ValueError, OSError, ImportError, SyntaxError):
        return {"status": "MISMATCH", "differences": ["snapshot"]}
    differences = []
    def compare(left, right, prefix=""):
        if isinstance(left, dict) and isinstance(right, dict):
            for key in sorted(set(left) | set(right)):
                name = prefix + ("." if prefix else "") + key
                if key not in left or key not in right:
                    differences.append(name)
                else:
                    compare(left[key], right[key], name)
        elif left != right:
            differences.append(prefix)
    compare(expected, actual)
    return {"status": "MISMATCH", "differences": differences} if differences else {"status": "OK"}
