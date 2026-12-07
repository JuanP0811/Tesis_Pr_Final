"""Casos RCAEval convertidos (offline_case.json): snapshot del controlador y backend de herramientas.

Aditivo: los casos del exportador propio (manifest.json) no pasan por aquí salvo por make_backend, que les
añade la misma paginación. Las consultas reutilizan OfflineParquetBackend de agent_runtime, alimentado desde el
snapshot preparado (las sesiones no leen el parquet), y describen las herramientas según lo que este conjunto
de datos realmente contiene.

p1-0.3.2 (docs/PREREGISTRO_ARREGLO_INFRA.md):
- D1: query_traces entrega cada llamada con perspectiva cliente y servidor.
- D2: paginación (paging.py).
- D3: descripciones correctas.
- D5: aviso de serie ausente en una ventana.
- D6: nota de nombres por fuente.
"""

from copy import deepcopy
from pathlib import Path
import re

from .io import read_json

OFFLINE_FILE = "offline_case.json"
FORMAT = "rcaeval-offline-0.1"
PROMPT_VARIANT = "rcaeval"
OFFLINE_KEYS = {"format", "case_id", "dataset", "windows", "services", "entities", "capabilities",
                "availability", "metrics", "logs", "topology", "kubernetes", "ips", "warnings",
                "trace_emitters", "trace_groups", "trace_edges", "trace_orphans", "log_messages",
                "taxonomy", "entity_types"}
CONTEXT_NOTES = ["Ventanas de observación; no se comunica el origen de sus límites.",
                 "Este conjunto de datos no incluye estado de Kubernetes: solo métricas, logs y trazas.",
                 "Algunas entidades aparecen con nombres distintos según la fuente (por ejemplo, frontend en métricas "
                 "y logs, y frontendservice en trazas); list_services indica qué fuentes tiene cada nombre."]
# Descripciones de las herramientas para este conjunto de datos. Las del exportador propio describen
# otra recolección (métricas por pod, severidad, fotografía de Kubernetes, aristas cliente) y aquí serían falsas.
TOOL_DESCRIPTIONS = {
    "get_topology": (
        "Devuelve las llamadas observadas en las trazas (llamador, destino y operación), reconstruidas emparejando "
        "el span del llamador con el span del destino. Es incompleta: un servicio que no emite spans propios no "
        "aparece como destino, aunque reciba llamadas (sus operaciones pueden verse en query_traces como "
        "operaciones sin emparejar del llamador). No implica actividad medida y no autoriza citas."),
    "query_metrics": (
        "Para un servicio, devuelve agregados de la ventana PRE y de la ventana POST (n, media, mediana, p90, "
        "mínimo y máximo) de las series pedidas: cpu, mem, diskio, socket, workload (tasa de solicitudes), "
        "error (tasa de errores), latency-50 y latency-90. No todos los servicios tienen todas las series. "
        "Las unidades no están certificadas. No hay series por pod, límites de recursos, reinicios ni motivos "
        "de terminación."),
    "query_logs": (
        "Para un servicio y una fase (PRE o POST), devuelve los mensajes agrupados por plantilla, ordenados por su "
        "conteo en esa fase, con su conteo en PRE y en POST. Devuelve 10 plantillas por defecto (hasta 100 con "
        "max_groups); filtra con text para buscar un mensaje concreto. No se recolecta severidad. La ausencia de "
        "líneas no prueba ausencia de actividad."),
    "query_traces": (
        "Devuelve agregados de spans en PRE y en POST: conteo, códigos de estado (status_counts) y duración p50 y "
        "p90. Cada llamada entre servicios se entrega con dos perspectivas, indicadas en relation.perspective: "
        "client (medida por el llamador; incluye red, colas y el tiempo en el destino) y server (tiempo dentro "
        "del destino para las llamadas de ese llamador; excluye red y espera previa). Además se entregan las "
        "operaciones de cada servicio sin emparejar con el otro extremo (entradas, llamadas a servicios que no "
        "emiten spans u operaciones internas) y el agregado servidor de todos los llamadores. Filtra con src "
        "(llamador) y dst (destino); sin filtros devuelve todo. No sumes perspectivas de una misma llamada. La "
        "ausencia de spans no prueba ausencia de actividad."),
    "get_k8s_state": (
        "Este conjunto de datos no incluye estado de Kubernetes: la respuesta indica que la fuente no se "
        "recolectó. No es evidencia de normalidad."),
    "resolve_ip": (
        "Este conjunto de datos no incluye la tabla de direcciones del clúster: la respuesta indica que la "
        "fuente no se recolectó."),
}
CLIENT_NOTE = "Perspectiva cliente: duración medida por el llamador; incluye red, colas y el tiempo en el destino."
SERVER_NOTE = ("Perspectiva servidor: tiempo dentro del destino para las llamadas de este llamador; excluye la red y "
               "la espera previa a que el destino atienda.")
