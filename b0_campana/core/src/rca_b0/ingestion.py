"""Minimal factual inspection: schemas, authorized snapshots, windows and nulls.

No anomalies, statistics of signals, pairing, rules, family or ranking are computed.
"""
from __future__ import annotations

import base64
import hashlib
from importlib.metadata import version
import numbers
import sys
import time

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from . import __version__
from .access import BundleAccess
from .contracts import PRIVATE_TEXT, reject_private_metadata, strict_json, validate_manifest
from .errors import BundleError

FACTOR = {"s": 1_000_000_000, "ms": 1_000_000, "us": 1_000, "ns": 1}


def timestamps_to_ns(values, unit: str) -> list[int | None]:
    if unit not in FACTOR:
        raise BundleError("TIMESTAMP_UNIT")
    result = []
    for value in values:
        if value is None:
            result.append(None)
            continue
        if isinstance(value, bool) or not isinstance(value, numbers.Integral):
            raise BundleError("TIMESTAMP_VALUE")
        value = int(value) * FACTOR[unit]
        if not -(2**63) <= value < 2**63:
            raise BundleError("TIMESTAMP_OVERFLOW")
        result.append(value)
    return result


def logical_type(dtype) -> str:
    types = {pa.int64(): "int64", pa.float64(): "float64", pa.string(): "string",
             pa.large_string(): "large_string", pa.bool_(): "bool"}
    if dtype not in types:
        raise BundleError("UNSUPPORTED_COLUMN_TYPE")
    return types[dtype]


def verify_clean_schema(schema) -> None:
    if schema.metadata:
        raise BundleError("UNEXPECTED_FOOTER")
    for field in schema:
        if field.metadata:
            raise BundleError("UNEXPECTED_FIELD_METADATA")
        reject_private_metadata({field.name: None})
        logical_type(field.type)


def reject_revealing_values(table) -> None:
    for field in table.schema:
        if pa.types.is_string(field.type) or pa.types.is_large_string(field.type):
            # Match provenance/annotation markers, not words such as error, memory, cpu or timeout.
            found = pc.match_substring_regex(table[field.name], PRIVATE_TEXT.pattern, ignore_case=True)
            if pc.any(pc.fill_null(found, False)).as_py():
                raise BundleError("REVEALING_PAYLOAD")


def _open_authorized_parquet(access: BundleAccess, descriptor: dict, byte_limit: int, row_limit: int):
    snapshot = access.source_bytes(descriptor, byte_limit)
    try:
        parquet = pq.ParquetFile(pa.BufferReader(snapshot))
        metadata = parquet.metadata.metadata or {}
        if set(metadata) - {b"ARROW:schema"}:
            raise BundleError("UNEXPECTED_FOOTER")
        if b"ARROW:schema" in metadata:
            decoded = pa.ipc.read_schema(pa.BufferReader(base64.b64decode(metadata[b"ARROW:schema"], validate=True)))
            verify_clean_schema(decoded)
        schema = parquet.schema_arrow
        verify_clean_schema(schema)
        declared = descriptor["schema_columns"]
        actual = [(f.name, logical_type(f.type), f.nullable) for f in schema]
        expected = [(f["name"], f["logical_type"], f["nullable"]) for f in declared]
        if actual != expected:
            raise BundleError("PARQUET_SCHEMA_MISMATCH")
        if parquet.metadata.num_rows > row_limit:
            raise BundleError("ROW_LIMIT")
    except BundleError:
        raise
    except MemoryError:
        raise
    except Exception as exc:
        raise BundleError("PARQUET_INVALID") from exc
    if descriptor["adapter_id"] == "metrics_wide_v1":
        timestamp = descriptor["timestamp"]["column"]
        if any(not (pa.types.is_floating(f.type) or pa.types.is_integer(f.type)) for f in schema if f.name != timestamp):
            raise BundleError("METRICS_COLUMN_TYPE")
    return parquet, len(snapshot)


def read_authorized_table(access: BundleAccess, descriptor: dict, byte_limit: int, row_limit: int):
    parquet, consumed = _open_authorized_parquet(access, descriptor, byte_limit, row_limit)
    try:
        table = parquet.read()
        table.validate(full=True)
    except MemoryError:
        raise
    except Exception as exc:
        raise BundleError("PARQUET_INVALID") from exc
    finally:
        parquet.close()
    if table.nbytes > 512 * 1024 * 1024:
        raise BundleError("TABLE_LIMIT")
    reject_revealing_values(table)
    return table, consumed


