"""Medición del recorte de salidas de code_mode (p1-0.3.2, D8 de PREREGISTRO_ARREGLO_INFRA.md).

Codex recorta a ~10 000 tokens por defecto la salida de cada ejecución de functions.exec. El flujo de eventos
de `codex exec --json` no incluye esas salidas, así que se lanza sin `--ephemeral`. Al terminar, el controlador
copia a la carpeta privada de la corrida el registro de sesión que Codex guarda en CODEX_HOME/sessions y mide
cuántas ejecuciones se recortaron y cuántos tokens se omitieron. El agente no tiene acceso a ninguno de los dos.

La medición nunca hace fallar una corrida: si el registro no aparece, se anota como no encontrado.
"""

import json
import os
from pathlib import Path
import re
import shutil

from .io import sha256, write_new

ORIGINAL = re.compile(r"Warning: truncated output \(original token count: (\d+)\)")
OMITTED = re.compile(r"(\d+) tokens truncated")


def sessions_root():
    home = os.environ.get("CODEX_HOME")
    return Path(home) / "sessions" if home else Path.home() / ".codex" / "sessions"


def find_rollout(thread_id, root=None):
    if not isinstance(thread_id, str) or not re.fullmatch(r"[0-9a-fA-F-]{8,64}", thread_id):
        return None
    matches = sorted((root or sessions_root()).rglob("rollout-*%s.jsonl" % thread_id))
    return matches[0] if len(matches) == 1 else None


def truncation_metrics(path):
    executions = truncated = original = omitted = 0
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        try:
            payload = json.loads(line).get("payload") or {}
        except ValueError:
            continue
        if payload.get("type") != "custom_tool_call_output":
            continue
        executions += 1
        text = "".join(part.get("text", "") for part in payload.get("output") or [] if isinstance(part, dict))
        found = ORIGINAL.search(text)
        if found:
            truncated += 1
            original += int(found.group(1))
            omitted += sum(int(n) for n in OMITTED.findall(text))
    return {"exec_outputs": executions, "exec_outputs_truncated": truncated,
            "truncated_outputs_original_tokens": original, "tokens_omitted": omitted}


def record_session(stage, thread_id, *, root=None):
    """Copia el registro de sesión a `stage` y escribe las métricas de recorte. Devuelve las métricas."""
    stage = Path(stage)
    source = find_rollout(thread_id, root)
    if source is None:
        metrics = {"status": "not_found", "thread_id": thread_id}
    else:
        target = stage / "codex-session.jsonl"
        shutil.copyfile(source, target)
        metrics = {"status": "measured", "thread_id": thread_id, "session_sha256": sha256(target),
                   **truncation_metrics(target)}
    write_new(stage / "codex-session-metrics.json", metrics)
    return metrics
