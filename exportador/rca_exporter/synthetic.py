"""Backends sinteticos para --dry-run y pruebas: no tocan red ni cluster.

Imitan la FORMA de las respuestas reales de Prometheus, Loki, Jaeger y kubectl
con datos deterministas y neutros (todos los servicios en estado estable). No
modelan ningun escenario de fallo.
"""

from __future__ import annotations

import hashlib
import json
import re
from types import SimpleNamespace
import urllib.parse
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from .constants import ALWAYS_EXCLUDED, DEFAULT_CANDIDATES, TRACE_EMITTERS
from .http import HttpError

_POD_RE = re.compile(r'pod=~"([a-z0-9-]+?)-\[a-z0-9\]\+-\[a-z0-9\]\+"')  # extrae el servicio de la consulta


def _h(s: str, n: int = 10) -> str:
    return hashlib.sha1(s.encode()).hexdigest()[:n]


def synthetic_pods(service: str, multi: bool) -> List[str]:
    pods = [f"{service}-{_h(service + 'rs', 9)}-{_h(service + 'p1', 5)}"]
    if multi:
        pods.insert(0, f"{service}-{_h(service + 'rs0', 9)}-{_h(service + 'p0', 5)}")
    return pods


class SyntheticHttp:
    """Mismo interfaz que HttpGetter (get_json/get_text) pero sin red."""

    def __init__(self, candidates=DEFAULT_CANDIDATES, multi_pod_index: int = 0,
                 log_every_s: int = 10, traces_every_s: int = 20) -> None:
        self.candidates = list(candidates)
        self.multi = {self.candidates[multi_pod_index]} if self.candidates else set()
        self.log_every_s = log_every_s
        self.traces_every_s = traces_every_s
        self.request_count = 0
        self.bytes_received = 0
        self.urls: List[str] = []

    @staticmethod
    def build_url(url: str, params=None) -> str:
        return url if not params else url + "?" + urllib.parse.urlencode(params, doseq=True)

    def get_text(self, url, params=None, timeout_s=None) -> str:
        return json.dumps(self.get_json(url, params, timeout_s))

    def get_json(self, url: str, params=None, timeout_s=None) -> Any:
        self.request_count += 1
        self.urls.append(url)
        p = dict(params or {})
        path = urllib.parse.urlparse(url).path
        if path.endswith("/-/ready") or path.endswith("/ready"):
            return "ready"
        if path.endswith("/api/v1/status/buildinfo"):
            return {"status": "success", "data": {"version": "synthetic"}}
        if path.endswith("/loki/api/v1/status/buildinfo"):
            return {"version": "synthetic"}
        if path.endswith("/loki/api/v1/query_range"):
            return self._loki(p)
        if path.endswith("/api/v1/query_range"):
            return self._prom_range(p)
        if path.endswith("/api/v1/query"):
            return self._prom_instant(p)
        if path.endswith("/api/services"):
            return {"data": list(TRACE_EMITTERS) + ["jaeger"], "total": len(TRACE_EMITTERS) + 1, "errors": None}
        if path.endswith("/api/traces"):
            return self._jaeger(p)
        raise HttpError(f"synthetic: ruta no soportada {url}", 404)

    # ---- Prometheus ----
    def _service(self, q: str) -> Optional[str]:
        m = _POD_RE.search(q)
        return m.group(1).replace("\\", "") if m else None

    def _prom_range(self, p) -> Dict[str, Any]:
        q, start, end, step = p["query"], float(p["start"]), float(p["end"]), float(p["step"])
        svc = self._service(q)
        if svc is None:
            return {"status": "success", "data": {"resultType": "matrix", "result": []}}
        res = []
        for i, pod in enumerate(synthetic_pods(svc, svc in self.multi)):
            # Con dos pods, el primero (mas antiguo) solo existe en la primera mitad.
            s, e = start, end
            if svc in self.multi and i == 0:
                e = start + (end - start) / 2
            n = int((e - s) // step) + 1
            if "cpu" in q:
                val = "0.05"
            elif "memory" in q:
                val = "52428800"
            elif "ready" in q:
                val = "1"
            else:
                val = "0"
            metric = {"pod": pod}
            if "container" in q and "cpu" not in q and "memory" not in q:
                metric["container"] = "server"
            res.append({"metric": metric, "values": [[s + k * step, val] for k in range(n)]})
        return {"status": "success", "data": {"resultType": "matrix", "result": res}}

    def _prom_instant(self, p) -> Dict[str, Any]:
        q, t = p["query"], float(p["time"])
        if 'namespace="monitoring"' in q:
            value = "134217728" if "resource_limits" in q else "60000000"
            return {"status": "success", "data": {"resultType": "vector", "result": [
                {"metric": {"pod": synthetic_pods("jaeger", False)[0]}, "value": [t, value]}]}}
        svc = self._service(q)
        if svc is None:
            return {"status": "success", "data": {"resultType": "vector", "result": []}}
        pods = synthetic_pods(svc, svc in self.multi)
        rows = []
        if "kube_pod_container_resource_limits" in q:
            for pod in pods:
                rows.append({"metric": {"pod": pod, "container": "server", "resource": "memory", "unit": "byte"}, "value": [t, "134217728"]})
                rows.append({"metric": {"pod": pod, "container": "server", "resource": "cpu", "unit": "core"}, "value": [t, "0.2"]})
        elif "kube_pod_created" in q:
            for i, pod in enumerate(pods):
                rows.append({"metric": {"pod": pod}, "value": [t, str(1_700_000_000 + i * 100)]})
        elif "restarts_total" in q or "status_waiting{" in q:
            rows = [{"metric": {"pod": pod, "container": "server"}, "value": [t, "0"]} for pod in pods]
        elif "memory" in q:
            rows = [{"metric": {"pod": pod}, "value": [t, "60000000"]} for pod in pods]
        elif "cpu" in q:
            rows = [{"metric": {"pod": pod}, "value": [t, "0.07"]} for pod in pods]
        # *_reason y exitcode: sin series (estado estable).
        return {"status": "success", "data": {"resultType": "vector", "result": rows}}

    # ---- Loki ----
    def _loki(self, p) -> Dict[str, Any]:
        m = re.search(r'service="([^"]+)"', p["query"])
        svc = m.group(1)
        start, end, limit = int(p["start"]), int(p["end"]), int(p["limit"])
        step = self.log_every_s * 1_000_000_000
        first = ((start + step - 1) // step) * step
        pod = synthetic_pods(svc, False)[0]
        values = []
        t = first
        while t < end and len(values) < limit:
            values.append([str(t), json.dumps({"message": "request handled", "severity": "info"})])
            t += step
        stream = {"namespace": "synthetic", "service": svc, "pod": pod, "container": "server", "detected_level": "info"}
        return {"status": "success", "data": {"resultType": "streams", "result": [{"stream": stream, "values": values}] if values else []}}

    # ---- Jaeger ----
    def _jaeger(self, p) -> Dict[str, Any]:
        try:
            start, end = int(p["start"]), int(p["end"])
        except (KeyError, ValueError):
            raise HttpError("synthetic: unable to parse param 'start'", 400)
        svc, limit = p.get("service"), int(p.get("limit", 20))
        step = self.traces_every_s * 1_000_000
        first = ((start + step - 1) // step) * step
        traces = []
        t = first
        while t < end and len(traces) < limit:
            tr = self._trace(t)
            if any(pr["serviceName"] == svc for pr in tr["processes"].values()):
                traces.append(tr)
            t += step
        return {"data": traces, "total": len(traces), "limit": 0, "offset": 0, "errors": None}

    def _trace(self, t_us: int) -> Dict[str, Any]:
        tid = _h(f"trace{t_us}", 32)
        procs = {"p1": {"serviceName": "frontend", "tags": []},
                 "p2": {"serviceName": "currencyservice", "tags": []}}

        def span(sid, proc, op, start, dur, kind, parent=None, extra=None):
            tags = [{"key": "span.kind", "type": "string", "value": kind}] + (extra or [])
            refs = [{"refType": "CHILD_OF", "traceID": tid, "spanID": parent}] if parent else []
            return {"traceID": tid, "spanID": sid, "operationName": op, "references": refs,
                    "startTime": start, "duration": dur, "tags": tags, "processID": proc, "logs": []}

        spans = [
            span("a1", "p1", "frontend", t_us, 9000, "server"),
            span("a2", "p1", "hipstershop.CurrencyService/Convert", t_us + 100, 2000, "client", "a1",
                 [{"key": "rpc.service", "type": "string", "value": "hipstershop.CurrencyService"}]),
            span("a3", "p2", "hipstershop.CurrencyService/Convert", t_us + 300, 1500, "server", "a2"),
            span("a4", "p1", "hipstershop.CartService/GetCart", t_us + 2500, 3000, "client", "a1",
                 [{"key": "rpc.service", "type": "string", "value": "hipstershop.CartService"}]),
            span("a5", "p1", "opentelemetry.proto.collector.trace.v1.TraceService/Export", t_us + 50, 500, "client", None,
                 [{"key": "net.peer.name", "type": "string", "value": "jaeger.monitoring.svc.cluster.local"}]),
        ]
        return {"traceID": tid, "spans": spans, "processes": procs, "warnings": None}


class SyntheticKubectlRunner:
    """Reemplaza subprocess.run dentro de ReadOnlyKubectl en --dry-run."""

    def __init__(self, candidates=DEFAULT_CANDIDATES, t_ref: Optional[datetime] = None) -> None:
        self.candidates = list(candidates)
        self.t_ref = t_ref or datetime(2000, 1, 1, tzinfo=timezone.utc)
        self.commands: List[List[str]] = []

    def __call__(self, cmd, **kwargs) -> SimpleNamespace:
        self.commands.append(list(cmd))
        verb = cmd[1]
        rest = cmd[2:]
        if verb != "get":
            return SimpleNamespace(args=cmd, returncode=0, stdout="", stderr="")
        if "--raw" in rest:
            out = {"major": "1", "minor": "0", "gitVersion": "v0.0.0-synthetic"}
        elif "pods" in rest:
            services = ["jaeger"] if "monitoring" in rest else self.candidates + list(ALWAYS_EXCLUDED[:2])
            out = {"items": [self._pod(s) for s in services]}
        elif "svc" in rest:
            out = {"items": [self._svc(s, i) for i, s in enumerate(self.candidates + ["redis-cart"])]}
        elif "events" in rest:
            out = {"items": self._events()}
        else:
            out = {"items": []}
        return SimpleNamespace(args=cmd, returncode=0, stdout=json.dumps(out), stderr="")

    def _ts(self, offset_s: int) -> str:
        return datetime.fromtimestamp(self.t_ref.timestamp() + offset_s, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    def _pod(self, svc: str) -> Dict[str, Any]:
        name = synthetic_pods(svc, False)[0]
        return {"metadata": {"name": name, "creationTimestamp": self._ts(-86400),
                             "ownerReferences": [{"kind": "ReplicaSet", "name": name.rsplit("-", 1)[0]}]},
                "spec": {"nodeName": "synthetic-node"},
                "status": {"phase": "Running", "podIP": f"10.0.0.{10 + int(_h(svc, 6), 16) % 200}",
                           "containerStatuses": [{"name": "server", "ready": True, "restartCount": 0,
                                                  "state": {"running": {"startedAt": self._ts(-86400)}},
                                                  "lastState": {}}]}}

    def _svc(self, svc: str, i: int) -> Dict[str, Any]:
        return {"metadata": {"name": svc}, "spec": {"type": "ClusterIP", "clusterIP": f"10.96.0.{i + 10}",
                                                     "clusterIPs": [f"10.96.0.{i + 10}"],
                                                     "ports": [{"port": 8080, "targetPort": 8080, "protocol": "TCP"}]}}

    def _events(self) -> List[Dict[str, Any]]:
        evs = []
        svc = self.candidates[0] if self.candidates else "frontend"
        pod = synthetic_pods(svc, False)[0]
        for k in range(3):
            evs.append({"involvedObject": {"kind": "Pod", "name": pod}, "reason": "Pulled", "type": "Normal",
                        "message": "Container image already present on machine", "count": 1,
                        "firstTimestamp": self._ts(10 * k), "lastTimestamp": self._ts(10 * k)})
        evs.append({"involvedObject": {"kind": "Pod", "name": pod}, "reason": "Started", "type": "Normal",
                    "message": "Started container server", "count": 2,
                    "firstTimestamp": self._ts(5), "lastTimestamp": self._ts(25)})
        evs.append({"involvedObject": {"kind": "Pod", "name": "loadgenerator-abc12-xyz98"}, "reason": "Pulled",
                    "type": "Normal", "message": "x", "count": 1,
                    "firstTimestamp": self._ts(5), "lastTimestamp": self._ts(5)})
        evs.append({"involvedObject": {"kind": "Pod", "name": pod}, "reason": "Scheduled", "type": "Normal",
                    "message": "old", "count": 1,
                    "firstTimestamp": self._ts(-100000), "lastTimestamp": self._ts(-100000)})
        return evs