def read_authorized_batches(access, descriptor, byte_limit, row_limit, batch_rows=16384,
                            max_decoded_bytes=512 * 1024 * 1024):
    if isinstance(batch_rows, bool) or not isinstance(batch_rows, int) or not 1 <= batch_rows <= 65536:
        raise BundleError("BATCH_SIZE")
    if not 1 <= max_decoded_bytes <= 512 * 1024 * 1024:
        raise BundleError("DECODED_LIMIT_CONFIG")
    parquet, consumed = _open_authorized_parquet(access, descriptor, byte_limit, row_limit)
    batches, decoded, largest = [], 0, 0
    row_groups = parquet.metadata.num_row_groups
    schema = parquet.schema_arrow
    try:
        for batch in parquet.iter_batches(batch_size=batch_rows, use_threads=False):
            # Arrow may defer UTF-8 validation until conversion to Python/pandas.
            # Fail as a technical input error here rather than silently replacing text.
            batch.validate(full=True)
            decoded += batch.nbytes
            if decoded > max_decoded_bytes:
                raise BundleError("DECODED_TABLE_LIMIT")
            reject_revealing_values(pa.Table.from_batches([batch]))
            largest = max(largest, batch.num_rows)
            batches.append(batch)
        table = pa.Table.from_batches(batches, schema=schema)
    except BundleError:
        raise
    except MemoryError:
        raise
    except Exception as exc:
        raise BundleError("PARQUET_INVALID") from exc
    finally:
        parquet.close()
    return table, consumed, dict(row_groups=row_groups, batches=len(batches), largest_batch_rows=largest,
        decoded_arrow_logical_bytes=decoded, compressed_snapshot_bytes=consumed, full_materialization=True,
        strategy="verified_full_byte_snapshot_then_batched_decode_then_full_source_dataframe")


def inspect_bundle(input_root, manifest_name: str = "run_manifest.json") -> dict:
    started = time.monotonic()
    access = BundleAccess(input_root)
    raw_manifest = access.manifest_bytes(manifest_name)
    manifest = validate_manifest(strict_json(raw_manifest))
    access.authorize(manifest)
    limits = manifest.data["technical_limits"]
    remaining = min(limits["max_input_bytes"], 128 * 1024 * 1024)
    sources = []
    for descriptor in manifest.data["sources"]:
        item = {k: descriptor[k] for k in ["source", "alias", "availability", "sha256"]}
        if descriptor["availability"]["status"] not in {"available", "partial"}:
            item.update(rows_total=None, rows_pre=None, rows_post=None, rows_outside=None, timestamp_nulls=None)
            sources.append(item)
            continue
        table, consumed = read_authorized_table(access, descriptor, remaining, min(limits["max_rows_per_source"], 1_000_000))
        remaining -= consumed
        stamp = descriptor["timestamp"]
        ticks = timestamps_to_ns(table[stamp["column"]].to_pylist(), stamp["unit"])
        pre = sum(v is not None and manifest.reference.start * FACTOR['s'] <= v < manifest.reference.end_exclusive * FACTOR['s'] for v in ticks)
        post = sum(v is not None and manifest.analysis.start * FACTOR['s'] <= v < manifest.analysis.end_exclusive * FACTOR['s'] for v in ticks)
        missing = sum(v is None for v in ticks)
        item.update(rows_total=len(table), rows_pre=pre, rows_post=post,
                    rows_outside=len(table)-pre-post-missing, timestamp_nulls=missing,
                    nulls_by_column={f.name: table[f.name].null_count for f in table.schema},
                    schema_columns=descriptor["schema_columns"], timestamp=stamp, units=descriptor["units"],
                    reference_has_records=pre > 0, analysis_has_records=post > 0)
        sources.append(item)
        if time.monotonic() - started > limits["max_wall_seconds"]:
            raise BundleError("COOPERATIVE_TIME_LIMIT")
    return dict(inspection_version=__version__, status="INSPECTED", operation="inspect",
                run_id=manifest.data['run_id'], case_id=manifest.data['case_id'],
                manifest_sha256=hashlib.sha256(raw_manifest).hexdigest(),
                observation_windows=manifest.data['observation_windows'], sources=sources,
                files_read=access.audit, isolation="OS_ISOLATION_NOT_VERIFIED",
                guarantees=["allowlist_and_hash_verified_snapshots", "schema_and_footer_checks", "integer_half_open_windows"],
                limitations=["venv_is_not_a_filesystem_sandbox", "no_acl_or_network_os_isolation_verified", "cooperative_not_hard_resource_limits"],
                diagnosis_performed=False, llm_calls=0, llm_tokens=0,
                environment={"python": sys.version.split()[0], **{p: version(p) for p in ['numpy','pandas','pyarrow','jsonschema']}},
                wall_seconds=time.monotonic()-started)
