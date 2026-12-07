"""Coleccion de logs en Loki (solo GET).

La recoleccion normal usa `service` + `namespace`. collect_selector permite
selectores historicos arbitrarios con el mismo pipeline de limpieza.
"""

from __future__ import annotations

from typing import Any, Dict, Iterator, List, Tuple
import json
import re

from .http import HttpError, HttpGetter
from .timeutil import Window, iso_from_ns, to_ns


class LokiError(RuntimeError):
    pass


def selector(namespace: str, service: str) -> str:
    return '{namespace=%s, service=%s}' % (json.dumps(namespace), json.dumps(service))


_PRIVATE_KEYS = r"(?:case_id|scenario(?:_id)?|escenario|fault(?:_type)?|injected_service|target_service|chaos(?:_name)?)"
_PRIVATE_FIELD = re.compile(r'(?i)(["\']?\b' + _PRIVATE_KEYS + r'\b["\']?\s*[:=]\s*)("[^"\n]*"|\'[^\'\n]*\'|[^\s,;}]+)')


def sanitize_log_line(line: str) -> str:
    """Oculta metadatos experimentales explicitos; no agrega labels de Loki.

    Conserva telemetria de aplicacion. No intenta inferir causas desde texto libre.
    """
    return _PRIVATE_FIELD.sub(lambda m: m.group(1) + '"[redacted]"', line.rstrip("\n"))


def log_volume(stats: Dict[str, Any]) -> Dict[str, Any]:
    exact = not stats["missing"] and not stats["truncated"] and stats["lines_cut_to_max_bytes"] == 0
    return {ph: {"lines": stats[key], "exacto": exact}
            for ph, key in (("PRE", "pre_lines"), ("POST", "post_lines"))}


def log_missing_signals(service: str, stats: Dict[str, Any]) -> List[Dict[str, Any]]:
    out = []
    if stats["missing"]:
        out.append({"source": "loki", "signal": "logs", "reason": "missing", "service": service,
                    "detail": "Ningun stream para el selector en el rango total exportado."})
    if stats["truncated"]:
        out.append({"source": "loki", "signal": "logs", "reason": "truncated", "service": service,
                    "detail": f"Se alcanzo el tope de {stats['max_lines_per_service']} lineas; faltan lineas posteriores."})
    return out


