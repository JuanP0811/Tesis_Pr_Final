"""Valida cuatro entradas explícitas; conserva los bytes Parquet sin transformarlos."""

import hashlib
import json
from pathlib import Path
import re
import stat

import pyarrow as pa
import pyarrow.parquet as pq

from . import __version__


LIMITS = {
    "max_input_bytes": 134217728,
    "max_rows_per_source": 1000000,
    "max_decoded_bytes": 536870912,
    "max_artifact_bytes": 268435456,
    "max_output_bytes": 805306368,
    "max_wall_seconds": 900,
}
CASE_ID = re.compile(r"case-[a-z0-9]{4,32}\Z")
# Intersección explícita con el contrato del consumidor instalado; ver INFORME.
PILOT_CASE_ID = re.compile(r"case-(?:[0-9]{4,8}|dev[0-9]{4})\Z")
TIMESTAMP_UNITS = {"metrics": "s", "logs": "s", "traces": "us"}
MANIFEST_MAX_BYTES = 1048576


class ConversionError(ValueError):
    """Diagnóstico estable sin datos ni excepciones crudas de las fuentes."""


def fail(code, detail):
    raise ConversionError(f"CONVERT_RCAEVAL_{code}: {detail}")


def canonical(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True,
                       separators=(",", ":"), allow_nan=False) + "\n").encode("utf-8")


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def occupied(path):
    return path.exists() or path.is_symlink()


def check_chain(path):
    # No resolve() antes de comprobar: ocultaría enlaces de los antecesores.
    if any(part.is_symlink() for part in (path, *path.parents)):
        fail("SYMLINK", "no se admiten enlaces simbólicos")


def read_input(path, maximum):
    check_chain(path)
    if not stat.S_ISREG(path.stat().st_mode):
        fail("INPUT", "se requiere un archivo regular")
    if path.stat().st_size > maximum:
        fail("INPUT_LIMIT", "archivo de entrada demasiado grande")
    with path.open("rb") as stream:
        raw = stream.read(maximum + 1)
    if len(raw) > maximum:
        fail("INPUT_LIMIT", "archivo de entrada demasiado grande")
    return raw


def parse_manifest(raw, case_id, sources):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                fail("MANIFEST", "claves JSON duplicadas")
            result[key] = value
        return result

    def nonfinite(value):
        fail("MANIFEST", "constante JSON no finita")

    try:
        doc = json.loads(raw, object_pairs_hook=pairs, parse_constant=nonfinite)
    except (ValueError, UnicodeError, RecursionError) as exc:
        if isinstance(exc, ConversionError):
            raise
        fail("MANIFEST", "JSON inválido")
    if (not isinstance(doc, dict) or doc.get("case_id") != case_id
            or doc.get("manifest_version") != "0.1.0"):
        fail("MANIFEST", "identidad o versión inválida")
    if doc.get("sources") != sources:
        fail("SOURCES", "se requieren las tres fuentes con nombres exactos")
    temporal = doc.get("temporal_policy")
    if not isinstance(temporal, dict) or temporal.get("interval_convention") != "[start,end)":
        fail("WINDOW", "convención de intervalo inválida")
    windows = {}
    for name in ("reference", "analysis"):
        window = temporal.get(name)
        if not isinstance(window, dict):
            fail("WINDOW", "ventana ausente o inválida")
        start, end = window.get("start"), window.get("end")
        if type(start) is not int or type(end) is not int or not 60 <= end - start <= 3600:
            fail("WINDOW", "se requieren ventanas enteras de 60 a 3600 segundos")
        windows[name] = {"start": start, "end": end}
    if windows["reference"]["end"] != windows["analysis"]["start"]:
        fail("WINDOW", "ventanas no contiguas")
    return {"case_id": case_id, "manifest_version": "0.1.0", "sources": sources,
            "temporal_policy": {"interval_convention": "[start,end)", **windows}}


def validate_parquet(raw, kind):
    try:
        with pq.ParquetFile(pa.BufferReader(raw)) as parquet:
            if parquet.metadata.num_rows > LIMITS["max_rows_per_source"]:
                fail("ROW_LIMIT", "demasiadas filas en una fuente")
            schema = parquet.schema_arrow
            if kind == "metrics":
                if schema.names.count("time") != 1 or schema.field("time").type != pa.int64():
                    fail("SCHEMA", "metrics requiere time int64")
            elif kind == "logs":
                expected = {"timestamp": pa.int64(), "container_name": pa.string(),
                            "message": pa.string()}
                if (len(schema) != 3 or set(schema.names) != set(expected)
                        or any(schema.field(k).type != v for k, v in expected.items())):
                    fail("SCHEMA", "esquema de logs inválido")
            # Traces no tiene lista cerrada; no se decodifican valores de ninguna fuente.
    except ConversionError:
        raise
    except (pa.ArrowException, OSError, ValueError, TypeError):
        fail("PARQUET", "fuente Parquet ilegible")


def write_new(path, data, created_files):
    with path.open("xb") as stream:
        created_files.append(path)
        stream.write(data)


def convert_case(case_dir, out_root, purpose, authorization_basis, campaign_scope=None):
    """Publica un caso validado; devuelve la ruta POSIX relativa del manifest."""
    try:
        return _convert_case(case_dir, out_root, purpose, authorization_basis, campaign_scope)
    except ConversionError:
        raise
    except FileExistsError:
        fail("EXISTS", "un destino ya existe")
    except OSError:
        fail("IO", "no se pudo completar la operación de archivos")


