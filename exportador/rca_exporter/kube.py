"""Envoltorio UNICO y de SOLO LECTURA para invocar kubectl.

Todo el codigo del exportador que necesite kubectl debe pasar por
`ReadOnlyKubectl.run`. Este es el unico modulo del paquete que importa
`subprocess`. Solo se aceptan los verbos `get`, `describe` y `logs`; cualquier
otro verbo se rechaza con `ForbiddenKubectlVerb` ANTES de lanzar el proceso.
"""

from __future__ import annotations

import json
import subprocess
from typing import Callable, Optional, Sequence

ALLOWED_VERBS = frozenset({"get", "describe", "logs"})

# Flags que convertirian una lectura puntual en algo bloqueante o en escritura.
_FORBIDDEN_FLAGS = ("--watch", "-w", "--watch-only", "--follow")


class KubectlError(RuntimeError):
    """kubectl termino con error o no se pudo ejecutar."""


class ForbiddenKubectlVerb(PermissionError):
    """Se intento usar un verbo de kubectl no permitido (solo lectura)."""


Runner = Callable[..., "subprocess.CompletedProcess[str]"]


class ReadOnlyKubectl:
    def __init__(
        self,
        context: Optional[str] = None,
        namespace: Optional[str] = None,
        binary: str = "kubectl",
        timeout_s: float = 60.0,
        runner: Optional[Runner] = None,
    ) -> None:
        self.context = context
        self.namespace = namespace
        self.binary = binary
        self.timeout_s = timeout_s
        # `runner` permite inyectar un falso en pruebas / dry-run.
        self._runner: Runner = runner if runner is not None else subprocess.run
        self.calls: list[list[str]] = []

    @staticmethod
    def check_verb(verb: str) -> None:
        if not isinstance(verb, str) or verb not in ALLOWED_VERBS:
            raise ForbiddenKubectlVerb(
                f"Verbo de kubectl no permitido: {verb!r}. El exportador es de "
                f"solo lectura y solo acepta {sorted(ALLOWED_VERBS)}."
            )

    def build_command(self, verb: str, args: Sequence[str], namespaced: bool = True) -> list[str]:
        self.check_verb(verb)
        args = [str(a) for a in args]
        for a in args:
            blocking = a in _FORBIDDEN_FLAGS or a.startswith(("--watch", "--follow"))
            if verb == "logs" and (a == "-f" or a.startswith("-f=")):
                blocking = True
            if blocking:
                raise ForbiddenKubectlVerb(f"Flag no permitido en el wrapper de solo lectura: {a!r}")
        cmd = [self.binary, verb]
        if self.context:
            cmd += ["--context", self.context]
        if namespaced and self.namespace:
            cmd += ["--namespace", self.namespace]
        cmd += args
        return cmd

    def run(self, verb: str, *args: str, namespaced: bool = True) -> str:
        """Ejecuta `kubectl <verb> ...` y devuelve stdout. Valida el verbo primero."""
        cmd = self.build_command(verb, args, namespaced=namespaced)
        self.calls.append(cmd)
        try:
            proc = self._runner(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=self.timeout_s,
                check=False,
            )
        except FileNotFoundError as exc:
            raise KubectlError(
                f"No se encontro el binario {self.binary!r}. Instale kubectl o pase --kubectl."
            ) from exc
        except subprocess.TimeoutExpired as exc:
            raise KubectlError(f"kubectl excedio {self.timeout_s}s: {' '.join(cmd)}") from exc
        if proc.returncode != 0:
            raise KubectlError(
                f"kubectl fallo (codigo {proc.returncode}): {' '.join(cmd)}\n{(proc.stderr or '').strip()}"
            )
        return proc.stdout

    def get_json(self, *args: str, namespaced: bool = True) -> dict:
        out = self.run("get", *args, "-o", "json", namespaced=namespaced)
        return json.loads(out)

    def get_raw_json(self, path: str) -> dict:
        """`kubectl get --raw <path>`: lectura directa (GET) del API server."""
        out = self.run("get", "--raw", path, namespaced=False)
        return json.loads(out)
