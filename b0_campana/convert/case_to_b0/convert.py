"""Conversión determinista; únicamente metrics.json y logs.jsonl son entradas."""

from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import re
import statistics

import pyarrow as pa
import pyarrow.parquet as pq
from rca_b0.contracts import PRIVATE_TEXT

from . import __version__


LIMITS = {
    "max_input_bytes": 134217728,
    "max_rows_per_source": 1000000,
    "max_decoded_bytes": 536870912,
    "max_artifact_bytes": 268435456,
    "max_output_bytes": 805306368,
    "max_wall_seconds": 900,
}
SIGNALS = {"cpu": "cpu_usage_cores", "mem": "memory_working_set_bytes"}
CASE_ID = re.compile(r"case-[a-z0-9]{4,32}\Z")
INT64_MIN, INT64_MAX = -(2 ** 63), 2 ** 63 - 1


class ConversionError(ValueError):
    """Error de entrada o de publicación, sin contenido de los logs."""


def fail(code, detail):
    raise ConversionError(f"{code}: {detail}")


def canonical(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True,
                       separators=(",", ":"), allow_nan=False) + "\n").encode("utf-8")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def occupied(path):
    return path.exists() or path.is_symlink()


def epoch(value):
    if not isinstance(value, str) or not value.endswith("Z"):
        fail("CONVERT_WINDOW", "se requiere ISO-8601 UTC terminado en Z")
    try:
        date = datetime.fromisoformat(value[:-1] + "+00:00")
        seconds = (date - datetime(1970, 1, 1, tzinfo=timezone.utc)).total_seconds()
    except (ValueError, TypeError, OverflowError):
        fail("CONVERT_WINDOW", "fecha inválida")
    if not math.isfinite(seconds) or not seconds.is_integer():
        fail("CONVERT_WINDOW", "se requieren segundos enteros")
    return int(seconds)


def window_info(metrics):
    window = metrics["window"]
    pre, post = window["pre_seconds"], window["post_seconds"]
    if any(type(v) is not int or v <= 0 for v in (pre, post)):
        fail("CONVERT_WINDOW", "duraciones enteras positivas requeridas")
    inject = epoch(window["t_inject"])
    start, end = epoch(window["start"]), epoch(window["end"])
    if start != inject - pre or end != inject + post:
        fail("CONVERT_WINDOW", "start/end incoherentes con las duraciones")
    return start, inject, end, pre, post


def metrics_table(metrics, start, end):
    services = sorted(metrics["services"])
    if not services:
        fail("CONVERT_INPUT", "no hay servicios")
    for service in services:
        if not service or "_" in service:
            fail("CONVERT_SERVICE_NAME", "nombre vacío o con guion bajo")
    times, all_times = set(), set()
    columns = {}
    discarded = nonfinite = 0
    # Las marcas se cuentan por muestra de las dos señales mapeadas (por pod).
    for suffix, source in SIGNALS.items():
        for service in services:
            values = {}
            for pod in metrics["services"][service].get("series", {}).get(source, []):
                for point in pod["points"]:
                    t, value = point
                    if (isinstance(t, bool) or not isinstance(t, (int, float))
                            or not math.isfinite(t) or int(t) != t
                            or not INT64_MIN <= t <= INT64_MAX):
                        fail("CONVERT_INPUT", "marca de métrica inválida")
                    t = int(t)
                    all_times.add(t)
                    if not start <= t < end:
                        discarded += 1
                        continue
                    times.add(t)
                    if value is None:
                        continue
                    if isinstance(value, bool) or not isinstance(value, (int, float)):
                        fail("CONVERT_INPUT", "valor de métrica no numérico")
                    if not math.isfinite(value):
                        nonfinite += 1
                        continue
                    values.setdefault(t, []).append(float(value))
            columns[f"{service}_{suffix}"] = values
    ordered = sorted(times)
    if len(ordered) > LIMITS["max_rows_per_source"]:
        fail("CONVERT_ROW_LIMIT", "demasiadas filas de métricas")
    arrays = {"time": pa.array(ordered, type=pa.int64())}
    nulls = {}
    for name, values in columns.items():
        result = []
        for t in ordered:
            samples = values.get(t)
            if not samples:
                result.append(None)
                continue
            try:
                total = math.fsum(samples)
            except OverflowError:
                total = math.inf
            if not math.isfinite(total):
                nonfinite += 1
                total = None
            result.append(total)
        arrays[name] = pa.array(result, type=pa.float64())
        nulls[name] = arrays[name].null_count
    schema = pa.schema([pa.field("time", pa.int64(), nullable=False)] + [
        pa.field(name, pa.float64(), nullable=True) for name in columns])
    table = pa.Table.from_arrays(list(arrays.values()), schema=schema)
    differences = [b - a for a, b in zip(sorted(all_times), sorted(all_times)[1:])]
    counts = {
        "rows": table.num_rows,
        "out_of_range_samples_discarded": discarded,
        "out_of_range_timestamps_discarded": len({t for t in all_times if not start <= t < end}),
        "nonfinite_values_to_null": nonfinite,
        "null_cells_by_column": nulls,
    }
    return table, services, statistics.median(differences) if differences else None, counts