def _convert_case(case_dir, out_root, purpose, authorization_basis, campaign_scope):
    case_dir, root = Path(case_dir).absolute(), Path(out_root).absolute()
    case_id = case_dir.name
    if CASE_ID.fullmatch(case_id) is None or PILOT_CASE_ID.fullmatch(case_id) is None:
        fail("CASE_ID", "identificador inválido o incompatible con PilotPermit")
    if not isinstance(authorization_basis, str) or not authorization_basis.strip():
        fail("AUTHORIZATION", "fundamento de autorización vacío")
    scope = None
    if purpose == "campaign_evaluation":
        if not isinstance(campaign_scope, str) or not campaign_scope:
            fail("SCOPE", "campaign_scope obligatorio")
        scope = campaign_scope.split(",")
        if (not 1 <= len(scope) <= 64 or scope != sorted(set(scope))
                or any(CASE_ID.fullmatch(item) is None or PILOT_CASE_ID.fullmatch(item) is None
                       for item in scope) or case_id not in scope):
            fail("SCOPE", "alcance inválido, duplicado, desordenado o sin el caso")
    elif purpose == "development_integration":
        if campaign_scope is not None:
            fail("SCOPE", "campaign_scope prohibido en desarrollo")
    else:
        fail("PURPOSE", "propósito inválido")
    check_chain(root)
    if not root.is_dir():
        fail("OUTPUT", "out-root debe existir y ser directorio")
    root = root.resolve()
    folder = root / "inputs" / case_id
    permit_path = root / "permits" / f"{case_id}.permit.json"
    audit_path = root / "audit" / f"{case_id}.conversion_audit.json"
    parents = tuple(root / name for name in ("inputs", "permits", "audit"))
    # Preflight antes de stat/open de cualquier fuente, incluso del manifest.
    if any(occupied(path) for path in (folder, permit_path, audit_path)):
        fail("EXISTS", "la salida del caso ya existe")
    for parent in parents:
        check_chain(parent)
        if parent.exists() and not parent.is_dir():
            fail("OUTPUT", "contenedor de salida inválido")
    check_chain(case_dir)
    if not case_dir.is_dir():
        fail("INPUT", "case-dir debe ser un directorio")
    sources = {kind: f"{case_id}_{kind}.parquet" for kind in TIMESTAMP_UNITS}
    manifest_name = f"{case_id}_experiment_manifest.json"
    # Se comprueban todos los enlaces antes de abrir la primera entrada.
    for name in (manifest_name, *sources.values()):
        check_chain(case_dir / name)
    manifest_raw = read_input(case_dir / manifest_name, MANIFEST_MAX_BYTES)
    manifest = parse_manifest(manifest_raw, case_id, sources)
    input_hashes = {manifest_name: sha(manifest_raw)}
    artifacts = {folder / manifest_name: canonical(manifest)}
    for kind, name in sources.items():
        raw = read_input(case_dir / name, LIMITS["max_input_bytes"])
        validate_parquet(raw, kind)
        input_hashes[name] = sha(raw)
        artifacts[folder / name] = raw

    created_files, created_dirs = [], []
    try:
        for parent in parents:
            try:
                parent.mkdir()
                created_dirs.append(parent)
            except FileExistsError:
                check_chain(parent)
                if not parent.is_dir():
                    fail("OUTPUT", "contenedor de salida inválido")
        folder.mkdir()  # Reserva exclusiva, nunca reutilizar un caso.
        created_dirs.append(folder)
        for path, raw in artifacts.items():
            write_new(path, raw, created_files)
        hashes = {path.relative_to(root).as_posix(): sha(path.read_bytes()) for path in artifacts}
        permit = {
            "version": "2.0.0-i5a", "case_id": case_id,
            "approved_root": str(folder.resolve()), "manifest_file": manifest_name,
            "manifest_sha256": hashes[(folder / manifest_name).relative_to(root).as_posix()],
            "sources": {kind: {"file": name, "sha256": hashes[(folder / name).relative_to(root).as_posix()]}
                        for kind, name in sources.items()},
            "excluded_from_reserved": purpose == "development_integration",
            "authorization_basis": authorization_basis,
            "timestamp_units": dict(TIMESTAMP_UNITS), "limits": dict(LIMITS),
            "data_kind": "historical", "purpose": purpose,
        }
        if scope is not None:
            permit["campaign_scope"] = scope
        write_new(permit_path, canonical(permit), created_files)
        hashes[permit_path.relative_to(root).as_posix()] = sha(permit_path.read_bytes())
        audit = {"converter_version": __version__, "input_sha256": input_hashes,
                 "window": {key: manifest["temporal_policy"][key] for key in ("reference", "analysis")},
                 "output_sha256": hashes}
        write_new(audit_path, canonical(audit), created_files)
    except BaseException:
        # Sólo se retira lo reservado por esta ejecución, en orden inverso.
        for path in reversed(created_files):
            path.unlink()
        for path in reversed(created_dirs):
            try:
                path.rmdir()
            except OSError:
                pass
        raise
    return f"inputs/{case_id}/{manifest_name}"
