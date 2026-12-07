"""Escritura atomica: todo se escribe en una carpeta temporal hermana y se mueve al final."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
from typing import Any, Dict, Iterable


def dumps(obj: Any) -> bytes:
    return (json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=False, default=str) + "\n").encode("utf-8")


def jsonl_bytes(rows: Iterable[Dict[str, Any]]) -> bytes:
    return b"".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n" for r in rows)


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class AtomicCaseDir:
    """Uso:
        with AtomicCaseDir(output_dir, case_id, overwrite) as w:
            w.write("metrics.json", data_bytes)
            ...
        # al salir sin excepcion, la carpeta temporal se renombra a output_dir/case_id
    """

    def __init__(self, output_dir: str, case_id: str, overwrite: bool = False) -> None:
        self.output_dir = os.path.abspath(output_dir)
        self.final = os.path.join(self.output_dir, case_id)
        self.overwrite = overwrite
        self.tmp = ""
        self.files: Dict[str, Dict[str, Any]] = {}

    def __enter__(self) -> "AtomicCaseDir":
        os.makedirs(self.output_dir, exist_ok=True)
        if os.path.exists(self.final) and not self.overwrite:
            raise FileExistsError(f"Ya existe {self.final}. Use --overwrite para reemplazarlo.")
        self.tmp = tempfile.mkdtemp(prefix=".tmp-", dir=self.output_dir)
        return self

    def write(self, name: str, data: bytes, record: bool = True) -> None:
        path = os.path.join(self.tmp, name)
        with open(path, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        if record:
            self.files[name] = {"sha256": sha256(data), "bytes": len(data)}

    def __exit__(self, exc_type, exc, tb) -> None:
        if exc_type is not None:
            shutil.rmtree(self.tmp, ignore_errors=True)
            return
        backup = None
        try:
            if os.path.exists(self.final):
                backup = self.final + ".old-" + os.path.basename(self.tmp).lstrip(".")
                _replace_with_retry(self.final, backup)
            try:
                _replace_with_retry(self.tmp, self.final)
            except OSError:
                if backup:
                    _replace_with_retry(backup, self.final)
                    backup = None
                raise
        except OSError as err:
            shutil.rmtree(self.tmp, ignore_errors=True)
            raise OSError(f"No se pudo mover el caso a {self.final} (carpeta en uso por otro proceso, "
                          f"p.ej. sincronizacion de OneDrive o un explorador abierto): {err}") from err
        if backup:
            shutil.rmtree(backup, ignore_errors=True)


def _replace_with_retry(src: str, dst: str, attempts: int = 8, delay_s: float = 0.5) -> None:
    """os.replace con reintentos: en Windows, antivirus/OneDrive bloquean carpetas brevemente."""
    import time
    for i in range(attempts):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if i == attempts - 1:
                raise
            time.sleep(delay_s * (i + 1))
