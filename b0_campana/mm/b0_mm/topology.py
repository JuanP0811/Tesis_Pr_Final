"""Topología declarada, normalizada y comprobada contra el manifest."""
import hashlib
import json
from pathlib import Path
from . import MmError
from .profile import MM_PROFILE


class Topology:
    def __init__(self, edges):
        self.edges = frozenset(edges)

    def callers(self, service):
        return sorted(source for source, target in self.edges if target == service)


def topology_path():
    return Path(__file__).resolve().parents[1] / MM_PROFILE["topology"]["file"]


def load_topology(manifest, path=None):
    try:
        if not isinstance(manifest, dict):
            manifest = json.loads(Path(manifest).read_text(encoding="utf-8"))
        raw = Path(path or topology_path()).read_bytes().replace(b"\r\n", b"\n")
        expected = MM_PROFILE["topology"]["sha256"]
        if hashlib.sha256(raw).hexdigest() != expected or manifest.get("topology_file_sha256") != expected:
            raise MmError("TOPOLOGY_HASH")
    except (OSError, ValueError, TypeError) as exc:
        raise MmError("TOPOLOGY_HASH") from exc
    candidates = set(MM_PROFILE["topology"]["candidate_services"])
    edges = set()
    for line in raw.decode("utf-8").splitlines():
        if not line.strip():
            continue
        source, target = (part.strip() for part in line.split("->"))
        target = target.rsplit(":", 1)[0]
        if source in candidates and target in candidates:
            edges.add((source, target))
    return Topology(edges)