class LokiCollector:
    def __init__(self, http: HttpGetter, base_url: str, namespace: str,
                 page_size: int = 1000, max_lines_per_service: int = 20000,
                 max_line_bytes: int = 8192) -> None:
        if page_size <= 0 or max_lines_per_service <= 0 or max_line_bytes <= 0:
            raise ValueError("page_size, max_lines_per_service y max_line_bytes deben ser > 0")
        self.http = http
        self.base = base_url.rstrip("/")
        self.ns = namespace
        self.page_size = page_size
        self.max_lines = max_lines_per_service
        self.max_line_bytes = max_line_bytes

    def build_info(self) -> Dict[str, Any]:
        try:
            return self.http.get_json(f"{self.base}/loki/api/v1/status/buildinfo")
        except HttpError as exc:
            return {"error": str(exc)}

    def _page(self, query: str, start_ns: int, end_ns: int, limit: int):
        try:
            body = self.http.get_json(f"{self.base}/loki/api/v1/query_range", {
                "query": query, "start": str(start_ns), "end": str(end_ns),
                "limit": str(limit), "direction": "forward",
            })
        except HttpError as exc:
            raise LokiError(str(exc)) from exc
        if not isinstance(body, dict) or body.get("status") != "success":
            raise LokiError(f"Respuesta inesperada de Loki: {str(body)[:300]}")
        data = body.get("data", {})
        if data.get("resultType") != "streams":
            raise LokiError(f"Loki devolvio resultType={data.get('resultType')!r}, se esperaba 'streams'")
        entries = []
        streams = data.get("result", [])
        for stream in streams:
            labels = stream.get("stream", {})
            for ts, line in stream.get("values", []):
                entries.append((int(ts), labels, line))
        entries.sort(key=lambda e: e[0])
        return entries, {tuple(sorted(stream.get("stream", {}).items())) for stream in streams}

    def collect_service(self, service: str, window: Window) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
        return self.collect_selector(selector(self.ns, service), window, service)

    def collect_selector(self, query: str, window: Window, service: str = "") -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
        """Solo logs: selector arbitrario, ventana exacta y limites del colector.

        service es solo identidad de salida; nunca se inserta en la consulta.
        Un rango puede tener streams aunque una de sus fases no tenga lineas.
        """
        q = query
        start_ns = to_ns(window.start)
        end_ns = to_ns(window.end) + 1  # `end` de Loki es exclusivo
        cursor = start_ns
        seen_at_cursor: set = set()
        out: List[Dict[str, Any]] = []
        pages = 0
        truncated = False
        lines_cut = 0
        streams_seen = set()
        seen = set()
        def entry_key(ts, labels, line):
            return ts, tuple(sorted(labels.items())), line
        while True:
            remaining = self.max_lines - len(out)
            if remaining <= 0:
                # Tope alcanzado justo en una frontera de pagina: comprobar si queda algo mas.
                probe, streams = self._page(q, cursor, end_ns, len(seen_at_cursor) + 1)
                streams_seen.update(streams)
                pages += 1
                truncated = any(
                    entry_key(ts, lb, ln) not in seen
                    for ts, lb, ln in probe)
                break
            # Pedimos una linea extra para detectar truncamiento por el tope total.
            limit = len(seen_at_cursor) + min(self.page_size, remaining + 1)
            page, streams = self._page(q, cursor, end_ns, limit)
            streams_seen.update(streams)
            pages += 1
            new = []
            for ts, labels, line in page:
                key = entry_key(ts, labels, line)
                if key in seen:
                    continue  # duplicado en la frontera de pagina
                seen.add(key)
                new.append((ts, labels, line, key))
            for ts, labels, line, key in new:
                if len(out) >= self.max_lines:
                    truncated = True
                    break
                raw = sanitize_log_line(line)
                cut = False
                if len(raw.encode("utf-8")) > self.max_line_bytes:
                    raw = raw.encode("utf-8")[: self.max_line_bytes].decode("utf-8", "ignore")
                    cut = True
                    lines_cut += 1
                out.append({
                    "ts": iso_from_ns(ts),
                    "ts_ns": str(ts),
                    "phase": ("PRE" if ts < to_ns(window.t_inject) else "POST"),
                    "service": service,
                    "pod": labels.get("pod"),
                    "container": labels.get("container"),
                    "level": labels.get("detected_level") or labels.get("level"),
                    "line": raw,
                    **({"line_truncated": True} if cut else {}),
                })
            if truncated or len(page) < limit:
                break
            if not new:
                raise LokiError("Pagina llena sin avance; no se omiten timestamps silenciosamente")
            last_ts = page[-1][0]
            if last_ts != cursor:
                seen_at_cursor = set()
            cursor = last_ts
            seen_at_cursor |= {k for t, _, _, k in new if t == last_ts}
        stats = {
            "service": service,
            "streams": len(streams_seen),
            "missing": not streams_seen,
            "query": q,
            "lines": len(out),
            "pages": pages,
            "page_size": self.page_size,
            "max_lines_per_service": self.max_lines,
            "truncated": truncated,
            "lines_cut_to_max_bytes": lines_cut,
            "pre_lines": sum(1 for e in out if e["phase"] == "PRE"),
            "post_lines": sum(1 for e in out if e["phase"] == "POST"),
        }
        return out, stats


def iter_jsonl(entries: List[Dict[str, Any]]) -> Iterator[Dict[str, Any]]:
    yield from sorted(entries, key=lambda e: (int(e["ts_ns"]), e["service"]))
