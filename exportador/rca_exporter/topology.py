"""Lectura de la topologia declarada (archivo pasado por --topology-file).

Formato por linea: `origen -> destino:puerto` (el puerto es opcional). Lineas
vacias y comentarios (#) se ignoran. La arista frontend->shoppingassistantservice
se marca SIEMPRE como "declarada, no desplegada" y se excluye del grafo activo.
"""

from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List

from .constants import ALWAYS_EXCLUDED, UNDEPLOYED_EDGE, UNDEPLOYED_EDGE_STATUS

_LINE = re.compile(r"^\s*([A-Za-z0-9_.-]+)\s*->\s*([A-Za-z0-9_.-]+)(?::(\d+))?\s*$")


class TopologyError(ValueError):
    pass


def parse_topology(text: str) -> List[Dict[str, Any]]:
    edges = []
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        m = _LINE.match(line)
        if not m:
            raise TopologyError(f"Linea {n} de topologia no reconocida: {raw!r}")
        edges.append({"source": m.group(1), "target": m.group(2),
                      "port": int(m.group(3)) if m.group(3) else None})
    return edges


def build_graph(edges: List[Dict[str, Any]], candidates: Iterable[str]) -> Dict[str, Any]:
    cands = set(candidates)
    active, excluded = [], []
    seen_undeployed = False
    for e in edges:
        if (e["source"], e["target"]) == UNDEPLOYED_EDGE:
            seen_undeployed = True
            excluded.append({**e, "status": UNDEPLOYED_EDGE_STATUS})
            continue
        active.append({**e, "status": "activa",
                       "involves_non_candidate": e["source"] not in cands or e["target"] not in cands,
                       "involves_excluded_service": e["source"] in ALWAYS_EXCLUDED or e["target"] in ALWAYS_EXCLUDED})
    if not seen_undeployed:
        excluded.append({"source": UNDEPLOYED_EDGE[0], "target": UNDEPLOYED_EDGE[1], "port": None,
                         "status": UNDEPLOYED_EDGE_STATUS, "present_in_file": False})
    return {"active_edges": active, "excluded_edges": excluded}


def load_topology(path: str, candidates: Iterable[str]) -> Dict[str, Any]:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            text = fh.read()
    except OSError as exc:
        raise TopologyError(f"No se pudo leer --topology-file {path!r}: {exc}") from exc
    g = build_graph(parse_topology(text), candidates)
    g["_raw_bytes"] = text.encode("utf-8")
    return g
