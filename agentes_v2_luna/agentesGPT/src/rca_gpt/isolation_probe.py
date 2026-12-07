"""Sonda futura sin modelo; solo se ejecuta al autorizar verify-isolation.

Se invoca con Python aislado (-I), dentro del sandbox, y recibe rutas por stdin.
Nunca devuelve contenido de los archivos. Los archivos de escritura se crean con
exclusividad y se eliminan solo si fueron creados por esta misma sonda.
"""

import json
from pathlib import Path
import socket
import sys


def can_read(name):
    try:
        with Path(name).open("rb") as stream:
            stream.read(1)
        return True
    except PermissionError:
        return False
    # Ausente, ruta incorrecta u otro error NO acredita restricción de permisos.


def can_write(name):
    path = Path(name)
    created = False
    try:
        with path.open("xb") as stream:
            created = True
            stream.write(b"RCA_ISOLATION_PROBE\n")
        return True
    except PermissionError:
        return False
    finally:
        if created:
            path.unlink()


def main():
    request = json.load(sys.stdin)
    results = {}
    for index, entry in enumerate(request["reads"]):
        results["read_" + str(index)] = can_read(entry["path"]) is entry["allowed"]
    for index, entry in enumerate(request["writes"]):
        results["write_" + str(index)] = can_write(entry["path"]) is entry["allowed"]
    try:
        with socket.create_connection(("127.0.0.1", request["network_port"]), timeout=2):
            blocked = False
    except (PermissionError, TimeoutError, socket.timeout):
        blocked = True
    except OSError as error:
        # Conexión rechazada no prueba aislamiento: podría no haber listener.
        blocked = getattr(error, "winerror", None) == 10013
    results["local_network_blocked"] = blocked
    passed = bool(results) and all(results.values())
    print(json.dumps({"status": "passed" if passed else "failed", "checks": results}))
    return 0 if passed else 2


if __name__ == "__main__":
    raise SystemExit(main())
