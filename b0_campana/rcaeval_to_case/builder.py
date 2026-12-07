"""Purely local, create-only conversion using standard Python and pyarrow."""

from collections import Counter, defaultdict
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import shutil

import pyarrow.parquet as pq


CANDIDATE_SERVICES = ["adservice", "cartservice", "checkoutservice", "currencyservice",
                      "emailservice", "frontend", "paymentservice", "productcatalogservice",
                      "recommendationservice", "shippingservice"]
ALWAYS_EXCLUDED = ("loadgenerator", "redis-cart", "jaeger", "redis")
TRACE_EMITTERS = ["frontend", "checkoutservice", "currencyservice", "emailservice",
                  "paymentservice", "productcatalogservice", "recommendationservice"]
TRACE_NON_EMITTERS = ["shippingservice", "cartservice", "adservice"]
TRACE_SERVICE_NAME_FIX = {"frontendservice": "frontend"}
TOPOLOGY_FILE_SHA256 = "8da1876131a9080b2d7f2e31125989169c72a6fadc6a349ee5872c624829d71d"

NON_EMITTER_REASON = "El servicio no emite spans (no instrumentado). No interpretar como 'normal'."
NO_DATA_REASON = "Sin trazas recuperadas; no demuestra ausencia de actividad."
K8S_NOTE = "Fuente histórica (RCAEval): no hay snapshot de pods ni telemetría de Kubernetes para este caso."
AGGREGATION = "por (origen, destino, operacion) y fase; duracion en ms; percentiles con interpolacion lineal"
PHASE_CONVENTION = "PRE=[start, t_inject) ; POST=[t_inject, end]"


def _write_json(path, value):
    with path.open("x", encoding="utf-8", newline="\n") as handle:
        json.dump(value, handle, ensure_ascii=False, allow_nan=False, indent=2)
        handle.write("\n")


