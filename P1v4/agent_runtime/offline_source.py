"""Parquet de desarrollo: lectura proyectada, sin metadatos causales exportados."""

from array import array
from collections import defaultdict
from copy import deepcopy
from contextlib import closing
import hashlib
import json
import math
from pathlib import Path, PureWindowsPath
import re
import sqlite3
import tempfile
import time

from .case_source import CaseSource, SOURCES
from .llm import ToolSpec
from .online_tools import OnlineToolBackend, comparison, normalize_message

ROOT = Path(__file__).resolve().parent.parent
PHASES = ("reference", "analysis")
K8S_REASON = "el conjunto de datos no incluye estado de Kubernetes"
UNIT_NOTE = "unidad no certificada"
TRACE_NOTE = ("Roles cliente/servidor no acreditados; una llamada puede figurar en operaciones "
              "con y sin prefijo grpc.; no sumar esas representaciones.")
DEFAULT_TAXONOMY = {
    "c" + "pu": {"kind": "utilization", "category": "resource"},
    "mem": {"kind": "utilization", "category": "resource"},
    "diskio": {"kind": "count", "category": "resource"},
    "socket": {"kind": "count", "category": "resource"},
    "workload": {"kind": "rate", "category": "application"},
    "error": {"kind": "rate", "category": "application"},
    "latency-50": {"kind": "duration", "category": "application"},
    "latency-90": {"kind": "duration", "category": "application"},
}


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def normalize_offline_message(message):
    # Antes de sustituir números: un identificador puede contener dígitos.
    return normalize_message(re.sub(r"\b[A-Z0-9]{10}\b", "<ID>", message))


