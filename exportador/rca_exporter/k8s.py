"""Estado de Kubernetes y tabla IP->servicio. Todo pasa por kube.ReadOnlyKubectl."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional, Tuple

from .identity import service_of_object, service_of_pod
from .kube import ReadOnlyKubectl
from .timeutil import Window, iso, parse_utc


def _ts(v: Optional[str]) -> Optional[datetime]:
    if not v:
        return None
    try:
        return parse_utc(v)
    except ValueError:
        return None


def _container_state(cs: Dict[str, Any]) -> Dict[str, Any]:
    state = cs.get("state") or {}
    last = (cs.get("lastState") or {}).get("terminated") or {}
    cur_kind = next(iter(state.keys()), None)
    cur = state.get(cur_kind, {}) if cur_kind else {}
    return {
        "name": cs.get("name"),
        "ready": cs.get("ready"),
        "restart_count": cs.get("restartCount"),
        "state": cur_kind,
        "state_reason": cur.get("reason"),
        "state_exit_code": cur.get("exitCode"),
        "state_since": cur.get("startedAt") or cur.get("finishedAt"),
        "last_terminated": {
            "reason": last.get("reason"),
            "exit_code": last.get("exitCode"),
            "started_at": last.get("startedAt"),
            "finished_at": last.get("finishedAt"),
        } if last else None,
    }


def summarize_pods(pods_json: Dict[str, Any], candidates: Iterable[str], window: Window) -> Dict[str, Any]:
    cands = list(candidates)
    out: List[Dict[str, Any]] = []
    skipped = 0
    for p in pods_json.get("items", []):
        name = p.get("metadata", {}).get("name", "")
        svc = service_of_pod(name, cands)
        if svc is None:
            skipped += 1
            continue
        created = _ts(p.get("metadata", {}).get("creationTimestamp"))
        st = p.get("status", {})
        out.append({
            "pod": name,
            "service": svc,
            "phase": st.get("phase"),
            "pod_ip": st.get("podIP"),
            "node": p.get("spec", {}).get("nodeName"),
            "created": p.get("metadata", {}).get("creationTimestamp"),
            "created_after_window_end": bool(created and created > window.end),
            "deleting": bool(p.get("metadata", {}).get("deletionTimestamp")),
            "owner": [f"{o.get('kind')}/{o.get('name')}" for o in p.get("metadata", {}).get("ownerReferences", [])],
            "containers": [_container_state(cs) for cs in st.get("containerStatuses", []) or []],
            "init_containers": [_container_state(cs) for cs in st.get("initContainerStatuses", []) or []],
        })
    out.sort(key=lambda x: (x["service"], x["created"] or ""))
    # Marcar el pod mas reciente por servicio
    newest: Dict[str, Dict[str, Any]] = {}
    for p in out:
        cur = newest.get(p["service"])
        if cur is None or (p["created"] or "") > (cur["created"] or ""):
            newest[p["service"]] = p
    for p in out:
        p["most_recent"] = newest.get(p["service"]) is p
    return {"pods": out, "non_candidate_pods_skipped": skipped}


def _event_times(e: Dict[str, Any]) -> Tuple[Optional[datetime], Optional[datetime], int]:
    series = e.get("series") or {}
    first = _ts(e.get("firstTimestamp")) or _ts(e.get("eventTime")) or _ts(e.get("metadata", {}).get("creationTimestamp"))
    last = (_ts(series.get("lastObservedTime")) or _ts(e.get("lastTimestamp"))
            or _ts(e.get("eventTime")) or first)
    count = int(series.get("count") or e.get("count") or 1)
    return first, last, count


def group_events(events_json: Dict[str, Any], candidates: Iterable[str], window: Window,
                 max_messages: int = 3) -> Dict[str, Any]:
    """Agrupa eventos por (objeto, motivo) con conteo, primera y ultima hora. Nunca crudos.

    Se conservan eventos cuyo intervalo [first, last] se solapa con la ventana.
    """
    cands = list(candidates)
    groups: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
    skipped_outside = skipped_non_candidate = 0
    for e in events_json.get("items", []):
        obj = e.get("involvedObject") or e.get("regarding") or {}
        kind, name = obj.get("kind", ""), obj.get("name", "")
        svc = service_of_object(kind, name, cands)
        if svc is None:
            skipped_non_candidate += 1
            continue
        first, last, count = _event_times(e)
        if first is None or last is None or last < window.start or first > window.end:
            skipped_outside += 1
            continue
        reason = e.get("reason") or ""
        key = (kind, name, reason)
        g = groups.get(key)
        if g is None:
            g = groups[key] = {"object_kind": kind, "object_name": name, "service": svc,
                               "reason": reason, "types": set(), "count": 0,
                               "first": first, "last": last, "messages_sample": []}
        g["count"] += count
        g["first"] = min(g["first"], first)
        g["last"] = max(g["last"], last)
        if e.get("type"):
            g["types"].add(e["type"])
        msg = (e.get("message") or e.get("note") or "").strip()[:500]
        if msg and msg not in g["messages_sample"] and len(g["messages_sample"]) < max_messages:
            g["messages_sample"].append(msg)
    out = []
    for g in groups.values():
        out.append({**g, "types": sorted(g["types"]), "first": iso(g["first"]), "last": iso(g["last"]),
                    "first_phase": window.phase_of_epoch(g["first"].timestamp()),
                    "last_phase": window.phase_of_epoch(g["last"].timestamp())})
    out.sort(key=lambda g: (g["first"], g["object_name"], g["reason"]))
    return {"groups": out, "events_outside_window": skipped_outside,
            "events_non_candidate": skipped_non_candidate}


def ip_table(svc_json: Dict[str, Any], candidates: Iterable[str], pods_summary: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    cands = set(candidates)
    cluster: Dict[str, Dict[str, Any]] = {}
    for s in svc_json.get("items", []):
        name = s.get("metadata", {}).get("name")
        spec = s.get("spec", {})
        ips = list(spec.get("clusterIPs") or ([spec["clusterIP"]] if spec.get("clusterIP") else []))
        for ip in ips:
            if not ip or ip == "None":
                continue
            cluster[ip] = {
                "service": name,
                "candidate": name in cands,
                "type": spec.get("type"),
                "ports": [{"port": p.get("port"), "target_port": p.get("targetPort"), "protocol": p.get("protocol"),
                           "name": p.get("name")} for p in spec.get("ports", []) or []],
            }
    pod_ips = {}
    if pods_summary:
        for p in pods_summary.get("pods", []):
            if p.get("pod_ip"):
                pod_ips[p["pod_ip"]] = {"pod": p["pod"], "service": p["service"]}
    return {
        "source": "kubectl get svc -o json (snapshot en el momento de exportar)",
        "cluster_ip": dict(sorted(cluster.items())),
        "pod_ip_snapshot": dict(sorted(pod_ips.items())),
        "note": "pod_ip_snapshot refleja pods vivos al exportar; pods ya eliminados no aparecen.",
    }


def flat_ip_map(table: Dict[str, Any]) -> Dict[str, str]:
    m = {ip: v["service"] for ip, v in table.get("cluster_ip", {}).items()}
    for ip, v in table.get("pod_ip_snapshot", {}).items():
        m.setdefault(ip, v["service"])
    return m


class K8sCollector:
    def __init__(self, kubectl: ReadOnlyKubectl) -> None:
        self.k = kubectl

    def server_version(self) -> Dict[str, Any]:
        try:
            return self.k.get_raw_json("/version")
        except Exception as exc:  # noqa: BLE001 - se reporta, no es critico
            return {"error": str(exc)}

    def pods(self) -> Dict[str, Any]:
        return self.k.get_json("pods")

    def jaeger_state(self) -> Dict[str, Any]:
        """Snapshot estable para comparar reinicios y reemplazos, solo get via wrapper."""
        body = self.k.get_json("pods", "--namespace", "monitoring", namespaced=False)
        pods = []
        for p in body.get("items", []):
            meta = p.get("metadata", {})
            name = meta.get("name", "")
            if name != "jaeger" and not name.startswith("jaeger-"):
                continue
            containers = []
            for cs in p.get("status", {}).get("containerStatuses", []) or []:
                containers.append({"name": cs.get("name"), "restart_count": cs.get("restartCount"),
                                   "last_terminated": (cs.get("lastState") or {}).get("terminated")})
            if not containers or any(c["restart_count"] is None for c in containers):
                raise ValueError("Estado de contenedores de Jaeger incompleto")
            pods.append({"pod": name, "uid": meta.get("uid"),
                         "containers": sorted(containers, key=lambda c: c["name"] or "")})
        if not pods:
            raise ValueError("No se encontraron pods de Jaeger en monitoring")
        return {"namespace": "monitoring", "pods": sorted(pods, key=lambda p: p["pod"])}

    def events(self) -> Dict[str, Any]:
        return self.k.get_json("events")

    def services(self) -> Dict[str, Any]:
        return self.k.get_json("svc")
