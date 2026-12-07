"""Calculo de `t_inject` segun la receta.

SUPUESTO NO VERIFICADO contra un cluster real (ver INFORME_FINAL.md): se
asume que `kubectl get rs -l app=<servicio> -n <ns> -o json` y
`kubectl get stresschaos <nombre> -n <ns> -o json` devuelven, respectivamente,
un `List` con `items[].metadata.creationTimestamp` (formato ReplicaSet
estandar de apps/v1) y un objeto único con
`metadata.creationTimestamp` (CRD chaos-mesh.org/v1alpha1, mismo patron que
cualquier recurso de Kubernetes). Ambos en RFC3339 UTC con sufijo 'Z'.
"""
from __future__ import annotations

import datetime


def parse_rfc3339(ts: str) -> datetime.datetime:
    ts = ts.replace("Z", "+00:00")
    return datetime.datetime.fromisoformat(ts)


def to_rfc3339(dt: datetime.datetime) -> str:
    dt = dt.astimezone(datetime.timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def t_inject_from_replicaset_list(rs_list_json: dict, after: datetime.datetime) -> tuple[str, str]:
    """Devuelve (t_inject_iso, fuente). Toma el ReplicaSet mas reciente con
    creationTimestamp posterior a `after` (hora en que se lanzo el comando
    que genero el nuevo RS: patch de estrategia / set env / set resources)."""
    items = rs_list_json.get("items", [])
    candidates = []
    for item in items:
        ts_raw = item.get("metadata", {}).get("creationTimestamp")
        if not ts_raw:
            continue
        ts = parse_rfc3339(ts_raw)
        if ts > after:
            candidates.append(ts)
    if not candidates:
        raise ValueError("no se encontro un ReplicaSet nuevo posterior al comando de inyeccion")
    latest = max(candidates)
    return to_rfc3339(latest), "replicaset_creationTimestamp"


def t_inject_from_stresschaos(stresschaos_json: dict) -> tuple[str, str]:
    ts_raw = stresschaos_json.get("metadata", {}).get("creationTimestamp")
    if not ts_raw:
        raise ValueError("StressChaos sin creationTimestamp")
    ts = parse_rfc3339(ts_raw)
    return to_rfc3339(ts), "stresschaos_creationTimestamp"


def t_inject_from_networkchaos(nc: dict) -> tuple[str, str]:
    ts_raw = nc.get("metadata", {}).get("creationTimestamp")
    if not ts_raw:
        raise ValueError("NetworkChaos sin creationTimestamp")
    return to_rfc3339(parse_rfc3339(ts_raw)), "networkchaos_creationTimestamp"