def _window(manifest):
    policy = manifest["temporal_policy"]
    start, inject = policy["reference"]["start"], policy["reference"]["end"]
    analysis_start, end = policy["analysis"]["start"], policy["analysis"]["end"]
    if any(type(value) is not int for value in (start, inject, analysis_start, end)):
        raise ValueError("Temporal window boundaries must be integer epoch seconds")
    if inject != analysis_start or not start <= inject <= end:
        raise ValueError("Expected reference.start <= reference.end == analysis.start <= analysis.end")

    def iso(value):
        return datetime.fromtimestamp(value, timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")

    return {
        "start": iso(start), "t_inject": iso(inject), "end": iso(end),
        "pre_seconds": inject - start, "post_seconds": end - inject,
        "phase_convention": PHASE_CONVENTION,
    }, (start, inject, end)


def _metrics(table, window):
    times = table.column("time").to_pylist()
    services = {}
    for service in CANDIDATE_SERVICES:
        series = {}
        for suffix, signal in (("cpu", "cpu_usage_cores"), ("mem", "memory_working_set_bytes")):
            column = f"{service}_{suffix}"
            points = []
            if column in table.column_names:
                for timestamp, value in zip(times, table.column(column).to_pylist()):
                    value = None if value is None or math.isnan(value) else float(value)
                    points.append([timestamp, value])
            series[signal] = [{"labels": {"pod": service}, "points": points}]
        series["container_ready"] = []
        services[service] = {"series": series, "over_time": {}}
    return {"window": window, "services": services}


def _write_logs(path, table):
    # Restringido a los servicios candidatos: el universo de entidades del pipeline
    # se deriva de metrics.json (solo los 10 candidatos); dejar pasar nombres de
    # contenedor ajenos (p. ej. "redis") filtraría a una entidad fantasma aguas abajo.
    with path.open("x", encoding="utf-8", newline="\n") as handle:
        for row in table.to_pylist():
            if row["container_name"] not in CANDIDATE_SERVICES:
                continue
            entry = {"service": row["container_name"],
                     "ts_ns": str(row["timestamp"] * 1_000_000_000), "line": row["message"]}
            handle.write(json.dumps(entry, ensure_ascii=False, allow_nan=False) + "\n")


def _percentile(values, fraction):
    position = (len(values) - 1) * fraction
    lower = math.floor(position)
    upper = math.ceil(position)
    return round(values[lower] + (values[upper] - values[lower]) * (position - lower), 3)


def _phase_summary(samples):
    durations = sorted(duration for duration, _ in samples)
    return {
        "count": len(samples), "error_count": sum(error for _, error in samples),
        "p50_ms": _percentile(durations, 0.5) if samples else None,
        "p90_ms": _percentile(durations, 0.9) if samples else None,
    }


def _traces(table, window, bounds):
    # RCAEval no trae span.kind: cada llamada RPC queda como DOS filas (una del
    # lado que llama, sin prefijo "grpc." consistente; otra del lado que atiende,
    # con prefijos inconsistentes "grpc."/"/..." según la librería). Distinguir por
    # texto de operationName es frágil (se verificó: 3 variantes de prefijo en los
    # datos reales). La señal fiable es ESTRUCTURAL: en cada par padre->hijo que
    # cruza de servicio, el padre es quien registra la medición percibida por quien
    # llama (incluye red+cola), igual que el exportador real usa el span CLIENT
    # (no el SERVER) como arista. Por eso se usa duración/operación/error/marca de
    # tiempo del PADRE, nunca del hijo, al cruzar de servicio.
    rows = table.to_pylist()
    index = {(row["traceID"], row["spanID"]): row for row in rows}
    normalize = lambda row: TRACE_SERVICE_NAME_FIX.get(row["serviceName"], row["serviceName"])
    counts = Counter(normalize(row) for row in rows)
    groups = defaultdict(lambda: {"PRE": [], "POST": []})
    start, inject, end = (value * 1_000_000 for value in bounds)
    for row in rows:
        child_service = normalize(row)
        parent_id = row["parentSpanID"]
        parent = index.get((row["traceID"], parent_id)) if parent_id else None
        if parent is None:
            source, target = "__root__", child_service
            measured = row
        else:
            parent_service = normalize(parent)
            if parent_service == child_service:
                continue  # anidamiento dentro del mismo servicio: no es una llamada de red.
            source, target, measured = parent_service, child_service, parent
        if source in ALWAYS_EXCLUDED or target in ALWAYS_EXCLUDED:
            continue
        if source not in CANDIDATE_SERVICES and source != "__root__" and target not in CANDIDATE_SERVICES:
            continue
        timestamp = measured["startTime"]
        if start <= timestamp < inject:
            phase = "PRE"
        elif inject <= timestamp < end:
            phase = "POST"
        else:
            continue
        groups[(source, target, measured["operationName"])][phase].append(
            (measured["duration"] / 1000.0, measured["statusCode"] != 0))
    statuses = {}
    for service in CANDIDATE_SERVICES:
        if service in TRACE_NON_EMITTERS:
            statuses[service] = {"status": "unavailable", "reason": NON_EMITTER_REASON}
        elif counts[service]:
            statuses[service] = {"status": "available", "traces_fetched": counts[service]}
        else:
            statuses[service] = {"status": "no_data", "reason": NO_DATA_REASON}
    edges = []
    for (source, target, operation), phases in sorted(groups.items()):
        edges.append({"source": source, "target": target, "operation": operation,
                      "PRE": _phase_summary(phases["PRE"]), "POST": _phase_summary(phases["POST"])})
    return {
        "window": window, "aggregation": AGGREGATION, "raw_spans_included": False,
        "available": True, "partial": False, "reliable": True,
        "unique_traces": len({row["traceID"] for row in rows}),
        "traces_returned_per_service": {service: counts[service] for service in TRACE_EMITTERS if counts[service]},
        "service_trace_status": statuses, "edges": edges,
    }


def _missing(case_id, window):
    return {
        "case_id": case_id, "window": window,
        "missing": [{"source": "jaeger", "signal": "traces", "reason": "unavailable",
                     "service": service, "detail": NON_EMITTER_REASON} for service in TRACE_NON_EMITTERS],
        "caveats": [{"source": "kubectl", "signal": "pods", "note": K8S_NOTE}],
        "summary": {"jaeger": {"unavailable": len(TRACE_NON_EMITTERS)}},
    }


def build_case(rcaeval_case_dir, out_case_dir, case_id):
    """Read four raw files and create six exporter files; remove output on failure.

    The output directory must not exist. Its parent must already exist.
    """
    if not isinstance(case_id, str) or not case_id or case_id in (".", "..") or any(
            character in case_id for character in ("/", "\\", "\x00")):
        raise ValueError("case_id must be a nonempty filename prefix without path separators")
    source, output = Path(rcaeval_case_dir), Path(out_case_dir)
    # Outside the try: a failed mkdir must never remove a pre-existing directory.
    output.mkdir()
    try:
        with (source / f"{case_id}_experiment_manifest.json").open(encoding="utf-8") as handle:
            window, bounds = _window(json.load(handle))
        _write_json(output / "manifest.json", {"case_id": case_id, "topology_file_sha256": TOPOLOGY_FILE_SHA256})
        metrics = pq.read_table(source / f"{case_id}_metrics.parquet")
        _write_json(output / "metrics.json", _metrics(metrics, window))
        logs = pq.read_table(source / f"{case_id}_logs.parquet")
        _write_logs(output / "logs.jsonl", logs)
        _write_json(output / "k8s_state.json", {"events_grouped": []})
        traces = pq.read_table(source / f"{case_id}_traces.parquet")
        _write_json(output / "traces_agg.json", _traces(traces, window, bounds))
        _write_json(output / "missing_signals.json", _missing(case_id, window))
    except BaseException:
        shutil.rmtree(output)
        raise
