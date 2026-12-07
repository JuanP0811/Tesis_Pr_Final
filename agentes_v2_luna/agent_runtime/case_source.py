"""Fuentes normalizadas en memoria; únicamente el adaptador online accede a disco."""

from abc import ABC, abstractmethod
from copy import deepcopy
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re


FILES = ("metrics.json", "logs.jsonl", "traces_agg.json", "k8s_state.json",
         "ip_to_service.json", "missing_signals.json")
SOURCES = ("metrics", "logs", "traces", "kubernetes")


def second(value):
    if isinstance(value, (int, float)):
        return int(value)
    return int(datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp())


class CaseSource(ABC):
    """Contrato: snapshot normalizado independiente del formato físico.

    metrics[service] contiene series por nombre raw (labels, points en segundos),
    aggregates por señal/fase y metadatos de pods. logs contiene entity, second,
    message y severity opcional. Las capacidades ausentes no se sintetizan.
    """

    @abstractmethod
    def snapshot(self) -> dict:
        """Copia aislada de case_id, dataset, windows, services, capabilities,
        availability, metrics, logs, traces, topology, kubernetes e ips."""


class OnlineCaseSource(CaseSource):
    def __init__(self, case_dir, *, case_id=None, dataset="online", alias_hints=False):
        if alias_hints:
            raise ValueError("alias_hints todavía no implementado")
        path = Path(case_dir)
        if ".." in path.parts:
            raise ValueError("Ruta de caso no permitida")
        # El adaptador está autorizado exclusivamente dentro de agentes.
        workspace = Path(__file__).resolve().parent.parent
        root = path.resolve()
        if path.is_symlink() or not root.is_relative_to(workspace) or root == workspace:
            raise ValueError("Caso fuera del directorio autorizado")

        def read(name):
            if name not in (*FILES, "manifest.json"):
                raise ValueError("Archivo de caso no permitido")
            target = root / name
            if target.is_symlink() or target.resolve().parent != root:
                raise ValueError("Archivo fuera del caso")
            try:
                return target.read_bytes()
            except OSError:
                raise ValueError("Archivo de caso ausente: " + name) from None

        manifest = json.loads(read("manifest.json"))
        self.original_case_id = manifest['case_id']
        if manifest.get("exporter", {}).get("version") not in ("0.1.0", "0.1.1", "0.2.0", "0.3.0"):
            raise ValueError("Versión de exportador no soportada")
        if set(manifest.get("files", {})) != set(FILES):
            raise ValueError("Lista de archivos del manifest no permitida")
        if manifest.get("hash_algorithm", "sha256") != "sha256":
            raise ValueError("Algoritmo de integridad no soportado")
        verified = {}
        for name in FILES:
            content = read(name)
            if hashlib.sha256(content).hexdigest() != manifest["files"][name]["sha256"]:
                raise ValueError("SHA256 incorrecto: " + name)
            verified[name] = content
        raw = {name: json.loads(content) for name, content in verified.items()
               if name != "logs.jsonl"}
        identifier = case_id or manifest["case_id"]
        if re.fullmatch(r"case-dev[0-9]{4}", identifier):
            identifier = identifier.replace("case-dev", "case-")
        if not re.fullmatch(r"case-[0-9]{4,8}", identifier):
            raise ValueError("case_id debe cumplir case-[0-9]{4,8}")
        times = manifest["times"]
        start, middle, end = (second(times[k]) for k in ("start", "t_inject", "end"))
        if not 0 <= start < middle < end:
            raise ValueError("Ventanas inválidas")
        services = manifest["parameters"]["candidates_effective"]
        if not services or len(set(services)) != len(services):
            raise ValueError("Candidatos inválidos")
        metrics = {}
        for service, item in raw["metrics.json"]["services"].items():
            metrics[service] = {"pods": item["pods"],
                                "most_recent_pod": item.get("most_recent_pod"),
                                "series": {}, "aggregates": item.get("over_time", {})}
            for signal, series in item["series"].items():
                metrics[service]["series"][signal] = [
                    {"labels": s["labels"], "points": [[second(t), v] for t, v in s["points"]]}
                    for s in series]
        logs = []
        for line in verified["logs.jsonl"].splitlines():
            item = json.loads(line)
            record = {"entity": item["service"], "second": int(item["ts_ns"]) // 10**9,
                      "message": item["line"]}
            if item.get("level"):
                record["severity"] = item["level"]
            logs.append(record)
        traces = raw["traces_agg.json"]
        k8s = raw["k8s_state.json"]
        for event in k8s["events_grouped"]:
            for key in ("first", "last"):
                if event.get(key):
                    event[key] = second(event[key])
        k8s["snapshot_time"] = second(k8s["snapshot_time"])
        missing = raw["missing_signals.json"].get("missing", [])
        availability = {}
        for service in services:
            availability[service] = {}
            for source in SOURCES:
                status, reason = "available", "Datos recolectados"
                if source == "traces":
                    state = traces.get("service_trace_status", {}).get(service, {})
                    status, reason = state.get("status", "un" + "known"), state.get("reason", reason)
                    if status == "no_data":
                        status = "unavailable"
                    if status == "available" and traces.get("partial"):
                        status, reason = "partial", "Colección de trazas parcial"
                elif source == "metrics" and service not in metrics:
                    status, reason = "un" + "known", "Entidad sin series"
                elif source == "logs" and not any(x["entity"] == service for x in logs):
                    status, reason = "un" + "known", "Sin líneas medidas; no demuestra ausencia de actividad"
                elif source == "kubernetes" and not any(x["service"] == service for x in k8s["pods"]):
                    status, reason = "un" + "known", "Sin pods en snapshot"
                exporter_source = {"metrics": "prometheus", "logs": "loki", "traces": "jaeger", "kubernetes": "kubectl"}[source]
                for absent in missing:
                    if absent.get("source") == exporter_source and absent.get("service") in (None, service):
                        if absent.get("reason") in ("unavailable", "query_failed", "collection_failed"):
                            status, reason = "unavailable", absent["reason"]
                trunc = manifest.get("truncation", {}).get({"logs": "loki", "traces": "jaeger"}.get(source), {}).get(service, {})
                if trunc.get("truncated") and status == "available":
                    status, reason = "partial", "Colección truncada por el exportador"
                availability[service][source] = {"status": status, "reason": reason}
        self._data = {"case_id": identifier, "dataset": dataset,
                      "windows": {"reference": {"start": start, "end": middle},
                                  "analysis": {"start": middle, "end": end}},
                      "services": services, "capabilities": [*SOURCES, "resource_limits", "ip_resolution", "severity", "topology"],
                      "availability": availability, "metrics": metrics, "logs": logs,
                      "traces": {k: traces[k] for k in ("edges", "service_trace_status", "partial", "reliable", "available") if k in traces},
                      "topology": traces.get("topology", {}), "kubernetes": k8s,
                      "ips": raw["ip_to_service.json"]["cluster_ip"],
                      "events_possibly_expired": any(x.get("reason") == "events_possibly_expired" for x in missing),
                      "logs_exact": {s: not manifest["truncation"]["loki"].get(s, {}).get("truncated", False) for s in services}}

    def snapshot(self):
        return deepcopy(self._data)
