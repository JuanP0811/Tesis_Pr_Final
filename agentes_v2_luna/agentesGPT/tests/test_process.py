"""Comprobaciones locales del supervisor, sin modelos ni otros casos de datos."""

import sys
import time

import pytest

from rca_gpt.process import run_process


def test_windows_job_starts_and_captures_local_process(workspace):
    result = run_process([sys.executable, "-I", "-B", "-c",
                          "import sys; print('LOCAL_PROCESS_OK'); print('LOCAL_STDERR_OK', file=sys.stderr)"],
                         cwd=workspace, timeout_seconds=10,
                         stdout_path=workspace / "stdout.log", stderr_path=workspace / "stderr.log")
    assert result.returncode == 0
    assert result.job_closed is True
    assert result.stdout.strip() == "LOCAL_PROCESS_OK"
    assert (workspace / "stderr.log").read_text(encoding="utf-8").strip() == "LOCAL_STDERR_OK"


def test_timeout_terminates_descendant_process(workspace):
    import pywintypes
    import win32api
    import win32con
    import win32process

    script = ("import subprocess,sys,time; "
              "child=subprocess.Popen([sys.executable,'-I','-B','-c','import time; time.sleep(60)']); "
              "print(child.pid,flush=True); time.sleep(60)")
    with pytest.raises(TimeoutError):
        run_process([sys.executable, "-I", "-B", "-c", script], cwd=workspace,
                    timeout_seconds=2, stdout_path=workspace / "timeout.stdout",
                    stderr_path=workspace / "timeout.stderr")
    child_pid = int((workspace / "timeout.stdout").read_text(encoding="utf-8").strip())
    try:
        handle = win32api.OpenProcess(0x1000, False, child_pid)
    except pywintypes.error as error:
        assert error.winerror in (87, 1168)
    else:
        try:
            assert win32process.GetExitCodeProcess(handle) != win32con.STILL_ACTIVE
        finally:
            handle.Close()