def logs_table(raw):
    rows = []
    counts = {"read": 0, "written": 0, "discarded_missing_service": 0,
              "discarded_invalid_ts": 0, "discarded_private_pattern": 0}
    for position, line in enumerate(raw.splitlines()):
        counts["read"] += 1
        try:
            entry = json.loads(line)
        except (ValueError, UnicodeError):
            fail("CONVERT_INPUT", "línea JSON de logs inválida")
        if not isinstance(entry, dict):
            fail("CONVERT_INPUT", "entrada de log no es objeto")
        service = entry.get("service")
        if not isinstance(service, str) or not service.strip():
            counts["discarded_missing_service"] += 1
            continue
        ts = entry.get("ts_ns")
        if not isinstance(ts, str) or re.fullmatch(r"[+-]?[0-9]+", ts) is None:
            counts["discarded_invalid_ts"] += 1
            continue
        try:
            ts = int(ts)
        except ValueError:
            counts["discarded_invalid_ts"] += 1
            continue
        if not INT64_MIN <= ts <= INT64_MAX:
            counts["discarded_invalid_ts"] += 1
            continue
        message = entry.get("line")
        if not isinstance(message, str):
            fail("CONVERT_INPUT", "line debe ser string")
        if PRIVATE_TEXT.search(message) or PRIVATE_TEXT.search(service):
            counts["discarded_private_pattern"] += 1
            continue
        rows.append((ts, service, position, message))
        if len(rows) > LIMITS["max_rows_per_source"]:
            fail("CONVERT_ROW_LIMIT", "demasiadas filas de logs")
    rows.sort(key=lambda row: row[:3])
    counts["written"] = len(rows)
    table = pa.table({
        "timestamp": pa.array([r[0] for r in rows], type=pa.int64()),
        "container_name": pa.array([r[1] for r in rows], type=pa.string()),
        "message": pa.array([r[3] for r in rows], type=pa.string()),
    })
    return table, counts


def parquet_bytes(table):
    sink = pa.BufferOutputStream()
    pq.write_table(table, sink, compression="snappy", use_dictionary=False,
                   version="2.6", write_statistics=True, row_group_size=65536)
    return sink.getvalue().to_pybytes()


