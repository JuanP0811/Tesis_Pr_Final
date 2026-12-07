"""Herramientas observacionales compartidas por todos los roles."""

from copy import copy, deepcopy
from dataclasses import asdict
import hashlib
import ipaddress
import json
from pathlib import Path
import re
import time

from .audit import canonical
from .case_source import CaseSource, SOURCES
from .diagnosis import DiagnosisPolicy, ValidationError
from .llm import ToolSpec
from .tools import Evidence, ToolBackend, ToolResult


METRICS = {
    "cpu_cores": "cpu_usage_cores", "cpu_vs_limit": "cpu_usage_cores",
    "memory_bytes": "memory_working_set_bytes", "memory_vs_limit": "memory_working_set_bytes",
    "restarts": "restarts_total", "last_terminated_reason": "last_terminated_reason",
    "last_exit_code": "last_terminated_exitcode", "waiting_state": "waiting_max",
}
DEPENDENCIES = {
    "list_services": (), "get_topology": ("topology",),
    "query_metrics": ("metrics",), "query_logs": ("logs",),
    "query_traces": ("traces",), "get_k8s_state": ("kubernetes",),
    "resolve_ip": ("ip_resolution",),
}
CONDITIONAL_DEPENDENCIES = {"cpu_vs_limit": ("resource_limits",),
                            "memory_vs_limit": ("resource_limits",),
                            "severity": ("severity",)}
TOOL_DESCRIPTIONS = {
    "list_services": "Lista los servicios del caso y, para cada uno, si cada fuente (métricas, logs, trazas, Kubernetes) está disponible. Úsala primero. Es contexto: no autoriza citas.",
    "get_topology": "Devuelve la topología declarada: qué servicio llama a cuál. Sirve para distinguir un servicio que sufre un síntoma de uno que puede originarlo. No implica actividad medida y no autoriza citas.",
    "query_metrics": "Para un servicio, devuelve por pod los agregados de la ventana PRE y de la ventana POST (n, mínimo, máximo, media y último valor) de las métricas pedidas: cpu_cores, cpu_vs_limit, memory_bytes, memory_vs_limit, restarts, last_terminated_reason, last_exit_code y waiting_state, junto con los límites del pod. Marca el pod más reciente. No incluye tasas de solicitudes, latencias, errores ni tráfico de red.",
    "query_logs": "Para un servicio y una fase (PRE o POST), devuelve los mensajes agrupados por plantilla con conteo, primera y última aparición y un ejemplo. Devuelve 10 grupos por defecto (máximo 100 con max_groups); filtra con text o severity para ver los demás. Los conteos son cotas inferiores cuando la colección es incompleta. La ausencia de líneas no prueba ausencia de actividad.",
    "query_traces": "Devuelve agregados por arista (origen, destino y operación) con llamadas, errores, p50 y p90 de latencia en PRE y en POST. Sin filtros devuelve todas las aristas; filtra por src y dst para profundizar. Una llamada puede aparecer como arista cliente y como raíz servidor: no sumes ambas perspectivas. La ausencia de spans no prueba ausencia de actividad.",
    "get_k8s_state": "Para un servicio, devuelve una fotografía tomada al exportar, posterior a las ventanas: pods, estado de los contenedores, última terminación, reinicios acumulados y eventos agrupados (conteo, primera y última aparición, hasta 3 mensajes de ejemplo). No es el estado histórico del incidente.",
    "resolve_ip": "Traduce una dirección IP del clúster al servicio que la posee, según la fotografía de servicios. Úsala para interpretar direcciones que aparezcan en logs o eventos.",
}
ZERO_NOTE = "Un conteo cero medido no distingue ausencia de actividad de telemetría no recibida."
SNAPSHOT_NOTE = "Pods y eventos son una fotografía al exportar, no el estado durante las ventanas."
TRACE_NOTE = "Una llamada puede aparecer como arista cliente y raíz servidor sin contexto; no sumar ambas perspectivas."


