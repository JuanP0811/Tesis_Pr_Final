"""Registro privado de comandos kubectl ejecutados (auditoria / restauracion manual).

Se escribe en append + fsync en `<registro_privado>.comandos.log`, NUNCA en
la carpeta de casos ni en `agentes/`.
"""
from __future__ import annotations

import json
import os
import time


class CommandLog:
    def __init__(self, path: str):
        self.path = path
        os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)

    def record(self, argv: list, returncode: int) -> None:
        entry = {
            "ts_utc": _now_iso(),
            "argv": argv,
            "returncode": returncode,
        }
        line = json.dumps(entry, ensure_ascii=False)
        with open(self.path, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
            fh.flush()
            os.fsync(fh.fileno())


def _now_iso() -> str:
    import datetime

    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