AGGREGATE_NOTE = "Perspectiva servidor, agregada sobre todos los llamadores de esta operación."
UNPAIRED_NOTE = ("Sin emparejar: no se encontró el span del otro extremo (destino sin spans propios, operación de "
                 "entrada u operación interna). Perspectiva no acreditada.")
PERSPECTIVE_NOTE = "Una misma llamada aparece con perspectiva cliente y servidor: no sumar ambas."
TOPOLOGY_NOTE = ("Llamadas observadas en spans emparejados; incompleta: los servicios sin spans propios no aparecen "
                 "como destino. No acredita actividad medida.")


def is_offline_case(case_dir):
    return (Path(case_dir) / OFFLINE_FILE).is_file()


def source_manifest(case_dir):
    """Archivo cuyo hash identifica el caso de origen en el recibo y en las políticas de release."""
    return Path(case_dir) / (OFFLINE_FILE if is_offline_case(case_dir) else "manifest.json")


def is_offline_snapshot(snapshot):
    return isinstance(snapshot, dict) and snapshot.get("format") == FORMAT


def prompt_variant(snapshot):
    return PROMPT_VARIANT if is_offline_snapshot(snapshot) else None


def load_offline_case(case_dir, *, case_id):
    value = read_json(Path(case_dir) / OFFLINE_FILE)
    if not isinstance(value, dict) or value.get("format") != FORMAT:
        raise ValueError("offline_case.json con formato no soportado")
    snapshot = deepcopy(value["snapshot"])
    if snapshot.get("case_id") != case_id:
        raise ValueError("case_id del caso convertido no coincide")
    snapshot.update(format=FORMAT, trace_groups=value["trace_groups"], trace_edges=value["trace_edges"],
                    trace_orphans=value["trace_orphans"], log_messages=value["log_messages"],
                    taxonomy=value["taxonomy"], entity_types=value["entity_types"])
    snapshot.pop("traces", None)
    return snapshot


def validate_offline_snapshot(snapshot):
    if set(snapshot) != OFFLINE_KEYS or not re.fullmatch(r"case-[0-9]{4,8}", snapshot["case_id"]):
        raise ValueError("Snapshot offline inválido")
    entities, services = snapshot["entities"], snapshot["services"]
    if (not services or len(set(entities)) != len(entities) or not set(services) <= set(entities)
            or any(not isinstance(s, str) or not s.strip() for s in entities)):
        raise ValueError("Servicios inválidos")
    windows = snapshot["windows"]
    if set(windows) != {"reference", "analysis"}:
        raise ValueError("Ventanas inválidas")
    for window in windows.values():
        if set(window) != {"start", "end"} or any(type(x) is not int or x < 0 for x in window.values()) or window["start"] >= window["end"]:
            raise ValueError("Ventanas inválidas")
    if windows["reference"]["end"] > windows["analysis"]["start"]:
        raise ValueError("Ventanas solapadas")
    if set(snapshot["availability"]) != set(entities):
        raise ValueError("Disponibilidad incompleta")
    if snapshot["kubernetes"] or snapshot["ips"] or snapshot["logs"]:
        raise ValueError("El caso offline no debe traer Kubernetes, IPs ni logs en línea")


