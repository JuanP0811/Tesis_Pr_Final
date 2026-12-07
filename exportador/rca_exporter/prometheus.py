"""Coleccion de metricas en Prometheus (solo GET a /api/v1/*).

Identidad: los pods se identifican por la regex ^<servicio>-[a-z0-9]+-[a-z0-9]+$
sobre la etiqueta `pod`, nunca por `container` (cAdvisor solo tiene la serie a
nivel de pod).
"""

from __future__ import annotations

import math
import re
from typing import Any, Dict, List, Optional

from .constants import PHASE_POST, PHASE_PRE
from .http import HttpError, HttpGetter
from .identity import pod_regex, promql_pod_regex
from .timeutil import Window, iso, to_epoch


class PromError(RuntimeError):
    pass


def _sel(ns: str, service: str) -> str:
    return f'namespace="{ns}",pod=~"{promql_pod_regex(service)}"'


# Series de rango (se guardan como puntos [ts, valor] por pod).
RANGE_QUERIES = {
    "cpu_usage_cores": "sum by (pod) (rate(container_cpu_usage_seconds_total{{{sel}}}[{rate}]))",
    "memory_working_set_bytes": "max by (pod) (container_memory_working_set_bytes{{{sel}}})",
    "restarts_total": "max by (pod, container) (kube_pod_container_status_restarts_total{{{sel}}})",
    "container_ready": "max by (pod, container) (kube_pod_container_status_ready{{{sel}}})",
}

# Instantaneas con *_over_time sobre cada fase (PRE y POST) y sobre la ventana
# completa: la consulta instantanea pierde estados de espera breves.
OVER_TIME_QUERIES = {
    "limits": "max by (pod, container, resource, unit) (max_over_time(kube_pod_container_resource_limits{{{sel}}}[{rng}]))",
    "restarts_max": "max by (pod, container) (max_over_time(kube_pod_container_status_restarts_total{{{sel}}}[{rng}]))",
    "restarts_increase": "max by (pod, container) (max_over_time(kube_pod_container_status_restarts_total{{{sel}}}[{rng}]) - min_over_time(kube_pod_container_status_restarts_total{{{sel}}}[{rng}]))",
    "waiting_max": "max by (pod, container) (max_over_time(kube_pod_container_status_waiting{{{sel}}}[{rng}]))",
    "waiting_reason_max": "max by (pod, container, reason) (max_over_time(kube_pod_container_status_waiting_reason{{{sel}}}[{rng}]))",
    "terminated_reason_max": "max by (pod, container, reason) (max_over_time(kube_pod_container_status_terminated_reason{{{sel}}}[{rng}]))",
    "last_terminated_reason": "max by (pod, container, reason) (last_over_time(kube_pod_container_status_last_terminated_reason{{{sel}}}[{rng}]))",
    "last_terminated_exitcode": "max by (pod, container) (last_over_time(kube_pod_container_status_last_terminated_exitcode{{{sel}}}[{rng}]))",
    "memory_max_bytes": "max by (pod) (max_over_time(container_memory_working_set_bytes{{{sel}}}[{rng}]))",
    "cpu_rate_max_cores": "max by (pod) (max_over_time(sum by (pod) (rate(container_cpu_usage_seconds_total{{{sel}}}[{rate}]))[{rng}:{step}]))",
    "pod_created": "max by (pod) (max_over_time(kube_pod_created{{{sel}}}[{rng}]))",
}

DISCOVERY_METRICS = (
    "container_cpu_usage_seconds_total",
    "container_memory_working_set_bytes",
    "kube_pod_info",
    "kube_pod_container_status_restarts_total",
)


def _num(v: Any) -> Optional[float]:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    if math.isnan(f) or math.isinf(f):
        return None
    return f


def _summary(values: List[float]) -> Dict[str, Any]:
    if not values:
        return {"n": 0}
    return {
        "n": len(values),
        "min": min(values),
        "max": max(values),
        "mean": sum(values) / len(values),
        "last": values[-1],
    }