class OfflineParquetSource(CaseSource):
    def __init__(self, case_dir, *, config):
        if not isinstance(config.get("dataset_label"), str) or not config["dataset_label"].strip():
            raise ValueError("dataset_label es obligatorio en la configuración offline")
        if config.get("alias_hints", False):
            raise ValueError("alias_hints debe ser false")
        self.config = deepcopy(config)
        self.config.setdefault("skip_roles_without_data", True)
        if type(self.config["skip_roles_without_data"]) is not bool:
            raise ValueError("skip_roles_without_data debe ser booleano")
        self.taxonomy = deepcopy(config.get("signal_taxonomy", DEFAULT_TAXONOMY))
        for value in self.taxonomy.values():
            if (set(value) != {"kind", "category"} or not isinstance(value["kind"], str)
                    or value["category"] not in ("resource", "application", "telemetry", "infrastructure")):
                raise ValueError("signal_taxonomy inválida")
        self.entity_types = config.get("entity_types", {})
        valid_types = {"service", "pod", "container", "node", "namespace", "cluster",
                       "deployment", "operation", "endpoint", "other"}
        if not isinstance(self.entity_types, dict) or any(v not in valid_types for v in self.entity_types.values()):
            raise ValueError("entity_types inválido")
        root = Path(case_dir)
        if ".." in root.parts or root.is_symlink() or not root.resolve().is_relative_to(ROOT):
            raise ValueError("Ruta de caso fuera de agentes")
        self.root = root.resolve()
        def safe_file(name):
            if (not isinstance(name, str) or not name or ".." in Path(name).parts
                    or ".." in PureWindowsPath(name).parts or Path(name).name != name
                    or PureWindowsPath(name).name != name or PureWindowsPath(name).is_absolute()):
                raise ValueError("Ruta de archivo fuera del caso")
            path = self.root / name
            if path.is_symlink() or path.resolve().parent != self.root or not path.is_file():
                raise ValueError("Archivo ausente o fuera del caso")
            return path
        manifests = list(self.root.glob("case-*_experiment_manifest.json"))
        if len(manifests) != 1:
            raise ValueError("Se requiere un único manifiesto neutral")
        manifest_path = safe_file(manifests[0].name)
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        identifier = manifest.get("case_id", "")
        if not re.fullmatch(r"case-[0-9]{4,8}", identifier):
            raise ValueError("case_id debe cumplir case-[0-9]{4,8}")
        if manifest.get("manifest_version") != "0.1.0":
            raise ValueError("manifest_version no soportada")
        temporal = manifest["temporal_policy"]
        windows = {p: {k: temporal[p][k] for k in ("start", "end")} for p in PHASES}
        if (temporal.get("interval_convention") != "[start,end)"
                or any(type(w[k]) is not int or w[k] < 0 for w in windows.values() for k in ("start", "end"))
                or any(w["start"] >= w["end"] for w in windows.values())
                or windows["reference"]["end"] != windows["analysis"]["start"]):
            raise ValueError("Ventanas semiabiertas contiguas inválidas")
        self.paths = {s: safe_file(manifest["sources"][s]) for s in ("metrics", "logs", "traces")}
        if len(set(self.paths.values())) != 3 or manifest_path in self.paths.values():
            raise ValueError("Archivos de fuentes deben ser distintos")
        # Solo se conservan campos explícitamente permitidos del manifiesto.
        del manifest, temporal
        self.file_hashes = {"manifest": sha256(manifest_path), **{s: sha256(p) for s, p in self.paths.items()}}
        self.hash_paths = {"manifest": manifest_path, **self.paths}
        self._data = {"case_id": identifier, "dataset": config["dataset_label"], "windows": windows,
                      "capabilities": ["metrics", "logs", "traces", "topology"],
                      "metrics": {}, "logs": [], "traces": {}, "topology": {},
                      "kubernetes": {}, "ips": {}, "warnings": []}
        self.load_seconds, self.formats = {}, {}
        # Dependencia exclusiva y perezosa: importar el runtime no requiere Arrow.
        try:
            import pyarrow.parquet as pq
        except ImportError:
            raise ImportError("OfflineParquetSource requiere pyarrow; instalar requirements-offline.txt") from None
        self._pq = pq
        self.batch_size = config.get("batch_size", 65536)
        if type(self.batch_size) is not int or self.batch_size < 1:
            raise ValueError("batch_size debe ser entero positivo")
        entities = {}
        for source, loader in (("metrics", self._load_metrics), ("logs", self._load_logs), ("traces", self._load_traces)):
            start = time.perf_counter()
            file = pq.ParquetFile(self.paths[source])
            self.formats[source] = {"rows": file.metadata.num_rows, "columns": file.schema_arrow.names}
            entities[source] = loader(file)
            self.load_seconds[source] = time.perf_counter() - start
        names = sorted(set.union(*entities.values()))
        self._data["entities"] = names
        self._data["services"] = [n for n in names if self.entity_types.get(n, "service") == "service"]
        self._data["availability"] = {
            n: {s: {"status": "available" if n in entities.get(s, set()) else
                    ("unavailable" if s == "traces" else "not_collected"),
                    "reason": "Datos recolectados" if n in entities.get(s, set()) else
                    (K8S_REASON if s == "kubernetes" else "La entidad no emite spans en este dataset" if s == "traces"
                     else "Fuente no recolectada para esta entidad")}
                for s in SOURCES} for n in names}
        self._data["topology"] = {"observed": [dict(caller=a, callee=b, operation=o, status="observed")
                                                  for a, b, o in sorted(self.edges)], "declared": []}
        if config.get("topology_file") is not None:
            path = Path(config["topology_file"])
            if ".." in path.parts or path.is_symlink() or not path.resolve().is_relative_to(ROOT):
                raise ValueError("topology_file fuera de agentes")
            topology = json.loads(path.read_text(encoding="utf-8"))
            self.topology_hash = sha256(path)
            # Mismo contenedor active_edges/excluded_edges que el export online.
            if not isinstance(topology, dict) or set(topology) - {"active_edges", "excluded_edges"}:
                raise ValueError("Formato de topología declarada inválido")
            declared = {}
            for collection in ("active_edges", "excluded_edges"):
                declared[collection] = []
                for edge in topology.get(collection, []):
                    if isinstance(edge, (list, tuple)) and len(edge) == 2:
                        edge = {"source": edge[0], "target": edge[1]}
                    if not isinstance(edge, dict):
                        raise ValueError("Arista declarada inválida")
                    caller = edge.get("caller", edge.get("source"))
                    callee = edge.get("callee", edge.get("target"))
                    if not all(isinstance(n, str) and n for n in (caller, callee)):
                        raise ValueError("Arista declarada sin extremos")
                    item = {"caller": caller, "callee": callee, "status": "declared"}
                    if isinstance(edge.get("operation"), str) and edge["operation"]:
                        item["operation"] = edge["operation"]
                    declared[collection].append(item)
            self._data["topology"]["declared"] = declared
        self._data["trace_emitters"] = sorted(entities["traces"])

    def _phase(self, second):
        for p, w in self._data["windows"].items():
            if w["start"] <= second < w["end"]:
                return p
        return None

    def _batches(self, file, columns):
        for batch in file.iter_batches(batch_size=self.batch_size, columns=columns):
            yield zip(*(batch.column(i).to_pylist() for i in range(len(columns))))

    def _stats(self, values):
        if not values:
            return {"n_valid": 0, "status": "no_data", "reason": "Sin muestras válidas"}
        import pyarrow as pa
        import pyarrow.compute as pc
        # Vista de buffer compacto y cuantiles exactos con interpolación lineal.
        data = pa.Array.from_buffers(pa.float64(), len(values), [None, pa.py_buffer(values)])
        p50, p90 = pc.quantile(data, q=[.5, .9], interpolation="linear").to_pylist()
        return {"n_valid": len(values), "mean": pc.mean(data).as_py(), "median": p50,
                "p50": p50, "p90": p90, "min": pc.min(data).as_py(), "max": pc.max(data).as_py()}

    def _load_metrics(self, file):
        parsed = {}
        for col in file.schema_arrow.names:
            if col == "time":
                continue
            parts = col.rsplit("_", 1)
            if len(parts) != 2 or not all(parts) or parts[1] not in self.taxonomy:
                self._data["warnings"].append("Columna no interpretada: " + col)
            else:
                parsed[col] = parts
        values = {c: {p: array("d") for p in PHASES} for c in parsed}
        self.metric_missing_values, self.metric_excluded_rows = 0, 0
        for rows in self._batches(file, ["time", *parsed]):
            for row in rows:
                phase = self._phase(row[0])
                if phase:
                    for col, value in zip(parsed, row[1:]):
                        if value is not None and math.isfinite(value):
                            values[col][phase].append(value)
                        else:
                            self.metric_missing_values += 1
                else:
                    self.metric_excluded_rows += 1
        for col, (entity, signal) in parsed.items():
            self._data["metrics"].setdefault(entity, {})[signal] = {
                "name": col, **{p: self._stats(values[col][p]) for p in PHASES}}
        return {entity for entity, _ in parsed.values()}

    def _load_logs(self, file):
        entities = set()
        self.log_template_count = set()
        for rows in self._batches(file, ["container_name", "message"]):
            for entity, message in rows:
                entities.add(entity)
                self.log_template_count.add(normalize_offline_message(message))
        self.log_template_count = len(self.log_template_count)
        return entities

    def _load_traces(self, file):
        self.groups, self.edges = {}, {}
        self.orphans = 0
        entities = set()
        columns = ["traceID", "spanID", "serviceName"]
        # Join externo: tamaño de caché fijo, sin diccionario de todos los spans.
        with tempfile.TemporaryDirectory(dir=ROOT, prefix=".offline-index-") as directory:
            with closing(sqlite3.connect(str(Path(directory) / "spans.sqlite"))) as db:
                db.execute("PRAGMA cache_size=-8192")
                db.execute("PRAGMA journal_mode=OFF")
                db.execute("CREATE TABLE parents(t TEXT, s TEXT, e TEXT, PRIMARY KEY(t,s)) WITHOUT ROWID")
                db.execute("CREATE TABLE traces(t TEXT PRIMARY KEY) WITHOUT ROWID")
                for rows in self._batches(file, columns):
                    db.executemany("INSERT INTO parents VALUES(?,?,?)", rows)
                db.commit()
                db.execute("INSERT OR IGNORE INTO traces SELECT t FROM parents")
                self.trace_count = db.execute("SELECT count(*) FROM traces").fetchone()[0]
                self.trace_roots = 0
                columns = ["traceID", "parentSpanID", "serviceName", "operationName", "startTime", "duration", "statusCode"]
                db.execute("CREATE TABLE children(t TEXT,p TEXT,e TEXT,o TEXT,ts INTEGER,d REAL,status TEXT)")
                for rows in self._batches(file, columns):
                    db.executemany("INSERT INTO children VALUES(?,?,?,?,?,?,?)", rows)
                    for entity, operation, timestamp, duration, status, parent, caller in db.execute(
                            "SELECT c.e,c.o,c.ts,c.d,c.status,c.p,p.e FROM children c LEFT JOIN parents p ON c.t=p.t AND c.p=p.s"):
                        entities.add(entity)
                        if parent is None:
                            self.trace_roots += 1
                        if parent is not None and caller is None:
                            self.orphans += 1
                        phase = self._phase(timestamp // 1_000_000)
                        if phase is None:
                            continue
                        targets = [(self.groups, (entity, operation))]
                        if caller is not None and caller != entity:
                            targets.append((self.edges, (caller, entity, operation)))
                        for groups, key in targets:
                            group = groups.setdefault(key, {p: {"count": 0, "durations": array("d"), "status_counts": {}} for p in PHASES})[phase]
                            group["count"] += 1
                            status_key = "null" if status is None else str(status)
                            group["status_counts"][status_key] = group["status_counts"].get(status_key, 0) + 1
                            if duration is not None and math.isfinite(duration):
                                group["durations"].append(duration)
                    db.execute("DELETE FROM children")
                db.commit()
        for groups in (self.groups, self.edges):
            for phases in groups.values():
                for group in phases.values():
                    stats = self._stats(group.pop("durations"))
                    group.update({k: stats[k] for k in ("p50", "p90", "n_valid") if k in stats})
        self._data["traces"] = {"groups": self.groups, "edges": self.edges, "orphans": self.orphans}
        return entities

    def query_log_groups(self, service, text=None):
        groups = {}
        file = self._pq.ParquetFile(self.paths["logs"])
        for rows in self._batches(file, ["timestamp", "container_name", "message"]):
            for timestamp, entity, message in rows:
                phase = self._phase(timestamp)
                if entity != service or phase is None or (text is not None and text.casefold() not in message.casefold()):
                    continue
                template = normalize_offline_message(message)
                groups.setdefault(template, {p: 0 for p in PHASES})[phase] += 1
        return groups

    def snapshot(self):
        return deepcopy(self._data)

    def execution_hashes(self):
        hashes = {s: sha256(p) for s, p in self.hash_paths.items()}
        if hashes != self.file_hashes:
            raise ValueError("El caso cambió desde su carga; volver a construir la fuente")
        return hashes

    def tool_backend(self, **kwargs):
        return OfflineParquetBackend(self, **kwargs)


class OfflineParquetBackend(OnlineToolBackend):
    """Adaptador del formato; reutiliza validación, IDs y topes de herramientas v0."""

    def __init__(self, source, **kwargs):
        self.source = source
        super().__init__(source, **kwargs)

    @property
    def specifications(self):
        result = []
        for spec in super().specifications:
            params = deepcopy(spec.parameters)
            for key in ("service", "src", "dst"):
                if key in params["properties"]:
                    params["properties"][key]["enum"] = list(self.case["entities"])
            if spec.name == "query_metrics":
                params["properties"]["metrics"]["items"]["enum"] = sorted(self.source.taxonomy)
            result.append(ToolSpec(spec.name, spec.description, params))
        return tuple(result)

    def _validate(self, name, args):
        if name == "query_metrics" and isinstance(args, dict):
            allowed = sorted(self.case["metrics"].get(args.get("service"), {}))
            requested = args.get("metrics")
            if requested is not None and (not isinstance(requested, list) or not requested
                    or any(not isinstance(v, str) or v not in self.source.taxonomy for v in requested)
                    or len(set(requested)) != len(requested)):
                raise ValueError("Señales disponibles para esta entidad: " + ", ".join(allowed) + "; no se recolectan límites de recursos")
            # La validación base conserva la interfaz y el resto de comprobaciones.
            return super()._validate(name, {k: v for k, v in args.items() if k != "metrics"})
        return super()._validate(name, args)

    def _record(self, *args, **kwargs):
        record = super()._record(*args, **kwargs)
        name = record["entity"]["name"]
        record["entity"]["type"] = self.source.entity_types.get(name, record["entity"]["type"])
        record["provenance"]["source_file"] = record["source"] if record["source"] != "kubernetes" else "metrics"
        record["caveats"].extend(self.case["warnings"])
        return record

    def execute(self, name, arguments, timeout_seconds):
        if timeout_seconds <= 0:
            raise TimeoutError("Tool deadline reached")
        start = time.monotonic()
        self._validate(name, arguments)
        args = deepcopy(arguments)
        if name == "query_metrics":
            args.setdefault("metrics", sorted(self.case["metrics"].get(args["service"], {})))
            args["metrics"] = sorted(args["metrics"])
        if name == "query_logs":
            args.setdefault("max_groups", 10)
        records = getattr(self, "_" + name)(**args)
        result = self._bound(name, args, records)
        if time.monotonic() - start > timeout_seconds:
            raise TimeoutError("Tool deadline reached")
        return result

    def _list_services(self):
        return [self._record("metrics", "signal_availability", self.case["availability"])]

    def _get_topology(self):
        return [self._record("traces", "topology", self.case["topology"], caveats=[
            "Solo emiten spans " + str(len(self.case["trace_emitters"])) + " entidades; cobertura incompleta.",
            TRACE_NOTE, "Huérfanos sin arista: " + str(self.source.orphans)])]

    def _query_metrics(self, service, metrics):
        result = []
        for signal in metrics:
            item = self.case["metrics"].get(service, {}).get(signal)
            data = item or {"status": "not_collected", "reason": "Columna ausente para esta entidad"}
            comparisons = []
            if item:
                for stat in ("n_valid", "mean", "median", "p90", "min", "max"):
                    if all(stat in item[p] for p in PHASES):
                        comparisons.append(comparison(stat, item["reference"][stat], item["analysis"][stat]))
            taxonomy = self.source.taxonomy[signal]
            record = self._record("metrics", item["name"] if item else service + "_" + signal,
                                  data, service, comparisons=comparisons, caveats=[UNIT_NOTE], category=taxonomy["category"])
            record["signal"]["kind"] = taxonomy["kind"]
            result.append(record)
        return result or [self._record("metrics", "metrics", {"status": "not_collected", "reason": "Sin columnas para esta entidad"}, service)]

    def _query_logs(self, service, phase, max_groups=10, text=None, severity=None):
        if severity is not None:
            return [self._record("logs", "messages", {"status": "not_collected", "reason": "Filtro severity no soportado: no se recolecta severidad"}, service)]
        if self._availability(service, "logs")["status"] == "not_collected":
            return [self._record("logs", "messages", self._availability(service, "logs"), service)]
        groups = self.source.query_log_groups(service, text)
        selected = "reference" if phase == "PRE" else "analysis"
        ordered = sorted(groups, key=lambda t: (-groups[t][selected], t))
        result = []
        for template in ordered[:max_groups]:
            counts = groups[template]
            record = self._record("logs", template, counts, service, phase=phase, comparisons=[
                comparison("count", counts["reference"], counts["analysis"]),
                comparison("rate", counts["reference"] / self._duration("reference"), counts["analysis"] / self._duration("analysis"))])
            record["signal"]["kind"] = "message"
            record["signal"]["category"] = "application"
            if len(ordered) > max_groups:
                record.update(truncated=True, narrow_hint="Acotar text o ampliar max_groups.")
            result.append(record)
        return result or [self._record("logs", "messages", {"status": "no_data", "reason": "Sin líneas para estos filtros", "reference": 0, "analysis": 0}, service)]

    def _query_traces(self, src=None, dst=None):
        caveats = [UNIT_NOTE, TRACE_NOTE, "Huérfanos sin arista: " + str(self.source.orphans)]
        for entity in (src, dst):
            if entity and self._availability(entity, "traces")["status"] == "unavailable":
                return [self._record("traces", "spans", self._availability(entity, "traces"), entity, caveats=caveats)]
        result = []
        # Grupos locales y relaciones identificadas se mantienen separados.
        selected = []
        if not (src and dst):
            selected.extend((False, key, phases) for key, phases in sorted(self.source.groups.items()))
        selected.extend((True, key, phases) for key, phases in sorted(self.source.edges.items()))
        for is_edge, key, phases in selected:
            if is_edge:
                caller, entity, operation = key
                if (src and caller != src) or (dst and entity != dst):
                    continue
                relation = {"caller": caller, "callee": entity, "operation": operation}
            else:
                entity, operation = key
                if (src or dst) and entity != (src or dst):
                    continue
                relation = None
            comparisons = [comparison(stat, phases["reference"][stat], phases["analysis"][stat], scope="operation")
                           for stat in ("p50", "p90") if all(stat in phases[p] for p in PHASES)]
            record = self._record("traces", operation, phases, entity, comparisons=comparisons,
                                  relation=relation, category="application", caveats=caveats)
            record["signal"]["kind"] = "duration"
            result.append(record)
            counts = {p: {k: phases[p][k] for k in ("count", "status_counts")} for p in PHASES}
            count_record = self._record("traces", operation, counts, entity,
                comparisons=[comparison("count", phases["reference"]["count"], phases["analysis"]["count"], scope="operation")],
                relation=relation, category="application", caveats=caveats)
            count_record["signal"]["kind"] = "count"
            result.append(count_record)
        return result or [self._record("traces", "spans", {"status": "no_data", "reason": "Sin spans para estos filtros"}, dst or src, caveats=caveats)]

    def _get_k8s_state(self, service):
        return [self._record("kubernetes", "state", {"status": "not_collected", "reason": K8S_REASON}, service)]

    def _resolve_ip(self, ip):
        return [self._record("kubernetes", "ip", {"status": "not_collected", "reason": K8S_REASON})]
