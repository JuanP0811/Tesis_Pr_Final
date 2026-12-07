"""Orquestacion de la exportacion de un caso."""

from __future__ import annotations

import hashlib
import logging
import os
import platform
import re
import sys
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import k8s as k8smod
from .constants import (ALWAYS_EXCLUDED, DEFAULT_CANDIDATES, EXPORTER_NAME, EXPORTER_VERSION,
                        MANIFEST_FILE, PHASE_POST, PHASE_PRE, TRACE_EMITTERS, TRACE_NON_EMITTERS)
from .http import HttpError
from .identity import validate_service_name
from .jaeger import JaegerApiError, JaegerCollector, TraceAggregator, service_status
from .k8s import K8sCollector
from .kube import KubectlError, ReadOnlyKubectl
from .loki import LokiCollector, iter_jsonl, log_volume, log_missing_signals
from .prometheus import PrometheusCollector, PromError
from .timeutil import Window, iso
from .topology import load_topology
from .window_check import evaluate as evaluate_window
from .window_check import evaluate_intervals
from .writer import AtomicCaseDir, dumps, jsonl_bytes

log = logging.getLogger("rca_exporter")

CASE_ID_RE = re.compile(r"^case-[a-z0-9]{4,32}$")


class PreflightError(RuntimeError):
    pass


@dataclass
class Config:
    case_id: str
    t_inject: datetime
    pre_seconds: int = 720
    post_seconds: int = 720
    candidates: List[str] = field(default_factory=lambda: list(DEFAULT_CANDIDATES))
    topology_file: str = ""
    output_dir: str = "runs"
    overwrite: bool = False
    prometheus_url: str = "http://localhost:9090"
    loki_url: str = "http://localhost:3100"
    jaeger_url: str = "http://localhost:16686"
    namespace: str = "online-boutique"
    kube_context: Optional[str] = "docker-desktop"
    kubectl_binary: str = "kubectl"
    other_injections: Optional[List[datetime]] = None
    allow_unknown_window_cleanliness: bool = False
    loki_page_size: int = 1000
    loki_max_lines_per_service: int = 20000
    loki_max_line_bytes: int = 8192
    jaeger_chunk_seconds: int = 30
    jaeger_limit_per_chunk: int = 300
    jaeger_memory_guard: float = 0.7
    prom_step_seconds: int = 15
    prom_rate_window: str = "1m"
    http_timeout: float = 60.0
    events_ttl_seconds: int = 3600
    dry_run: bool = False
    other_intervals: Optional[List[Tuple[datetime, Optional[datetime]]]] = None
    window_margin_seconds: int = 120
    assumed_fault_duration_seconds: int = 360


def validate_config(cfg: Config) -> List[str]:
    """Valida y normaliza. Devuelve candidatos efectivos (sin excluidos)."""
    if not CASE_ID_RE.match(cfg.case_id):
        raise ValueError(f"--case-id invalido {cfg.case_id!r}: debe ser 'case-' + 4..32 [a-z0-9] (anonimo)")
    if cfg.pre_seconds <= 0 or cfg.post_seconds <= 0:
        raise ValueError("--pre-seconds y --post-seconds deben ser > 0")
    if cfg.window_margin_seconds < 0 or cfg.assumed_fault_duration_seconds < 0:
        raise ValueError("--window-margin-seconds y --assumed-fault-duration-seconds deben ser >= 0")
    if not 0 < cfg.jaeger_memory_guard <= 1:
        raise ValueError("--jaeger-memory-guard debe estar en (0, 1]")
    if not cfg.topology_file:
        raise ValueError("--topology-file es obligatorio")
    cands = []
    for s in cfg.candidates:
        s = validate_service_name(s.strip())
        if s in ALWAYS_EXCLUDED:
            log.warning("Servicio %s esta siempre excluido de los candidatos; se ignora.", s)
            continue
        if s not in cands:
            cands.append(s)
    if not cands:
        raise ValueError("La lista de candidatos quedo vacia")
    return cands