def _legacy():
    from . import legacy  # noqa: F401  (carga agent_runtime desde su ruta exacta)
    from agent_runtime.case_source import CaseSource
    from agent_runtime.offline_source import OfflineParquetBackend, PHASES, normalize_offline_message
    from agent_runtime.llm import ToolSpec
    return CaseSource, OfflineParquetBackend, PHASES, normalize_offline_message, ToolSpec


def normalize_operation(operation):
    """Nombre de operación sin las variantes de prefijo que usan los clientes y servidores de cada lenguaje."""
    operation = operation.lstrip("/")
    return operation[len("grpc."):] if operation.startswith("grpc.") else operation


def trace_calls(groups, edges):
    """Empareja cada arista (span servidor con padre en el llamador) con el span cliente del llamador.

    Devuelve (llamadas, agregados_servidor, sin_emparejar):
    - llamadas: (llamador, destino, op_servidor, op_cliente o None, fases_servidor, fases_cliente o None);
    - agregados_servidor: claves (entidad, op) de grupos que son el lado servidor de alguna arista;
    - sin_emparejar: claves del resto de grupos.

    El emparejamiento solo compara el nombre de operación normalizado dentro del mismo llamador: no infiere
    servicios a partir de nombres.
    """
    by_entity = {}
    for entity, operation in groups:
        by_entity.setdefault(entity, []).append(operation)
    calls, used, aggregates = [], set(), set()
    for (caller, callee, operation), phases in sorted(edges.items()):
        candidates = [o for o in by_entity.get(caller, ())
                      if normalize_operation(o) == normalize_operation(operation) and (caller, o) != (callee, operation)]
        client = candidates[0] if len(candidates) == 1 else None
        if client is not None:
            used.add((caller, client))
        if (callee, operation) in groups:
            aggregates.add((callee, operation))
        calls.append((caller, callee, operation, client, phases, groups[(caller, client)] if client else None))
    unpaired = sorted(set(groups) - used - aggregates)
    return calls, sorted(aggregates), unpaired