def convert_case(case_dir, out_root, purpose, authorization_basis, campaign_scope=None):
    case_dir, root = Path(case_dir), Path(out_root)
    case_id = case_dir.name
    if CASE_ID.fullmatch(case_id) is None:
        fail("CONVERT_CASE_ID", "nombre de carpeta de caso inválido")
    if not isinstance(authorization_basis, str) or not authorization_basis.strip():
        fail("CONVERT_AUTHORIZATION", "fundamento de autorización vacío")
    scope = None
    if purpose == "campaign_evaluation":
        if not isinstance(campaign_scope, str) or not campaign_scope:
            fail("CONVERT_SCOPE", "campaign_scope obligatorio")
        scope = campaign_scope.split(",")
        if any(CASE_ID.fullmatch(item) is None for item in scope):
            fail("CONVERT_SCOPE", "identificador inválido en campaign_scope")
        scope = sorted(set(scope))
        if case_id not in scope:
            fail("CONVERT_SCOPE", "caso fuera de campaign_scope")
    elif purpose == "development_integration":
        if campaign_scope is not None:
            fail("CONVERT_SCOPE", "campaign_scope prohibido")
    else:
        fail("CONVERT_PURPOSE", "propósito inválido")
    if not root.is_dir():
        fail("CONVERT_OUTPUT", "out-root debe existir y ser directorio")
    root = root.resolve()
    folder = root / "inputs" / case_id
    permit_path = root / "permits" / f"{case_id}.permit.json"
    audit_path = root / "audit" / f"{case_id}.conversion_audit.json"
    for parent in (root / "inputs", root / "permits", root / "audit"):
        if parent.is_symlink() or (parent.exists() and not parent.is_dir()):
            fail("CONVERT_OUTPUT", "contenedor de salida inválido")
    if any(occupied(path) for path in (folder, permit_path, audit_path)):
        fail("CONVERT_EXISTS", "la salida del caso ya existe")
    # Nombres literales: ninguna otra fuente del exportador se abre.
    metrics_path = case_dir / "metrics.json"
    logs_path = case_dir / "logs.jsonl"
    if case_dir.is_symlink() or metrics_path.is_symlink() or logs_path.is_symlink():
        fail("CONVERT_INPUT", "no se admiten enlaces simbólicos de entrada")
    if any(path.stat().st_size > LIMITS["max_input_bytes"] for path in (metrics_path, logs_path)):
        fail("CONVERT_INPUT_LIMIT", "fuente demasiado grande")
    metrics_raw = metrics_path.read_bytes()
    logs_raw = logs_path.read_bytes()
    try:
        metrics = json.loads(metrics_raw)
        start, inject, end, pre, post = window_info(metrics)
        mt, services, step, metric_counts = metrics_table(metrics, start, end)
        lt, log_counts = logs_table(logs_raw)
    except (KeyError, AttributeError, UnicodeError, json.JSONDecodeError):
        fail("CONVERT_INPUT", "estructura de entrada inválida")
    manifest_name = f"{case_id}_experiment_manifest.json"
    metric_name, log_name = f"{case_id}_metrics.parquet", f"{case_id}_logs.parquet"
    manifest = {
        "case_id": case_id, "manifest_version": "0.1.0",
        "sources": {"metrics": metric_name, "logs": log_name},
        "temporal_policy": {
            "interval_convention": "[start,end)",
            "reference": {"start": start, "end": inject},
            "analysis": {"start": inject, "end": end},
        },
    }
    artifacts = {folder / manifest_name: canonical(manifest),
                 folder / metric_name: parquet_bytes(mt),
                 folder / log_name: parquet_bytes(lt)}
    created_files, created_dirs = [], []
    try:
        for parent in (root / "inputs", root / "permits", root / "audit"):
            try:
                parent.mkdir()
                created_dirs.append(parent)
            except FileExistsError:
                if parent.is_symlink() or not parent.is_dir():
                    fail("CONVERT_OUTPUT", "contenedor de salida inválido")
        folder.mkdir()  # Reserva exclusiva; nunca reutiliza el directorio del caso.
        created_dirs.append(folder)

        def write_new(path, data):
            with path.open("xb") as stream:
                created_files.append(path)
                stream.write(data)

        for path, data in artifacts.items():
            write_new(path, data)
        # Hashes de bytes finales releídos del disco, no de representaciones JSON.
        hashes = {path.relative_to(root).as_posix(): sha(path.read_bytes()) for path in artifacts}
        permit = {
            "version": "2.0.0-i5a", "case_id": case_id,
            "approved_root": str(folder.resolve()), "manifest_file": manifest_name,
            "manifest_sha256": hashes[(folder / manifest_name).relative_to(root).as_posix()],
            "sources": {kind: {"file": name, "sha256": hashes[(folder / name).relative_to(root).as_posix()]}
                        for kind, name in (("metrics", metric_name), ("logs", log_name))},
            "excluded_from_reserved": purpose == "development_integration",
            "authorization_basis": authorization_basis,
            "timestamp_units": {"metrics": "s", "logs": "ns"},
            "limits": dict(LIMITS), "data_kind": "historical", "purpose": purpose,
        }
        if scope is not None:
            permit["campaign_scope"] = scope
        write_new(permit_path, canonical(permit))
        hashes[permit_path.relative_to(root).as_posix()] = sha(permit_path.read_bytes())
        audit = {
            "converter_version": __version__,
            "input_sha256": {"metrics.json": sha(metrics_raw), "logs.jsonl": sha(logs_raw)},
            "window": {"ref_start": start, "t_inject": inject, "analysis_end_exclusive": end,
                       "pre_seconds": pre, "post_seconds": post},
            "detected_step_seconds": step, "services": services,
            "mapped_signals": dict(SIGNALS), "pod_collapse_rule": "sum_per_timestamp",
            "metrics": metric_counts, "logs": log_counts, "output_sha256": hashes,
        }
        write_new(audit_path, canonical(audit))
    except BaseException:
        for path in reversed(created_files):
            path.unlink()
        for path in reversed(created_dirs):
            try:
                path.rmdir()
            except OSError:
                pass
        raise
    return f"inputs/{case_id}/{manifest_name}"
