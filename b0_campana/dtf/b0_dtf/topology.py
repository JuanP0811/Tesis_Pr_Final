"""Hash-checked declared candidate topology."""

import hashlib
from pathlib import Path

from . import DtfError
from .profile import DTF_PROFILE


class Topology:
    def __init__(self, edges):
        self.edges = frozenset(edges)

    def callers(self, service):
        return sorted(source for source, target in self.edges if target == service)


def topology_path():
    return Path(__file__).resolve().parents[1] / DTF_PROFILE["topology"]["file"]


def load_topology(path=None):
    raw = Path(path if path is not None else topology_path()).read_bytes()
    if hashlib.sha256(raw).hexdigest() != DTF_PROFILE["topology"]["sha256"]:
        raise DtfError("TOPOLOGY_HASH")
    candidates = set(DTF_PROFILE["topology"]["candidate_services"])
    edges = set()
    for line in raw.decode("utf-8").splitlines():
        if not line.strip():
            continue
        source, destination = line.split("->")
        source, target = source.strip(), destination.rsplit(":", 1)[0].strip()
        if source in candidates and target in candidates and source != target:
            edges.add((source, target))
    return Topology(edges)
