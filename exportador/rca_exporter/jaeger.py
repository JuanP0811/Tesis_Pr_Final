"""Agregados de trazas desde Jaeger (solo GET). Nunca se escriben spans crudos.

Antes de recolectar se hace una llamada de prueba real (`probe_api`) para
verificar que el endpoint acepta los parametros que usamos (`service`, `start`,
`end` en microsegundos, `limit`) y devuelve el formato esperado. Si no, se falla
con un mensaje claro.
"""

from __future__ import annotations

import math
from collections import defaultdict
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from .constants import ALWAYS_EXCLUDED, PHASE_POST, PHASE_PRE, TRACE_EMITTERS, TRACE_NON_EMITTERS
from .http import HttpError, HttpGetter
from .identity import service_from_host, service_from_rpc
from .timeutil import Window, to_us

ENTRY = "__root__"


class JaegerApiError(RuntimeError):
    pass


def percentile(sorted_vals: List[float], q: float) -> Optional[float]:
    """Percentil con interpolacion lineal (igual a numpy 'linear')."""
    if not sorted_vals:
        return None
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    pos = (len(sorted_vals) - 1) * q
    lo, hi = math.floor(pos), math.ceil(pos)
    if lo == hi:
        return sorted_vals[lo]
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (pos - lo)


def _tags(span: Dict[str, Any]) -> Dict[str, Any]:
    return {t.get("key"): t.get("value") for t in span.get("tags", []) or []}


def _is_error(tags: Dict[str, Any]) -> bool:
    if tags.get("error") in (True, "true"):
        return True
    if str(tags.get("otel.status_code", "")).upper() == "ERROR":
        return True
    code = tags.get("rpc.grpc.status_code")
    try:
        if code is not None and int(code) != 0:
            return True
    except (TypeError, ValueError):
        pass
    try:
        if int(tags.get("http.status_code") or tags.get("http.response.status_code") or 0) >= 500:
            return True
    except (TypeError, ValueError):
        pass
    return False


class JaegerCollector:
    def __init__(self, http: HttpGetter, base_url: str, chunk_seconds: int = 60,
                 limit_per_chunk: int = 1000) -> None:
        self.http = http
        self.base = base_url.rstrip("/")
        self.chunk_seconds = chunk_seconds
        self.limit = limit_per_chunk
        self.api_services: List[str] = []

    def _get(self, path: str, params=None) -> Any:
        try:
            return self.http.get_json(f"{self.base}{path}", params)
        except HttpError as exc:
            raise JaegerApiError(
                f"Jaeger no respondio como se esperaba en GET {path}: {exc}. "
                "Verifique --jaeger-url (puerto de la UI/query, normalmente 16686)."
            ) from exc

    def probe_api(self, window: Window) -> Dict[str, Any]:
        """Llamada de prueba real. Lanza JaegerApiError si el formato no es el esperado."""
        body = self._get("/api/services")
        if not isinstance(body, dict) or not isinstance(body.get("data"), list):
            raise JaegerApiError(
                "GET /api/services no devolvio {'data': [...]}. El API de Jaeger desplegado no "
                f"coincide con el formato esperado. Respuesta: {str(body)[:300]}")
        self.api_services = [str(s) for s in body["data"]]
        # Parametros invalidos deben rechazarse (si no, el API ignora parametros y no es fiable).
        try:
            self.http.get_json(f"{self.base}/api/traces", {"service": "__probe__", "start": "no-num", "limit": "1"})
            rejected = False
        except HttpError as exc:
            rejected = exc.status == 400
        if not rejected:
            raise JaegerApiError(
                "GET /api/traces acepto un 'start' no numerico: no se puede confiar en que el API "
                "respete los parametros start/end. Abortando.")
        probe_service = next((s for s in TRACE_EMITTERS if s in self.api_services), None)
        result = {"api": "jaeger-query HTTP /api (formato JSON de la UI)",
                  "services_reported": self.api_services, "probe_service": probe_service,
                  "time_filter_verified": None}
        if probe_service is None:
            return result
        s_us, e_us = to_us(window.start), to_us(window.end)
        body = self._get("/api/traces", {"service": probe_service, "start": s_us, "end": e_us, "limit": 5})
        if not isinstance(body, dict) or "data" not in body or (body["data"] is not None and not isinstance(body["data"], list)):
            raise JaegerApiError(f"GET /api/traces no devolvio {{'data': [...]}}: {str(body)[:300]}")
        if body.get("errors"):
            raise JaegerApiError(f"GET /api/traces devolvio errores: {body['errors']}")
        traces = body["data"] or []
        for t in traces:
            if not isinstance(t, dict) or "spans" not in t or "processes" not in t:
                raise JaegerApiError("Las trazas no tienen 'spans'/'processes': formato inesperado.")
            # Al menos un span del servicio pedido debe caer dentro de [start, end] (+holgura 1s).
            ok = False
            for sp in t["spans"]:
                proc = t["processes"].get(sp.get("processID"), {})
                if proc.get("serviceName") == probe_service:
                    st = int(sp.get("startTime", -1))
                    if s_us - 1_000_000 <= st <= e_us + 1_000_000:
                        ok = True
            if not ok:
                raise JaegerApiError(
                    "Jaeger devolvio trazas fuera de la ventana pedida: el API no respeta start/end "
                    "(en microsegundos). Abortando para no mezclar datos de otra ventana.")
        result["time_filter_verified"] = bool(traces)
        result["probe_traces"] = len(traces)
        return result

    def fetch_traces(self, service: str, window: Window, sink: "TraceAggregator") -> Dict[str, Any]:
        """Recorre la ventana en tramos de `chunk_seconds` con `limit` por tramo y
        entrega cada traza NUEVA (por traceID) al agregador; no se guardan trazas."""
        s_us, e_us = to_us(window.start), to_us(window.end)
        step = self.chunk_seconds * 1_000_000
        chunks = truncated_chunks = returned = 0
        cur = s_us
        while cur < e_us:
            nxt = min(cur + step, e_us)
            body = self._get("/api/traces", {"service": service, "start": cur, "end": nxt, "limit": self.limit})
            if not isinstance(body, dict) or body.get("errors"):
                raise JaegerApiError(f"Jaeger devolvio errores para {service}: {str(body)[:300]}")
            data = body.get("data") or []
            chunks += 1
            returned += len(data)
            if len(data) >= self.limit:
                truncated_chunks += 1
            for t in data:
                sink.add_trace(t)
            cur = nxt
        return {"service": service, "chunks": chunks, "truncated_chunks": truncated_chunks,
                "traces_returned": returned, "limit_per_chunk": self.limit,
                "chunk_seconds": self.chunk_seconds, "truncated": truncated_chunks > 0}