def normalize_message(message):
    for pattern, marker in (
        (r"\b[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}\b", "<UUID>"),
        (r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}", "<EMAIL>"),
        (r"\b(?:\d{1,3}\.){3}\d{1,3}\b", "<IP>"),
        (r"(?<!\w)(?:[0-9a-fA-F]{0,4}:){2,}[0-9a-fA-F:]{0,4}(?!\w)", "<IP>"),
        (r"\d+(?:\.\d+)?", "<NUM>"),
    ):
        message = re.sub(pattern, marker, message)
    return message


def comparison(statistic, reference, analysis, unit=None, scope="service"):
    result = {"scope": scope, "statistic": statistic, "reference_value": reference,
              "analysis_value": analysis, "absolute_change": analysis - reference}
    if reference != 0:
        result["relative_change"] = (analysis - reference) / abs(reference)
    if unit:
        result["unit"] = unit
    return result


def summary(points):
    if not points:
        return {"status": "no_data", "reason": "Sin muestras en la ventana", "n": 0}
    values = [v for _, v in points]
    return {"n": len(values), "min": min(values), "max": max(values),
            "mean": sum(values) / len(values), "last": max(points, key=lambda p: p[0])[1]}


class OnlineToolBackend(ToolBackend):
    """Consume únicamente CaseSource; el nombre indica la integración inicial.

    max_result_chars limita TODO ToolResult serializado en JSON canónico,
    incluyendo el contenedor records. Los IDs autorizados son los allí visibles.
    """

    def __init__(self, source: CaseSource, *, role="b1", max_result_chars=6000,
                 alias_hints=False):
        if type(max_result_chars) is not int or max_result_chars < 1600:
            raise ValueError("max_result_chars debe ser entero >= 1600 (envoltura mínima)")
        if alias_hints:
            raise ValueError("alias_hints todavía no implementado")
        self.case = source.snapshot()
        self.max_result_chars = max_result_chars
        roles = json.loads(Path(__file__).with_name("tool_roles.json").read_text(encoding="utf-8"))
        if role not in roles:
            raise ValueError("Roles válidos: " + ", ".join(roles))
        self.names = tuple(roles[role])

    def diagnosis_policy(self, allowed_failure_types=()):
        return DiagnosisPolicy(tuple(self.case["services"]), tuple(allowed_failure_types))

    def with_result_limit(self, maximum):
        """Vista por petición: limitar salida sin mutar el backend compartido."""
        if type(maximum) is not int or not 1600 <= maximum <= self.max_result_chars:
            raise ValueError("max_result_chars fuera del límite del backend")
        backend = copy(self)
        backend.max_result_chars = maximum
        return backend

    def create_agent(self, client, budget, logger, *, allowed_failure_types=(), **kwargs):
        """Conecta el bucle existente con candidatos verificados para esta ejecución."""
        from .runtime import Agent
        return Agent(client, self, budget, logger,
                     diagnosis_policy=self.diagnosis_policy(allowed_failure_types), **kwargs)

    @property
    def specifications(self):
        service = {"type": "string", "enum": list(self.case["services"])}
        definitions = {
            "list_services": ({}, []), "get_topology": ({}, []),
            "query_metrics": ({"service": service, "metrics": {"type": "array", "minItems": 1,
                              "uniqueItems": True, "items": {"type": "string", "enum": list(METRICS)}}}, ["service"]),
            "query_logs": ({"service": service, "phase": {"type": "string", "enum": ["PRE", "POST"]},
                            "text": {"type": "string"}, "severity": {"type": "string", "enum": self.severities},
                            "max_groups": {"type": "integer", "minimum": 1, "maximum": 100}}, ["service", "phase"]),
            "query_traces": ({"src": service, "dst": service}, []),
            "get_k8s_state": ({"service": service}, ["service"]),
            "resolve_ip": ({"ip": {"type": "string"}}, ["ip"]),
        }
        return tuple(ToolSpec(name, TOOL_DESCRIPTIONS[name],
                              {"type": "object", "additionalProperties": False,
                               "properties": definitions[name][0], "required": definitions[name][1]})
                     for name in self.names)

    @property
    def severities(self):
        return sorted({x["severity"] for x in self.case["logs"] if "severity" in x})

    def _validate(self, name, args):
        if name not in self.names:
            raise ValueError("Herramientas válidas: " + ", ".join(self.names))
        spec = next(s for s in self.specifications if s.name == name).parameters
        if not isinstance(args, dict) or set(args) - set(spec["properties"]) or set(spec["required"]) - set(args):
            raise ValueError("Parámetros válidos: " + ", ".join(spec["properties"]))
        for key, value in args.items():
            schema = spec["properties"][key]
            if "enum" in schema and value not in schema["enum"] and not (
                    key == "severity" and "severity" not in self.case["capabilities"]):
                raise ValueError(key + ": válidos: " + ", ".join(schema["enum"]))
            if schema["type"] == "string" and not isinstance(value, str):
                raise ValueError(key + ": debe ser texto")
            if key == "metrics" and (not isinstance(value, list) or not value
                    or any(not isinstance(v, str) or v not in METRICS for v in value)
                    or len(value) != len(set(value))):
                raise ValueError("metrics: válidos: " + ", ".join(METRICS))
            if key == "max_groups" and (type(value) is not int or not 1 <= value <= 100):
                raise ValueError("max_groups: entero entre 1 y 100")
        if name == "resolve_ip":
            try:
                ipaddress.ip_address(args["ip"])
            except ValueError:
                raise ValueError("IP inválida") from None

    def validate_arguments(self, name, args):
        try:
            self._validate(name, args)
        except ValueError as error:
            raise ValidationError(("parameters: " + str(error))[:480]) from None

    def _record(self, source, signal, data, service=None, *, kind="direct", category="telemetry",
                phase=None, caveats=(), comparisons=(), relation=None):
        record = {"kind": kind, "source": source, "service": service, "phase": phase,
                  "window": self.case["windows"], "data": data, "caveats": list(caveats),
                  "truncated": False, "entity": {"type": "service" if service else "other", "name": service or "case"},
                  "signal": {"name": signal, "kind": "measurement", "category": category},
                  "observation": {"summary": "Observaciones de " + signal},
                  "provenance": {"dataset": self.case["dataset"], "case_id": self.case["case_id"],
                                 "source_file": {"traces": "traces_agg", "kubernetes": "k8s_state"}.get(source, source),
                                 "time_window": self.case["windows"]}}
        if comparisons:
            record["comparisons"] = comparisons
        if relation:
            record["relation"] = relation
        return record

    def _availability(self, service, source):
        return self.case["availability"][service][source]

    def _duration(self, phase):
        window = self.case["windows"][phase]
        return window["end"] - window["start"]

    def _points(self, points, phase):
        w = self.case["windows"][phase]
        return [p for p in points if w["start"] <= p[0] < w["end"]]

    def execute(self, name, arguments, timeout_seconds):
        if timeout_seconds <= 0:
            raise TimeoutError("Tool deadline reached")
        deadline = time.monotonic() + timeout_seconds
        self._validate(name, arguments)
        args = deepcopy(arguments)
        if name == "query_metrics":
            args.setdefault("metrics", list(METRICS))
            args["metrics"] = sorted(args["metrics"])
        if name == "query_logs":
            args.setdefault("max_groups", 10)
        absent = [x for x in DEPENDENCIES[name] if x not in self.case["capabilities"]]
        if name == "query_logs" and "severity" in args and "severity" not in self.case["capabilities"]:
            absent.append("severity")
        if absent:
            source = {"query_metrics": "metrics", "query_logs": "logs", "query_traces": "traces",
                      "get_topology": "traces"}.get(name, "kubernetes")
            records = [self._record(source, name, {"status": "not_collected", "reason": "Capacidad ausente: " + ",".join(absent)}, args.get("service"))]
        else:
            records = getattr(self, "_" + name)(**args)
        result = self._bound(name, args, records)
        if time.monotonic() > deadline:
            raise TimeoutError("Tool deadline reached")
        return result

    def _bound(self, name, args, records):
        def redact(value):
            if isinstance(value, str):
                return re.sub(r"(?:[A-Za-z]:\\+Users\\+|/(?:home|Users)/)[^\s\"']+", "<LOCAL_PATH>", value)
            if isinstance(value, dict):
                return {k: redact(v) for k, v in value.items()}
            if isinstance(value, list):
                return [redact(v) for v in value]
            return value
        records = redact(records)
        def identify(record):
            record.pop("evidence_id", None)
            record["evidence_id"] = "EV-" + hashlib.sha256(canonical(
                [self.case["case_id"], name, args, record]).encode()).hexdigest()[:8]

        for record in records:
            identify(record)
        envelope = {"records": records, "truncated": any(r["truncated"] for r in records)}
        if envelope["truncated"]:
            envelope["narrow_hint"] = "Acotar servicio, métricas, origen/destino o filtros de logs."
        def tool_result():
            return ToolResult(tuple(Evidence(r["evidence_id"], None) for r in records), envelope)

        while len(canonical(asdict(tool_result()))) > self.max_result_chars:
            envelope.update(truncated=True, narrow_hint="Acotar servicio, métricas, origen/destino o filtros de logs.")
            if len(records) > 1:
                records.pop()
                envelope["omitted_records"] = envelope.get("omitted_records", 0) + 1
                for record in records:
                    record.update(truncated=True, narrow_hint=envelope["narrow_hint"])
                    identify(record)
                continue
            largest = max(records, key=lambda r: len(canonical(r)))
            lists = []
            def collect(value):
                if isinstance(value, dict):
                    for child in value.values():
                        collect(child)
                elif isinstance(value, list) and value:
                    lists.append(value)
            collect(largest["data"])
            if lists:
                max(lists, key=lambda x: len(canonical(x))).pop()
                largest.update(truncated=True, narrow_hint=envelope["narrow_hint"])
                identify(largest)
            elif largest["data"] != {"status": "un" + "known", "reason": "Detalle omitido por límite de tamaño"}:
                largest["data"] = {"status": "un" + "known", "reason": "Detalle omitido por límite de tamaño"}
                largest.pop("comparisons", None)
                largest.update(truncated=True, narrow_hint=envelope["narrow_hint"])
                identify(largest)
            else:
                raise ValueError("max_result_chars insuficiente para metadatos del caso")
        return tool_result()

    def _list_services(self):
        record = self._record("metrics", "signal_availability", self.case["availability"])
        record["provenance"]["source_file"] = "availability"
        return [record]

    def _get_topology(self):
        return [self._record("traces", "topology", self.case["topology"],
                             caveats=["Topología declarada exportada; no implica actividad medida."])]

    def _query_metrics(self, service, metrics):
        item = self.case["metrics"].get(service, {})
        result = []
        for metric in metrics:
            raw = METRICS[metric]
            derived = metric.endswith("_vs_limit")
            resource = "c" + "pu" if metric.startswith("c" + "pu") else "mem" + "ory"
            data = {"availability": self._availability(service, "metrics"), "pods": []}
            caveats = []
            comparisons = []
            if derived:
                data["formula"] = raw + " / sum(limits.value by pod, resource, phase)"
                caveats.append("El límite es un agregado por fase, no una muestra simultánea ni necesariamente constante.")
            if derived and "resource_limits" not in self.case["capabilities"]:
                data.update(status="not_collected", reason="La fuente no aporta límites de recursos")
            else:
                series = item.get("series", {}).get(raw, [])
                aggregates = item.get("aggregates", {}).get(raw, {})
                pods = sorted({s["labels"]["pod"] for s in series} |
                              {s["labels"]["pod"] for p in ("PRE", "POST") for s in aggregates.get(p, [])})
                for pod in pods:
                    row = {"pod": pod, "most_recent": pod == item.get("most_recent_pod"), "limits": {}}
                    for phase, key in (("PRE", "reference"), ("POST", "analysis")):
                        limits = [s["value"] for s in item.get("aggregates", {}).get("limits", {}).get(phase, [])
                                  if s["labels"].get("pod") == pod and s["labels"].get("resource") == resource]
                        limit = sum(limits) if limits else None
                        row["limits"][key] = limit
                        points = [p for s in series if s["labels"].get("pod") == pod for p in s["points"]]
                        if series:
                            values = self._points(points, key)
                            if derived:
                                values = [[t, v / limit] for t, v in values] if limit and limit > 0 else []
                            row[key] = summary(values)
                        else:
                            values = [s for s in aggregates.get(phase, []) if s["labels"].get("pod") == pod]
                            row[key] = {"aggregates": values} if values else {"status": "no_data", "reason": "Sin agregado"}
                        if derived and (limit is None or limit <= 0):
                            row[key] = {"status": "not_collected", "reason": "Límite positivo no disponible"}
                    if all("mean" in row[k] for k in ("reference", "analysis")):
                        c = comparison("mean", row["reference"]["mean"], row["analysis"]["mean"],
                                       "ratio" if derived else {"cpu_cores": "core", "memory_bytes": "byte", "restarts": "count"}.get(metric), "entity")
                        # La identidad del pod está en data; no añadir campos ajenos al esquema.
                        row["comparison_index"] = len(comparisons)
                        comparisons.append(c)
                    data["pods"].append(row)
                if not pods:
                    data.update(status="no_data", reason="Sin muestras ni agregados de esta señal")
                if not series:
                    caveats.append("La fuente solo aporta agregados por ventana; no se inventan muestras ni medias.")
            result.append(self._record("metrics", raw if not derived else metric, data, service,
                                       kind="derived" if derived else "direct", category="resource",
                                       comparisons=comparisons, caveats=caveats))
        return result

    def _query_logs(self, service, phase, max_groups=10, text=None, severity=None):
        selected = [x for x in self.case["logs"] if x["entity"] == service]
        totals = {}
        filtered = {}
        for key in ("reference", "analysis"):
            w = self.case["windows"][key]
            rows = [x for x in selected if w["start"] <= x["second"] < w["end"]]
            totals[key] = len(rows)
            filtered[key] = [x for x in rows if (text is None or text in x["message"])
                             and (severity is None or x.get("severity") == severity)]
        groups = {}
        example_cut = False
        for row in filtered["reference" if phase == "PRE" else "analysis"]:
            template = normalize_message(row["message"])
            if template not in groups:
                groups[template] = {"template": template, "count": 0, "first": row["second"],
                                    "last": row["second"], "example": row["message"][:240]}
            example_cut |= len(row["message"]) > 240
            group = groups[template]
            group["count"] += 1
            group["first"] = min(group["first"], row["second"])
            group["last"] = max(group["last"], row["second"])
        ordered = sorted(groups.values(), key=lambda g: (-g["count"], g["template"]))
        caveats = [ZERO_NOTE] if 0 in totals.values() else []
        exact = self.case["logs_exact"].get(service, False)
        if not exact:
            caveats.append("Colección incompleta: conteos son cotas inferiores.")
        if any(re.search(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", x["message"]) for x in selected):
            caveats.append("Las IP de clúster de los ejemplos pueden consultarse con resolve_ip.")
        counts = [comparison("count", totals["reference"], totals["analysis"], "lines"),
                  comparison("lines_per_second", totals["reference"] / self._duration("reference"),
                             totals["analysis"] / self._duration("analysis"), "lines/s")]
        record = self._record("logs", "line", {"availability": self._availability(service, "logs"),
                              "total_lines": totals, "exacto": exact, "groups": ordered[:max_groups],
                              "matched_lines": {k: len(v) for k, v in filtered.items()}}, service,
                              phase=phase, caveats=caveats, comparisons=counts)
        if len(ordered) > max_groups or example_cut:
            record.update(truncated=True, narrow_hint="Filtrar text/severity o ajustar max_groups; ejemplos limitados a 240 caracteres.")
        return [record]

    def _query_traces(self, src=None, dst=None):
        traces = self.case["traces"]
        caveats = [TRACE_NOTE, "La ausencia de spans no demuestra ausencia de actividad."]
        caveats.append("Agregados exportados con POST de borde final cerrado; no se puede excluir ese borde sin spans crudos.")
        if traces.get("partial"):
            caveats.append("El caso declara trazas partial=true.")
        if traces.get("reliable") is False:
            caveats.append("El caso declara trazas reliable=false.")
        if traces.get("available") is False:
            caveats.append("El caso declara trazas available=false.")
        if "reliable" not in traces:
            caveats.append("Fiabilidad de trazas no declarada por esta versión.")
        records = []
        for edge in traces["edges"]:
            if (src is not None and edge["source"] != src) or (dst is not None and edge["target"] != dst):
                continue
            comparisons = []
            for stat in ("count", "error_count", "p50_ms", "p90_ms"):
                a, b = edge["PRE"].get(stat), edge["POST"].get(stat)
                if a is not None and b is not None:
                    comparisons.append(comparison(stat, a, b, "ms" if stat.endswith("_ms") else "calls", "operation"))
            if all(edge[p].get("count") is not None for p in ("PRE", "POST")):
                comparisons.append(comparison("calls_per_second", edge["PRE"]["count"] / self._duration("reference"),
                                              edge["POST"]["count"] / self._duration("analysis"), "calls/s", "operation"))
            root = edge["source"] in ("__entry__", "__root__")
            relation = None if root else {"caller": edge["source"], "callee": edge["target"],
                                         "operation": edge["operation"], "perspective": "client"}
            notes = caveats + ([ZERO_NOTE] if any(edge[p].get("count") == 0 for p in ("PRE", "POST")) else [])
            if self.case["availability"].get(edge["target"], {}).get("traces", {}).get("status") == "unavailable":
                notes.append("Un destino sin spans propios puede aparecer en spans cliente del llamador.")
            records.append(self._record("traces", edge["operation"],
                                        {"edge": edge, "service_status": {s: v for s, v in traces["service_trace_status"].items() if s in (edge["source"], edge["target"])},
                                         "availability": self.case["availability"].get(edge["target"], {}).get("traces")},
                                        edge["target"], comparisons=comparisons, relation=relation, caveats=notes, category="application"))
        if not records:
            records.append(self._record("traces", "edges", {"status": "no_data", "reason": "Sin aristas para estos filtros",
                                        "service_status": traces["service_trace_status"]}, dst or src, caveats=caveats))
        return records

    def _get_k8s_state(self, service):
        k8s = self.case["kubernetes"]
        caveats = [SNAPSHOT_NOTE]
        if self.case.get("events_possibly_expired"):
            caveats.append("El caso indica eventos posiblemente purgados por TTL.")
        pods = [{k: p[k] for k in ("pod", "containers", "most_recent", "created_after_window_end") if k in p}
                for p in k8s["pods"] if p["service"] == service]
        events = []
        for event in k8s["events_grouped"]:
            if event.get("service") == service:
                events.append({k: event[k] for k in ("object_kind", "object_name", "reason", "count", "first", "last", "messages_sample") if k in event})
                events[-1]["messages_sample"] = events[-1].get("messages_sample", [])[:3]
        return [self._record("kubernetes", "pods", {"availability": self._availability(service, "kubernetes"),
                             "snapshot_time": k8s["snapshot_time"], "pods": pods, "events_grouped": events},
                             service, caveats=caveats, category="infrastructure")]

    def _resolve_ip(self, ip):
        entry = self.case["ips"].get(ip)
        record = self._record("kubernetes", "cluster_ip", {"ip": ip, "mapping": entry,
                             "status": "available" if entry else "un" + "known", "reason": "Snapshot de servicios" if entry else "IP no presente en snapshot"},
                             caveats=[SNAPSHOT_NOTE], category="infrastructure")
        record["provenance"]["source_file"] = "ip_to_service"
        return [record]


def observational_core(record):
    """Proyección previa al enriquecimiento del método; no es un paquete final."""
    return deepcopy({k: record[k] for k in ("evidence_id", "source", "entity", "signal",
                     "observation", "comparisons", "relation", "provenance") if k in record})
