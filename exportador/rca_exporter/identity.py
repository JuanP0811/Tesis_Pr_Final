"""Reglas de identidad: mapear nombres de pods/objetos a servicios candidatos."""

from __future__ import annotations

import re
from typing import Iterable, Optional


_DNS_LABEL = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$")


def validate_service_name(service: str) -> str:
    """Los nombres de servicio deben ser etiquetas DNS-1123: asi no necesitan escape
    ni en regex de Python ni en strings PromQL/LogQL (el '-' fuera de [] es literal)."""
    if not isinstance(service, str) or not _DNS_LABEL.match(service):
        raise ValueError(f"Nombre de servicio invalido: {service!r} (se espera etiqueta DNS-1123)")
    return service


def pod_regex(service: str) -> str:
    """Regex (anclada) de pod para un servicio: ^<servicio>-[a-z0-9]+-[a-z0-9]+$"""
    return rf"^{validate_service_name(service)}-[a-z0-9]+-[a-z0-9]+$"


def promql_pod_regex(service: str) -> str:
    """Misma regex para PromQL; `=~` en Prometheus ya ancla ambos extremos."""
    return rf"{validate_service_name(service)}-[a-z0-9]+-[a-z0-9]+"


def pod_matches(service: str, pod: str) -> bool:
    return re.match(pod_regex(service), pod) is not None


def service_of_pod(pod: str, services: Iterable[str]) -> Optional[str]:
    # Si varias coinciden (prefijos solapados) gana el nombre mas largo.
    best = None
    for s in services:
        if pod_matches(s, pod) and (best is None or len(s) > len(best)):
            best = s
    return best


_OBJ_PATTERNS = {
    "Pod": r"^{s}-[a-z0-9]+-[a-z0-9]+$",
    "ReplicaSet": r"^{s}-[a-z0-9]+$",
    "Deployment": r"^{s}$",
    "Service": r"^{s}$",
    "Endpoints": r"^{s}$",
    "EndpointSlice": r"^{s}-[a-z0-9]+$",
}


def service_of_object(kind: str, name: str, services: Iterable[str]) -> Optional[str]:
    pat = _OBJ_PATTERNS.get(kind)
    best = None
    for s in services:
        if pat is not None:
            ok = re.match(pat.format(s=validate_service_name(s)), name) is not None
        else:
            ok = name == s or name.startswith(s + "-")
        if ok and (best is None or len(s) > len(best)):
            best = s
    return best


def service_from_rpc(rpc_service: Optional[str]) -> Optional[str]:
    """'hipstershop.CurrencyService' -> 'currencyservice'."""
    if not rpc_service:
        return None
    return rpc_service.rsplit(".", 1)[-1].lower() or None


def service_from_host(host: Optional[str]) -> Optional[str]:
    """'svc.ns.svc.cluster.local' o 'svc:port' -> 'svc'."""
    if not host:
        return None
    h = str(host).split(":", 1)[0]
    if not h or h[0].isdigit():
        return None  # IP: se resuelve con ip_to_service, no aqui
    return h.split(".", 1)[0].lower()
