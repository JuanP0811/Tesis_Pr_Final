"""Supervisión Windows con límite de tiempo y cierre del árbol de procesos."""

from dataclasses import dataclass
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
import time

from .io import canonical


@dataclass(frozen=True)
class ProcessResult:
    returncode: int
    elapsed_seconds: float
    stdout: str
    job_closed: bool = False


def controlled_environment():
    # No transmitir GEMINI_API_KEY, OPENAI_API_KEY, CODEX_API_KEY, tokens,
    # PYTHONPATH, opciones Node, configuración T3 ni variables del experimento.
    allowed = {"systemroot", "windir", "systemdrive", "path", "pathext", "comspec",
               "userprofile", "homedrive", "homepath", "appdata", "localappdata",
               "temp", "tmp", "codex_home", "ssl_cert_file", "ssl_cert_dir",
               "codex_ca_certificate"}
    result = {key: value for key, value in os.environ.items() if key.lower() in allowed}
    result.update(PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1", NO_COLOR="1")
    return result


def run_process(argv, *, cwd, input_text="", timeout_seconds, stdout_path, stderr_path,
                on_stdout=None, max_output_bytes=20_000_000):
    """No usa shell, taskkill global ni búsquedas de procesos por nombre.

    El Job se cierra también ante errores del parser/eventos y KeyboardInterrupt.
    Los lectores están acotados para evitar consumo ilimitado de memoria/disco.
    Su cierre de descendientes se comprueba con procesos locales sin modelo.
    """
    if sys.platform != "win32":
        raise ValueError("Este lanzador requiere Windows y un sandbox MXC validado")
    if timeout_seconds <= 0:
        raise ValueError("Timeout inválido")
    if len(subprocess.list2cmdline(argv)) > 30_000:
        raise ValueError("Orden demasiado larga para Windows")
    import win32job

    env = controlled_environment()
    if Path(str(argv[0])).name.lower() == "codex.exe":
        # El host V8 debe proceder de la misma instalación que el CLI fijado,
        # no de otro standalone antiguo que aparezca antes en PATH.
        env["PATH"] = str(Path(str(argv[0])).resolve().parent) + os.pathsep + env.get("PATH", "")
    started = time.monotonic()
    # pywin32 312 exige un string para el nombre; vacío crea un Job sin nombre.
    job = win32job.CreateJobObject(None, "")
    limits = win32job.QueryInformationJobObject(job, win32job.JobObjectExtendedLimitInformation)
    limits["BasicLimitInformation"]["LimitFlags"] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    win32job.SetInformationJobObject(job, win32job.JobObjectExtendedLimitInformation, limits)
    process = None
    events = queue.Queue(maxsize=64)
    stopping = threading.Event()
    readers = []
    collected = []
    total_bytes = 0

    def enqueue(event):
        while not stopping.is_set():
            try:
                events.put(event, timeout=0.1)
                return
            except queue.Full:
                continue

    def reader(stream, channel):
        try:
            while True:
                # Una línea JSON de eventos no puede crecer indefinidamente.
                line = stream.readline(1_048_577)
                if not line:
                    break
                if len(line) > 1_048_576:
                    enqueue(("error", "Línea de salida excesiva"))
                    break
                enqueue((channel, line))
        except (OSError, ValueError):
            enqueue(("error", "Error al leer salida del proceso"))
        finally:
            enqueue((channel, None))

    try:
        host = Path(__file__).with_name("process_host.py")
        process = subprocess.Popen([sys.executable, "-I", "-B", str(host)], cwd=str(cwd),
                                   env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, shell=False,
                                   creationflags=subprocess.CREATE_NO_WINDOW)
        # process_host aún está bloqueado esperando su orden. Si esto falla,
        # no se escribe stdin y por tanto nunca se ejecuta el destino.
        win32job.AssignProcessToJobObject(job, int(process._handle))
        for channel, stream in (("stdout", process.stdout), ("stderr", process.stderr)):
            thread = threading.Thread(target=reader, args=(stream, channel), daemon=True)
            readers.append(thread)
            thread.start()
        request = {"argv": [str(x) for x in argv], "cwd": str(cwd), "env": env}
        process.stdin.write((canonical(request) + "\n" + input_text).encode("utf-8"))
        process.stdin.close()
        closed = set()
        with Path(stdout_path).open("xb") as stdout_file, Path(stderr_path).open("xb") as stderr_file:
            while len(closed) < 2:
                remaining = timeout_seconds - (time.monotonic() - started)
                if remaining <= 0:
                    raise TimeoutError("Tiempo del árbol de procesos agotado")
                try:
                    channel, data = events.get(timeout=min(0.2, remaining))
                except queue.Empty:
                    continue
                if channel == "error":
                    raise ValueError(data)
                if data is None:
                    closed.add(channel)
                    continue
                total_bytes += len(data)
                if total_bytes > max_output_bytes:
                    raise ValueError("Límite de salida del proceso agotado")
                target = stdout_file if channel == "stdout" else stderr_file
                target.write(data)
                target.flush()
                if channel == "stdout":
                    text = data.decode("utf-8", errors="strict")
                    collected.append(text)
                    if on_stdout is not None:
                        on_stdout(text)
            remaining = timeout_seconds - (time.monotonic() - started)
            if remaining <= 0:
                raise TimeoutError("Tiempo del árbol de procesos agotado")
            code = process.wait(timeout=remaining)
        # El resultado solo llega al llamador después del finally que cierra
        # el Job; cualquier excepción en ese cierre impide el retorno.
        return ProcessResult(code, time.monotonic() - started, "".join(collected), job_closed=True)
    finally:
        # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE termina los descendientes que sigan
        # vivos aun si el proceso principal ya salió o hubo una excepción.
        stopping.set()
        job.Close()
        if process is not None:
            if process.poll() is None:
                process.kill()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
            for thread in readers:
                thread.join(timeout=2)
            for stream in (process.stdin, process.stdout, process.stderr):
                if stream is not None:
                    stream.close()