def _merge_processes(t: dict) -> Dict[str, str]:
    return {pid: p.get("serviceName", "unknown") for pid, p in (t.get("processes") or {}).items()}


def extract_calls(trace: dict, ip_map: Dict[str, str]) -> Iterable[Tuple[str, str, str, float, bool, int]]:
    """Genera (origen, destino, operacion, duracion_ms, error, start_us) por llamada.

    - Span cliente: origen = su servicio; destino = servicio del span hijo en otro
      servicio si existe, si no se infiere por rpc.service / net.peer.name / IP.
    - Span servidor sin padre en la traza: raiz (__root__ -> servicio): entrada externa o contexto no propagado.
    - Span servidor cuyo padre es de otro servicio y NO es cliente: arista desde el padre.
    """
    procs = _merge_processes(trace)
    spans = trace.get("spans") or []
    by_id = {s.get("spanID"): s for s in spans}
    children: Dict[str, List[dict]] = defaultdict(list)
    parent_of: Dict[str, Optional[str]] = {}
    for s in spans:
        pid = None
        for r in s.get("references") or []:
            if r.get("refType") == "CHILD_OF" and r.get("traceID") == s.get("traceID"):
                pid = r.get("spanID")
                break
        if pid is None:
            for r in s.get("references") or []:
                pid = r.get("spanID")
                break
        parent_of[s.get("spanID")] = pid
        if pid:
            children[pid].append(s)

    def svc(s):
        return procs.get(s.get("processID"), "unknown")

    for s in spans:
        tags = _tags(s)
        kind = str(tags.get("span.kind", "")).lower()
        me = svc(s)
        op = s.get("operationName", "")
        dur = float(s.get("duration", 0)) / 1000.0
        st = int(s.get("startTime", 0))
        err = _is_error(tags)
        if kind in ("client", "producer"):
            target = None
            for c in children.get(s.get("spanID"), []):
                if svc(c) != me:
                    target = svc(c)
                    break
            host = tags.get("peer.service") or tags.get("net.peer.name") or tags.get("server.address")
            if target is None:
                # 1) nombre de host (no IP); 2) rpc.service; 3) IP de cluster/pod
                target = service_from_host(host)
            if target is None:
                target = service_from_rpc(tags.get("rpc.service"))
            if target is None:
                ip = tags.get("net.peer.ip") or tags.get("network.peer.address") or (host if host and str(host)[0].isdigit() else None)
                if ip:
                    target = ip_map.get(str(ip).split(":")[0])
            yield me, target or "unknown", op, dur, err, st
        elif kind in ("server", "consumer") or kind == "":
            pid = parent_of.get(s.get("spanID"))
            parent = by_id.get(pid) if pid else None
            if parent is None:
                if kind in ("server", "consumer"):
                    yield ENTRY, me, op, dur, err, st
            elif svc(parent) != me:
                pkind = str(_tags(parent).get("span.kind", "")).lower()
                if pkind not in ("client", "producer"):
                    yield svc(parent), me, op, dur, err, st


