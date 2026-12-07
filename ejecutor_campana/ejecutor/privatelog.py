"""Registro privado de verdad por caso (`--registro-privado <ruta.jsonl>`).

Una linea JSON por caso, append + fsync. NO se lee nunca el directorio
donde se guarda desde este modulo (solo se abre el propio archivo, en
modo append); eso es intencional: el programa no debe depender de poder
listar esa carpeta.
"""
from __future__ import annotations

import json
import os


class PrivateTruthLog:
    def __init__(self, path: str):
        self.path = path
        os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)

    def append_case(self, record: dict) -> None:
        line = json.dumps(record, ensure_ascii=False, sort_keys=True)
        with open(self.path, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
            fh.flush()
            os.fsync(fh.fileno())

    def records(self):
        if not os.path.exists(self.path):
            return []
        with open(self.path, encoding="utf-8") as fh:
            return [json.loads(line) for line in fh if line.strip()]