class PrometheusCollector:
    def __init__(self, http: HttpGetter, base_url: str, namespace: str,
                 step_s: int = 15, rate_window: str = "1m") -> None:
        self.http = http
        self.base = base_url.rstrip("/")
        self.ns = namespace
        self.step_s = step_s
        self.rate_window = rate_window
        self.queries_run: List[str] = []

    # -- API --
    def _api(self, path: str, params) -> Any:
        try:
            body = self.http.get_json(f"{self.base}/api/v1/{path}", params)
        except HttpError as exc:
            raise PromError(str(exc)) from exc
        if not isinstance(body, dict) or body.get("status") != "success":
            raise PromError(f"Respuesta inesperada de Prometheus en {path}: {str(body)[:300]}")
        return body.get("data")

    def query(self, q: str, t: float) -> list:
        self.queries_run.append(q)
        data = self._api("query", {"query": q, "time": f"{t:.3f}"})
        return data.get("result", []) if isinstance(data, dict) else []

    def query_range(self, q: str, start: float, end: float) -> list:
        self.queries_run.append(q)
        data = self._api("query_range", {"query": q, "start": f"{start:.3f}", "end": f"{end:.3f}",
                                         "step": str(self.step_s)})
        return data.get("result", []) if isinstance(data, dict) else []

    def build_info(self) -> Dict[str, Any]:
        try:
            return self._api("status/buildinfo", None) or {}
        except PromError as exc:
            return {"error": str(exc)}

    # -- coleccion --
    def jaeger_memory(self, at: float, threshold: float) -> Dict[str, Any]:
        """Maximo de working set en los ultimos 5m / limite actual por pod.

        No usa la ventana historica del caso: protege la consulta que se va a hacer ahora.
        """
        sel = 'namespace="monitoring",pod=~"jaeger($|-.*)"'
        queries = {
            "memory_max_bytes": f'max by (pod) (max_over_time(container_memory_working_set_bytes{{{sel}}}[5m]))',
            "limit_bytes": f'sum by (pod) (kube_pod_container_resource_limits{{{sel},resource="memory",unit="byte"}})',
        }
        values, errors = {}, {}
        for key, q in queries.items():
            try:
                values[key] = {r.get("metric", {}).get("pod"): _num(r.get("value", [None, None])[1])
                               for r in self.query(q, at)}
            except PromError as exc:
                values[key] = {}
                errors[key] = str(exc)[:500]
        rows = []
        for pod in sorted(set(values["memory_max_bytes"]) | set(values["limit_bytes"]), key=str):
            mem = values["memory_max_bytes"].get(pod)
            limit = values["limit_bytes"].get(pod)
            ratio = mem / limit if mem is not None and mem >= 0 and limit is not None and limit > 0 else None
            rows.append({"pod": pod, "memory_max_bytes": mem, "limit_bytes": limit, "ratio": ratio})
        return {"evaluated_at": iso_epoch(at), "lookback_seconds": 300, "threshold": threshold,
                "pods": rows, "queries": queries, "errors": errors,
                "unknown": bool(errors) or not rows or any(r["ratio"] is None for r in rows),
                "blocked": any(r["ratio"] is not None and r["ratio"] > threshold for r in rows)}

    def discover_pods(self, service: str, window: Window) -> Dict[str, Dict[str, Any]]:
        """Pods con alguna serie en la ventana: {pod: {first_seen, last_seen}}."""
        names = "|".join(DISCOVERY_METRICS)
        q = f'group by (pod) ({{__name__=~"{names}",{_sel(self.ns, service)}}})'
        res = self.query_range(q, to_epoch(window.start), to_epoch(window.end))
        rx = re.compile(pod_regex(service))
        pods: Dict[str, Dict[str, Any]] = {}
        for s in res:
            pod = s.get("metric", {}).get("pod")
            if not pod or not rx.match(pod):  # doble verificacion de la regex
                continue
            ts = [float(p[0]) for p in s.get("values", [])]
            if not ts:
                continue
            pods[pod] = {"first_seen": min(ts), "last_seen": max(ts)}
        return pods

    def collect_service(self, service: str, window: Window) -> Dict[str, Any]:
        sel = _sel(self.ns, service)
        start, t0, end = to_epoch(window.start), to_epoch(window.t_inject), to_epoch(window.end)
        rx = re.compile(pod_regex(service))
        out: Dict[str, Any] = {
            "service": service,
            "pod_regex": pod_regex(service),
            "pods": [],
            "most_recent_pod": None,
            "series": {},
            "over_time": {},
        }
        pods = self.discover_pods(service, window)

        # Series de rango
        for name, tmpl in RANGE_QUERIES.items():
            q = tmpl.format(sel=sel, rate=self.rate_window)
            per_series = []
            for s in self.query_range(q, start, end):
                labels = {k: v for k, v in s.get("metric", {}).items() if k != "__name__"}
                if labels.get("pod") and not rx.match(labels["pod"]):
                    continue
                pts = [[float(p[0]), _num(p[1])] for p in s.get("values", [])]
                by_phase = {PHASE_PRE: [], PHASE_POST: []}
                for ts, v in pts:
                    ph = window.phase_of_epoch(ts)
                    if ph and v is not None:
                        by_phase[ph].append(v)
                per_series.append({
                    "labels": labels,
                    "points": pts,
                    "summary": {ph: _summary(vs) for ph, vs in by_phase.items()},
                })
            out["series"][name] = per_series

        # *_over_time por fase y ventana completa
        ranges = {
            PHASE_PRE: (t0, window.pre_seconds),
            PHASE_POST: (end, window.post_seconds),
            "WINDOW": (end, window.pre_seconds + window.post_seconds),
        }
        for name, tmpl in OVER_TIME_QUERIES.items():
            out["over_time"][name] = {}
            for label, (at, secs) in ranges.items():
                q = tmpl.format(sel=sel, rng=f"{int(secs)}s", rate=self.rate_window, step=f"{self.step_s}s")
                # Evaluar en `at`: para PRE se usa t_inject - 1ms para no incluir t_inject.
                t_eval = at - 0.001 if label == PHASE_PRE else at
                rows = []
                for s in self.query(q, t_eval):
                    labels = {k: v for k, v in s.get("metric", {}).items() if k != "__name__"}
                    if labels.get("pod") and not rx.match(labels["pod"]):
                        continue
                    rows.append({"labels": labels, "value": _num(s.get("value", [None, None])[1])})
                out["over_time"][name][label] = rows

        # Pods: incluir todos, marcar el mas reciente (por kube_pod_created; si
        # no hay, por ultima aparicion).
        created = {}
        for r in out["over_time"].get("pod_created", {}).get("WINDOW", []):
            if r["labels"].get("pod") and r["value"] is not None:
                created[r["labels"]["pod"]] = r["value"]
        for p in created:
            pods.setdefault(p, {"first_seen": None, "last_seen": None})
        plist = []
        for pod, info in sorted(pods.items()):
            plist.append({
                "pod": pod,
                "created": iso_epoch(created.get(pod)),
                "first_seen_in_window": iso_epoch(info.get("first_seen")),
                "last_seen_in_window": iso_epoch(info.get("last_seen")),
                "most_recent": False,
            })
        if plist:
            def key(p):
                return (created.get(p["pod"], float("-inf")), pods[p["pod"]].get("last_seen") or float("-inf"))
            newest = max(plist, key=key)
            newest["most_recent"] = True
            out["most_recent_pod"] = newest["pod"]
        out["pods"] = plist
        return out


def iso_epoch(v: Optional[float]) -> Optional[str]:
    if v is None:
        return None
    from datetime import datetime, timezone
    return iso(datetime.fromtimestamp(float(v), tz=timezone.utc))