def make_backend(snapshot, *, role, max_result_chars):
    """Backend de herramientas para un snapshot ya preparado, con paginación en ambos tipos de caso."""
    from .legacy import FrozenSource, OnlineToolBackend
    from .paging import paged
    if not is_offline_snapshot(snapshot):
        return paged(OnlineToolBackend)(FrozenSource(snapshot), role=role, max_result_chars=max_result_chars)
    CaseSource, OfflineParquetBackend, PHASES, normalize, ToolSpec = _legacy()
    from agent_runtime.offline_source import UNIT_NOTE, comparison

    class SnapshotOfflineSource(CaseSource):
        """La interfaz que OfflineParquetBackend espera de OfflineParquetSource, desde el snapshot."""

        def __init__(self, value):
            self._value = deepcopy(value)
            self.taxonomy = deepcopy(value["taxonomy"])
            self.entity_types = deepcopy(value["entity_types"])
            self.orphans = value["trace_orphans"]
            self.groups = {(e, o): deepcopy(p) for e, o, p in value["trace_groups"]}
            self.edges = {(c, e, o): deepcopy(p) for c, e, o, p in value["trace_edges"]}
            self._messages = value["log_messages"]

        def snapshot(self):
            return deepcopy(self._value)

        def query_log_groups(self, service, text=None):
            # Mismo resultado que OfflineParquetSource.query_log_groups sobre el parquet original.
            groups = {}
            for message, reference, analysis in self._messages.get(service, []):
                if text is not None and text.casefold() not in message.casefold():
                    continue
                counts = groups.setdefault(normalize(message), {p: 0 for p in PHASES})
                counts[PHASES[0]] += reference
                counts[PHASES[1]] += analysis
            return {t: c for t, c in groups.items() if any(c.values())}

    class RcaevalBackend(OfflineParquetBackend):
        @property
        def specifications(self):
            specs = []
            for s in super().specifications:
                parameters = deepcopy(s.parameters)
                # C7 (AUDITORIA_PRECONGELAMIENTO): sin severidad recolectada, el parámetro se publicaba con una
                # enumeración vacía que ningún valor satisface. Se retira; pasarlo sigue siendo un error.
                if s.name == "query_logs" and not parameters["properties"].get("severity", {"enum": [1]})["enum"]:
                    del parameters["properties"]["severity"]
                specs.append(ToolSpec(s.name, TOOL_DESCRIPTIONS.get(s.name, s.description), parameters))
            return tuple(specs)

        def _query_metrics(self, service, metrics):
            records = super()._query_metrics(service, metrics)
            for record in records:
                data = record.get("data")
                if not isinstance(data, dict) or not all(isinstance(data.get(p), dict) for p in PHASES):
                    continue
                present = {p: data[p].get("n_valid", 0) > 0 for p in PHASES}
                if present["analysis"] and not present["reference"]:
                    record["caveats"].append("La serie no tiene muestras en PRE y sí en POST: aparece durante la "
                                             "ventana de análisis. No se imputa ningún valor para PRE.")
                elif present["reference"] and not present["analysis"]:
                    record["caveats"].append("La serie tiene muestras en PRE y ninguna en POST: deja de registrarse "
                                             "en la ventana de análisis. No se imputa ningún valor para POST.")
            return records

        def _trace_records(self, entity, operation, phases, relation, notes):
            caveats = [UNIT_NOTE, PERSPECTIVE_NOTE, "Spans cuyo padre no está en el caso: " + str(self.source.orphans), *notes]
            comparisons = [comparison(stat, phases["reference"][stat], phases["analysis"][stat], scope="operation")
                           for stat in ("p50", "p90") if all(stat in phases[p] for p in PHASES)]
            duration = self._record("traces", operation, phases, entity, comparisons=comparisons,
                                    relation=relation, category="application", caveats=caveats)
            duration["signal"]["kind"] = "duration"
            counts = {p: {k: phases[p][k] for k in ("count", "status_counts")} for p in PHASES}
            count = self._record("traces", operation, counts, entity, comparisons=[
                comparison("count", phases["reference"]["count"], phases["analysis"]["count"], scope="operation")],
                relation=relation, category="application", caveats=caveats)
            count["signal"]["kind"] = "count"
            return [duration, count]

        def _query_traces(self, src=None, dst=None):
            calls, aggregates, unpaired = trace_calls(self.source.groups, self.source.edges)
            result = []
            for caller, callee, server_op, client_op, server, client in calls:
                if (src and caller != src) or (dst and callee != dst):
                    continue
                if client is not None:
                    result += self._trace_records(caller, client_op, client, {
                        "caller": caller, "callee": callee, "operation": client_op, "perspective": "client"},
                        [CLIENT_NOTE])
                notes = [SERVER_NOTE] if client is not None else [
                    SERVER_NOTE, "No se encontró el span cliente del llamador para esta llamada."]
                result += self._trace_records(callee, server_op, server, {
                    "caller": caller, "callee": callee, "operation": server_op, "perspective": "server"}, notes)
            if not (src and dst):
                for keys, note in ((aggregates, AGGREGATE_NOTE), (unpaired, UNPAIRED_NOTE)):
                    for entity, operation in keys:
                        if (src or dst) and entity != (src or dst):
                            continue
                        result += self._trace_records(entity, operation, self.source.groups[(entity, operation)],
                                                      None, [note])
            if result:
                return result
            target = dst or src
            data = (self._availability(target, "traces") if target else
                    {"status": "no_data", "reason": "Sin spans para estos filtros"})
            if data.get("status") == "available":
                data = {"status": "no_data", "reason": "Sin spans para estos filtros"}
            return [self._record("traces", "spans", data, target, caveats=[UNIT_NOTE, PERSPECTIVE_NOTE])]

    return paged(RcaevalBackend)(SnapshotOfflineSource(snapshot), role=role, max_result_chars=max_result_chars)