def preflight(http, cfg: Config) -> Dict[str, Any]:
    checks = {
        "prometheus": (cfg.prometheus_url.rstrip("/") + "/-/ready", 9090, "svc/<prometheus-service> 9090:9090"),
        "loki": (cfg.loki_url.rstrip("/") + "/ready", 3100, "svc/<loki-service> 3100:3100"),
    }
    failures, ok = [], {}
    for name, (url, port, pf) in checks.items():
        t0 = time.monotonic()
        try:
            http.get_text(url, timeout_s=min(cfg.http_timeout, 10))
            ok[name] = {"url": url, "ok": True, "latency_ms": round((time.monotonic() - t0) * 1000, 1)}
        except HttpError as exc:
            failures.append(f"  - {name}: {url} no responde ({exc}).\n"
                            f"    Levante el port-forward, p.ej.: kubectl port-forward -n <namespace> {pf}\n"
                            f"    o pase --{name}-url con la URL correcta.")
    if failures:
        raise PreflightError("Verificacion previa fallida; no se exporto nada:\n" + "\n".join(failures)
                             + "\nVea README.md, seccion 'Port-forwards'.")
    return ok


def _sha_file_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def run_export(cfg: Config, http, kubectl: ReadOnlyKubectl,
               now_fn: Callable[[], datetime] = lambda: datetime.now(timezone.utc)) -> Dict[str, Any]:
    t_start = time.monotonic()
    started_at = now_fn()
    timings: Dict[str, float] = {}

    def lap(name: str, t0: float) -> None:
        timings[name] = round(time.monotonic() - t0, 3)

    candidates = validate_config(cfg)
    window = Window(cfg.t_inject, cfg.pre_seconds, cfg.post_seconds)
    # 1) ventana_limpia: falla ANTES de tocar nada si no se puede comprobar
    # Intervalos explicitos (incluso []) tienen prioridad sobre instantes v1.
    if cfg.other_intervals is not None:
        cleanliness = evaluate_intervals(
            window, cfg.other_intervals, cfg.allow_unknown_window_cleanliness,
            window_margin_seconds=cfg.window_margin_seconds,
            assumed_fault_duration_seconds=cfg.assumed_fault_duration_seconds)
    else:
        cleanliness = evaluate_window(window, cfg.other_injections, cfg.allow_unknown_window_cleanliness)
    topo = load_topology(cfg.topology_file, candidates)
    topo_raw = topo.pop("_raw_bytes")

    missing: List[Dict[str, Any]] = []
    caveats: List[Dict[str, Any]] = []
    truncation: Dict[str, Any] = {}

    def miss(source, signal, reason, service=None, phase=None, detail=None):
        d = {"source": source, "signal": signal, "reason": reason}
        if service:
            d["service"] = service
        if phase:
            d["phase"] = phase
        if detail:
            d["detail"] = detail
        missing.append(d)

    # 2) Verificacion previa de endpoints
    t0 = time.monotonic()
    pre = preflight(http, cfg)
    lap("preflight", t0)

    if window.end > started_at:
        miss("all", "window", "window_not_finished",
             detail=f"La ventana termina en {iso(window.end)} y la exportacion empezo en {iso(started_at)}: datos incompletos.")

    # El sondeo de trazas tambien queda protegido por memoria y snapshots.
    jaeger = JaegerCollector(http, cfg.jaeger_url, cfg.jaeger_chunk_seconds, cfg.jaeger_limit_per_chunk)

    prom = PrometheusCollector(http, cfg.prometheus_url, cfg.namespace, cfg.prom_step_seconds, cfg.prom_rate_window)
    loki = LokiCollector(http, cfg.loki_url, cfg.namespace, cfg.loki_page_size,
                         cfg.loki_max_lines_per_service, cfg.loki_max_line_bytes)
    k8s = K8sCollector(kubectl)

    # 4) Kubernetes (solo lectura via wrapper)
    t0 = time.monotonic()
    snapshot_time = now_fn()
    k8s_state: Dict[str, Any] = {"snapshot_time": iso(snapshot_time), "namespace": cfg.namespace,
                                 "window": window.as_dict()}
    svc_json = pods_json = events_json = None
    kube_errors = {}
    for name, fn in (("services", k8s.services), ("pods", k8s.pods), ("events", k8s.events)):
        try:
            val = fn()
            if name == "services":
                svc_json = val
            elif name == "pods":
                pods_json = val
            else:
                events_json = val
        except (KubectlError, ValueError) as exc:
            kube_errors[name] = str(exc)
            miss("kubectl", name, "kubectl_error", detail=str(exc)[:500])
    kube_version = k8s.server_version()
    pods_summary = k8smod.summarize_pods(pods_json, candidates, window) if pods_json else {"pods": []}
    k8s_state["pods"] = pods_summary.get("pods", [])
    k8s_state["pods_note"] = ("Estado de pods = snapshot en snapshot_time (kubectl no guarda historial). "
                              "Para el estado DENTRO de la ventana use metrics.json (kube-state-metrics con *_over_time).")
    if events_json is not None:
        ev = k8smod.group_events(events_json, candidates, window)
        k8s_state["events_grouped"] = ev["groups"]
        k8s_state["events_stats"] = {"groups": len(ev["groups"]), "outside_window": ev["events_outside_window"],
                                     "non_candidate": ev["events_non_candidate"],
                                     "events_ttl_seconds_assumed": cfg.events_ttl_seconds}
    else:
        k8s_state["events_grouped"] = []
    age = (snapshot_time - window.start).total_seconds()
    if age > cfg.events_ttl_seconds:
        miss("kubectl", "events", "events_possibly_expired",
             detail=f"El inicio de la ventana es {int(age)}s anterior a la exportacion (> TTL de eventos "
                    f"{cfg.events_ttl_seconds}s): los eventos mas antiguos pueden haber sido purgados por el API server.")
    caveats.append({"source": "kubectl", "signal": "pods",
                    "note": "k8s_state.pods es un snapshot al exportar, no el estado durante la ventana."})
    for svc in candidates:
        if not any(p["service"] == svc for p in k8s_state["pods"]) and pods_json is not None:
            miss("kubectl", "pods", "no_pod_at_snapshot", service=svc)
    ip_table = k8smod.ip_table(svc_json or {"items": []}, candidates, pods_summary)
    if svc_json is None:
        miss("kubectl", "services", "ip_table_unavailable")
    ip_map = k8smod.flat_ip_map(ip_table)
    lap("kubectl", t0)

    # 5) Prometheus
    t0 = time.monotonic()
    metrics: Dict[str, Any] = {"window": window.as_dict(), "namespace": cfg.namespace,
                               "step_seconds": cfg.prom_step_seconds, "rate_window": cfg.prom_rate_window,
                               "identity_rule": "pod =~ ^<servicio>-[a-z0-9]+-[a-z0-9]+$ (nunca container)",
                               "services": {}, "log_volume": {}}
    for svc in candidates:
        try:
            m = prom.collect_service(svc, window)
        except PromError as exc:
            miss("prometheus", "all", "query_error", service=svc, detail=str(exc)[:500])
            continue
        metrics["services"][svc] = m
        if not m["pods"]:
            miss("prometheus", "all", "no_pod_series_in_window", service=svc)
            continue
        for name, series in m["series"].items():
            if not series:
                miss("prometheus", name, "no_series_in_window", service=svc)
                continue
            for ph in (PHASE_PRE, PHASE_POST):
                if all(s["summary"][ph]["n"] == 0 for s in series):
                    miss("prometheus", name, "no_points_in_phase", service=svc, phase=ph)
        if not any(m["over_time"]["limits"].values()):
            miss("prometheus", "limits", "no_series_in_window", service=svc)
    metrics["queries_count"] = len(prom.queries_run)
    lap("prometheus", t0)

    # 6) Loki
    t0 = time.monotonic()
    all_logs: List[Dict[str, Any]] = []
    loki_stats: Dict[str, Any] = {}
    for svc in candidates:
        try:
            entries, st = loki.collect_service(svc, window)
        except Exception as exc:  # LokiError / HttpError
            miss("loki", "logs", "query_error", service=svc, detail=str(exc)[:500])
            continue
        loki_stats[svc] = st
        all_logs.extend(entries)
        missing.extend(log_missing_signals(svc, st))
        metrics["log_volume"][svc] = log_volume(st)
    truncation["loki"] = {s: {"truncated": v["truncated"], "lines": v["lines"],
                              "lines_cut_to_max_bytes": v["lines_cut_to_max_bytes"]} for s, v in loki_stats.items()}
    lap("loki", t0)

    # 7) Jaeger
    t0 = time.monotonic()
    sink = TraceAggregator(window, candidates, ip_map)
    per_service_count: Dict[str, int] = {}
    jaeger_stats: Dict[str, Any] = {}
    memory_guard = prom.jaeger_memory(now_fn().timestamp(), cfg.jaeger_memory_guard)
    metrics["queries_count"] = len(prom.queries_run)
    if memory_guard["unknown"]:
        miss("prometheus", "jaeger_memory", "jaeger_memory_unknown", detail=memory_guard)
        jaeger.chunk_seconds, jaeger.limit = 30, 300
    if memory_guard["blocked"]:
        miss("jaeger", "traces", "jaeger_memory_guard", detail=memory_guard)

    def jaeger_snapshot():
        try:
            return {"observed_at": iso(now_fn()), **k8s.jaeger_state()}
        except (KubectlError, ValueError) as exc:
            miss("kubectl", "jaeger_state", "kubectl_error", detail=str(exc)[:500])
            return {"observed_at": iso(now_fn()), "error": str(exc)[:500]}

    before = jaeger_snapshot()
    jaeger_probe = {"skipped": True, "reason": "jaeger_memory_guard"}
    probe_error = None
    if not memory_guard["blocked"]:
        try:
            jaeger_probe = jaeger.probe_api(window)
        except JaegerApiError as exc:
            probe_error = exc
            miss("jaeger", "traces", "query_error", detail=str(exc)[:500])
            jaeger_probe = {"error": str(exc)[:500]}
    for svc in candidates if not memory_guard["blocked"] and probe_error is None else []:
        if svc not in TRACE_EMITTERS or svc not in jaeger.api_services:
            continue
        try:
            st = jaeger.fetch_traces(svc, window, sink)
        except JaegerApiError as exc:
            # Fallo a mitad de la coleccion (p.ej. el backend se reinicio): no se aborta,
            # se registra y los agregados quedan marcados como parciales.
            miss("jaeger", "traces", "query_error", service=svc, detail=str(exc)[:500])
            jaeger_stats[svc] = {"truncated": True, "truncated_chunks": None, "error": str(exc)[:300]}
            continue
        jaeger_stats[svc] = st
        per_service_count[svc] = st["traces_returned"]
        if st["truncated"]:
            miss("jaeger", "traces", "truncated", service=svc,
                 detail=f"{st['truncated_chunks']} de {st['chunks']} tramos alcanzaron limit={st['limit_per_chunk']}.")
    after = jaeger_snapshot()
    state_known = "error" not in before and "error" not in after
    restarted = state_known and before["pods"] != after["pods"]
    if restarted:
        miss("jaeger", "traces", "jaeger_restarted_during_export", detail={"before": before, "after": after})
    if probe_error is not None and not restarted:
        raise probe_error
    agg = sink.result()
    status = service_status(candidates, jaeger.api_services, per_service_count)
    if memory_guard["blocked"]:
        status = {s: {"status": "unavailable", "reason": "jaeger_memory_guard"} for s in candidates}
    elif restarted:
        for s in per_service_count:
            status[s] = {"status": "partial", "reason": "jaeger_restarted_during_export"}
    emitters_queried = [s for s in per_service_count]
    if emitters_queried and all(per_service_count[s] == 0 for s in emitters_queried):
        miss("jaeger", "traces", "no_traces_any_service",
             detail="Ningun servicio instrumentado tiene trazas en la ventana. Causa probable: retencion "
                    "o reinicio del backend de trazas (con almacenamiento en memoria un reinicio borra todo); "
                    "no interpretar como ausencia de trafico.")
    for svc, s in status.items():
        if s["status"] != "available":
            miss("jaeger", "traces", s["status"], service=svc, detail=s["reason"])
    traces_agg = {
        "window": window.as_dict(),
        "aggregation": "por (origen, destino, operacion) y fase; duracion en ms; percentiles con interpolacion lineal",
        "raw_spans_included": False,
        "available": not memory_guard["blocked"] and probe_error is None,
        "partial": restarted or not state_known or any(v["truncated"] for v in jaeger_stats.values()),
        "reliable": not (memory_guard["blocked"] or restarted or not state_known or probe_error is not None
                         or any(v["truncated"] for v in jaeger_stats.values())),
        "unique_traces": agg["unique_traces"],
        "traces_returned_per_service": per_service_count,
        "service_trace_status": status,
        "edges": agg["edges"],
        "excluded_non_candidate_calls": agg["excluded_non_candidate_calls"],
        "calls_outside_window": agg["calls_outside_window"],
        "topology": {"source_sha256": _sha_file_bytes(topo_raw), **topo},
        "notes": [
            "La ausencia de trazas nunca demuestra ausencia de actividad.",
            "Status 'unavailable' indica falta de instrumentacion o consulta omitida por la proteccion; "
            "revise reason. Los no instrumentados pueden aparecer como DESTINO de spans cliente.",
            "'__root__' agrupa spans servidor sin padre en la traza: entrada externa o servicio que no "
            "propaga el contexto. En ese caso la misma llamada puede verse tambien como arista cliente "
            "desde el llamador (no sumar ambas).",
        ],
    }
    truncation["jaeger"] = {s: {"truncated": v["truncated"], "truncated_chunks": v["truncated_chunks"]}
                            for s, v in jaeger_stats.items()}
    lap("jaeger", t0)

    missing_doc = {
        "case_id": cfg.case_id,
        "window": window.as_dict(),
        "missing": missing,
        "caveats": caveats,
        "summary": _missing_summary(missing),
    }

    # 8) Escritura atomica
    t0 = time.monotonic()
    with AtomicCaseDir(cfg.output_dir, cfg.case_id, cfg.overwrite) as w:
        w.write("metrics.json", dumps(metrics))
        w.write("logs.jsonl", jsonl_bytes(iter_jsonl(all_logs)))
        w.write("traces_agg.json", dumps(traces_agg))
        w.write("k8s_state.json", dumps(k8s_state))
        w.write("ip_to_service.json", dumps(ip_table))
        w.write("missing_signals.json", dumps(missing_doc))
        lap("write", t0)
        timings["total"] = round(time.monotonic() - t_start, 3)
        manifest = {
            "case_id": cfg.case_id,
            "exporter": {"name": EXPORTER_NAME, "version": EXPORTER_VERSION},
            "dry_run": cfg.dry_run,
            "ventana_limpia": cleanliness["ventana_limpia"],
            "criterio_version": cleanliness["criterio_version"],
            "ventana_limpia_detalle": cleanliness,
            "times": {"export_started_at": iso(started_at), "export_finished_at": iso(now_fn()),
                      "k8s_snapshot_time": iso(snapshot_time), **window.as_dict()},
            "durations_s": timings,
            "parameters": _params(cfg, candidates),
            "tool_versions": {
                "python": sys.version.split()[0],
                "platform": platform.platform(),
                "prometheus": prom.build_info(),
                "loki": loki.build_info(),
                "jaeger": {"api": jaeger_probe.get("api"), "services_reported": jaeger_probe.get("services_reported"),
                           "version": "no expuesto por el API de consulta"},
                "kubernetes_server": kube_version,
                "kubectl_client": "no recolectado: el wrapper solo permite get/describe/logs (no 'version')",
            },
            "preflight": pre,
            "jaeger_probe": {k: v for k, v in jaeger_probe.items() if k != "services_reported"},
            "jaeger_memory": memory_guard,
            "jaeger_state": {"before": before, "after": after,
                             "restarted_during_export": restarted if state_known else None,
                             "collection_attempted": not memory_guard["blocked"]},
            "truncation": truncation,
            "any_truncated": any(v.get("truncated") for d in truncation.values() for v in d.values()),
            "limits": {
                "loki_page_size": cfg.loki_page_size, "loki_max_lines_per_service": cfg.loki_max_lines_per_service,
                "loki_max_line_bytes": cfg.loki_max_line_bytes, "jaeger_chunk_seconds": jaeger.chunk_seconds,
                "jaeger_limit_per_chunk": jaeger.limit,
            },
            "http": {"requests": getattr(http, "request_count", None), "bytes_received": getattr(http, "bytes_received", None)},
            "kubectl_commands": [" ".join(c[1:2] + [a for a in c[2:]]) for c in kubectl.calls],
            "topology_file_sha256": _sha_file_bytes(topo_raw),
            "files": dict(w.files),
            "hash_algorithm": "sha256",
        }
        w.write(MANIFEST_FILE, dumps(manifest), record=False)
    manifest["output_path"] = w.final
    return manifest


def _missing_summary(missing: List[Dict[str, Any]]) -> Dict[str, Dict[str, int]]:
    out: Dict[str, Dict[str, int]] = {}
    for m in missing:
        d = out.setdefault(m["source"], {})
        d[m["reason"]] = d.get(m["reason"], 0) + 1
    return out


def _params(cfg: Config, candidates: List[str]) -> Dict[str, Any]:
    d = asdict(cfg)
    d["t_inject"] = iso(cfg.t_inject)
    d["other_injections"] = [iso(t) for t in cfg.other_injections] if cfg.other_injections is not None else None
    d["other_intervals"] = [(iso(t), iso(r) if r is not None else None)
                            for t, r in cfg.other_intervals] if cfg.other_intervals is not None else None
    d["candidates_effective"] = candidates
    d["always_excluded"] = list(ALWAYS_EXCLUDED)
    d["trace_emitters"] = list(TRACE_EMITTERS)
    d["trace_non_emitters"] = list(TRACE_NON_EMITTERS)
    d["topology_file"] = os.path.basename(cfg.topology_file)
    d["output_dir"] = os.path.abspath(cfg.output_dir)
    return d
