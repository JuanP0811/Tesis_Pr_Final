"""Subprocess boundary; children never inherit credentials."""
import hashlib
import os
from pathlib import Path
import subprocess
from types import SimpleNamespace

from .profile import PIPELINE_PROFILE as P

ROOT = Path(__file__).resolve().parents[2]


def environment():
    env = {key: os.environ[key] for key in ("PATH", "SYSTEMROOT") if key in os.environ}
    env.update(PYTHONHASHSEED="0", PYTHONDONTWRITEBYTECODE="1")
    return env


def run_command(args, cwd, env):
    return subprocess.run(args, cwd=cwd, env=env, capture_output=True,
                          text=True, timeout=P["timeout_seconds"])


def command(name, work=None, cases=None, mode=None, selected=None, root=None):
    root = Path(root or ROOT)
    package = P["packages"][name]
    cwd = root / Path(package).parent
    args = [str(root / P["interpreter"]), "-B", "-m", Path(package).name]
    if name == "drive":
        args += ["run", "--mode", mode, "--cases-root", str(cases), "--work-root", str(work)]
        if mode == "campaign":
            args += ["--freeze", "../FREEZE.json"]
        if selected is not None:
            args += ["--cases", selected]
    else:
        args += ["batch", "--run-dir", str(work)]
        if name == "mm":
            args += ["--cases-dir", str(cases)]
        args += ["--out-dir", str(work / P["outputs"][name])]
    return args, cwd


def normalized(args, work, cases, root=None):
    anchors = [(Path(work), "<WORK>"), (Path(cases), "<CASES>"), (Path(root or ROOT), "<ROOT>")]
    result = []
    for index, arg in enumerate(args):
        value = str(arg)
        # The executable module is an implementation detail, not a B0 product.
        # Keep a reversible module marker in pipeline-owned records.
        if index == 3 and args[2] == "-m" and value == Path(P["packages"]["mm"]).name:
            result.append("<MODULE:mm>")
            continue
        for anchor, marker in anchors:
            try:
                relative = Path(value).relative_to(anchor)
            except ValueError:
                continue
            value = marker + ("/" + relative.as_posix() if relative.parts else "")
            break
        result.append(value)
    return result


def drive(work, cases, mode, selected, invoke):
    args, cwd = command("drive", work, cases, mode, selected)
    return invoke(args, cwd, environment())


def mm(work, cases, mode, selected, invoke):
    args, cwd = command("mm", work, cases, mode, selected)
    return invoke(args, cwd, environment())


def execute(name, work, cases, mode, selected, invoke):
    args, cwd = command(name, work, cases, mode, selected)
    try:
        result = {"drive": drive, "mm": mm}[name](
            work, cases, mode, selected, invoke)
        code, stdout, stderr = result.returncode, result.stdout or "", result.stderr or ""
    except (OSError, subprocess.TimeoutExpired) as error:
        code, stdout, stderr = 2, "", type(error).__name__
    return {"name": name, "args": normalized(args, work, cases),
            "cwd": "<ROOT>/" + cwd.relative_to(ROOT).as_posix(), "exit_code": code,
            "stdout_sha256": hashlib.sha256(stdout.encode("utf-8")).hexdigest(),
            "stderr_sha256": hashlib.sha256(stderr.encode("utf-8")).hexdigest()}


def verify_base(root, invoke=run_command):
    root = Path(root)
    args = [str(root / P["interpreter"]), "-B", "-m", "b0_drive",
            "freeze", "verify", "--freeze", "../FREEZE.json"]
    try:
        return invoke(args, root / "drive", environment())
    except (OSError, subprocess.TimeoutExpired):
        return SimpleNamespace(returncode=2, stdout="{}", stderr="")
