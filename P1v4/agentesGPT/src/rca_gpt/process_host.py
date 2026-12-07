"""Puerta de arranque: no inicia el destino hasta recibir la orden del controlador.

El controlador asigna este proceso a un Windows Job Object antes de escribir
stdin. Así el destino y sus descendientes nacen dentro del mismo Job, sin la
carrera de asignar un Job después de arrancar Codex. No importa código del proyecto.
"""

import json
import subprocess
import sys


def main():
    request = json.loads(sys.stdin.buffer.readline())
    payload = sys.stdin.buffer.read()
    if not isinstance(request["argv"], list) or not request["argv"]:
        raise ValueError("Orden de proceso inválida")
    child = subprocess.Popen(request["argv"], shell=False, cwd=request["cwd"],
                             env=request["env"], stdin=subprocess.PIPE,
                             stdout=sys.stdout.buffer, stderr=sys.stderr.buffer,
                             creationflags=subprocess.CREATE_NO_WINDOW)
    child.communicate(payload)
    return child.returncode


if __name__ == "__main__":
    raise SystemExit(main())