class TraceAggregator:
    """Acumula llamadas (no spans) de trazas unicas por traceID."""

    def __init__(self, window: Window, candidates: Iterable[str], ip_map: Dict[str, str]) -> None:
        self.window = window
        self.cand: Set[str] = set(candidates)
        self.ip_map = ip_map
        self.seen: Set[str] = set()
        self.groups: Dict[Tuple[str, str, str, str], List[Tuple[float, bool]]] = defaultdict(list)
        self.excluded_calls = 0
        self.out_of_window = 0
        self.duplicates = 0

    def add_trace(self, trace: dict) -> bool:
        tid = trace.get("traceID")
        if not tid or tid in self.seen:
            self.duplicates += 1
            return False
        self.seen.add(tid)
        for src, dst, op, dur, err, st in extract_calls(trace, self.ip_map):
            # Se descartan (y se cuentan) llamadas que tocan un servicio excluido
            # (p.ej. exportacion de telemetria a jaeger) o sin ningun extremo candidato.
            if src in ALWAYS_EXCLUDED or dst in ALWAYS_EXCLUDED or (src not in self.cand and dst not in self.cand):
                self.excluded_calls += 1
                continue
            phase = self.window.phase_of_epoch(st / 1e6)
            if phase is None:
                self.out_of_window += 1
                continue
            self.groups[(src, dst, op, phase)].append((dur, err))
        return True

    def result(self) -> Dict[str, Any]:
        r = _finalize(self.groups)
        r.update({"unique_traces": len(self.seen), "excluded_non_candidate_calls": self.excluded_calls,
                  "calls_outside_window": self.out_of_window})
        return r


def aggregate(traces: Iterable[dict], window: Window, candidates: Iterable[str],
              ip_map: Dict[str, str]) -> Dict[str, Any]:
    agg = TraceAggregator(window, candidates, ip_map)
    for t in traces:
        agg.add_trace(t)
    return agg.result()


def _finalize(groups) -> Dict[str, Any]:
    edges: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
    for (src, dst, op, phase), vals in groups.items():
        e = edges.setdefault((src, dst, op), {"source": src, "target": dst, "operation": op,
                                              PHASE_PRE: None, PHASE_POST: None})
        durs = sorted(v[0] for v in vals)
        e[phase] = {
            "count": len(vals),
            "error_count": sum(1 for v in vals if v[1]),
            "p50_ms": round(percentile(durs, 0.5), 3),
            "p90_ms": round(percentile(durs, 0.9), 3),
        }
    for e in edges.values():
        for ph in (PHASE_PRE, PHASE_POST):
            if e[ph] is None:
                e[ph] = {"count": 0, "error_count": 0, "p50_ms": None, "p90_ms": None}
    return {"edges": sorted(edges.values(), key=lambda e: (e["source"], e["target"], e["operation"]))}


def service_status(candidates: Iterable[str], api_services: List[str], traces_by_service: Dict[str, int]) -> Dict[str, Dict[str, Any]]:
    out = {}
    for s in candidates:
        if s in TRACE_NON_EMITTERS or s not in TRACE_EMITTERS:
            out[s] = {"status": "unavailable",
                      "reason": "El servicio no emite spans (no instrumentado). No interpretar como 'normal'."}
        elif s not in api_services:
            out[s] = {"status": "no_data", "reason": "Jaeger no reporta este servicio en /api/services."}
        elif traces_by_service.get(s, 0) == 0:
            out[s] = {"status": "no_data", "reason": "Sin trazas recuperadas; no demuestra ausencia de actividad."}
        else:
            out[s] = {"status": "available", "traces_fetched": traces_by_service[s]}
    return out
