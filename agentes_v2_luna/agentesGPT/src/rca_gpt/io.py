"""Serialización estricta; las rutas de herramientas nunca proceden del modelo."""

import hashlib
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
LEGACY_ROOT = ROOT.parent


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def parse_json(raw):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError("Clave JSON duplicada")
            result[key] = value
        return result

    def constant(value):
        raise ValueError("Número JSON no finito")

    return json.loads(raw, object_pairs_hook=pairs,
                      parse_constant=constant)


def read_json(path):
    return parse_json(Path(path).read_text(encoding="utf-8"))


def write_new(path, value):
    path = Path(path)
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(canonical(value) + "\n")


def inside_root(path):
    resolved = Path(path).resolve()
    if not resolved.is_relative_to(ROOT) or resolved == ROOT:
        raise ValueError("La salida debe estar dentro de agentesGPT")
    return resolved


def scoped_file(root, relative):
    """Rechazar enlaces/junctions que desvíen un archivo privado o público."""
    relative = Path(relative)
    if relative.is_absolute() or ".." in relative.parts:
        raise ValueError("Referencia de archivo inválida")
    current = root
    for part in relative.parts:
        current = current / part
        if current.is_symlink() or (hasattr(current, "is_junction") and current.is_junction()):
            raise ValueError("Enlace no permitido en ejecución preparada")
    if not current.resolve().is_relative_to(root):
        raise ValueError("Archivo fuera de la ejecución")
    return current
