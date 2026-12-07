"""Technical factual DTOs, deterministic identity and explicit quality metadata."""
from dataclasses import asdict, dataclass, field
import hashlib
import json
import numpy as np

from .errors import BundleError

EXTRACTOR_VERSION = "0.1.0-p71b"


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def identity(prefix, value):
    return prefix + hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()[:24]


def selection_digest(rows):
    ids = np.sort(np.asarray(rows, dtype="<u8"))
    return hashlib.sha256(ids.tobytes()).hexdigest()


@dataclass(frozen=True)
class SampleScope:
    phase: str
    population: str
    window: dict
    n_rows: int
    n_valid: int
    n_null: int
    n_invalid: int
    selection_sha256: str
    row_index_examples: tuple


@dataclass(frozen=True)
class Fact:
    source: str
    source_alias: str
    source_sha256: str
    entity: str | None
    signal: str
    operation: str | None
    population: str
    phase: str
    statistic: str
    value: dict
    unit: dict
    scopes: tuple
    filters: dict
    provenance: dict
    assessability: str = "assessable"
    limitations: tuple = ()
    relation: dict | None = None

    def to_dict(self):
        obj = asdict(self)
        return {"fact_id": identity("fact-", obj), **obj}


@dataclass(frozen=True)
class QualityIssue:
    source_alias: str
    code: str
    n_rows: int | None
    detail: str

    def to_dict(self):
        obj = asdict(self)
        return {"issue_id": identity("quality-", obj), **obj}


@dataclass(frozen=True)
class LogProfile:
    severity_column: str | None = None
    event_id_column: str | None = None


@dataclass(frozen=True)
class TraceProfile:
    role_column: str | None = None
    status_protocol: str | None = None
    duration_unit_column: str | None = None
    operation_normalization: str = "literal"


@dataclass(frozen=True)
class ExtractionConfig:
    batch_rows: int = 16384
    max_decoded_bytes: int = 536870912
    context_records: int = 5
    context_characters: int = 256
    logs: LogProfile = field(default_factory=LogProfile)
    traces: TraceProfile = field(default_factory=TraceProfile)

    def validate(self):
        for name in ['max_decoded_bytes', 'context_records', 'context_characters']:
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int):
                raise BundleError('EXTRACTION_CONFIG_TYPE')
        if isinstance(self.batch_rows, bool) or not isinstance(self.batch_rows, int) or not 1 <= self.batch_rows <= 65536:
            raise BundleError("BATCH_SIZE")
        if not 1 <= self.max_decoded_bytes <= 536870912:
            raise BundleError("DECODED_LIMIT_CONFIG")
        if not 0 <= self.context_records <= 100 or not 1 <= self.context_characters <= 4096:
            raise BundleError("CONTEXT_CONFIG")
        if self.traces.status_protocol not in {None, "grpc"} or self.traces.operation_normalization not in {"literal", "grpc_prefix_v1"}:
            raise BundleError("TRACE_PROFILE")

    def semantic_dict(self):
        return dict(extractor_version=EXTRACTOR_VERSION, logs=asdict(self.logs), traces=asdict(self.traces),
                    context_records=self.context_records, context_characters=self.context_characters,
                    quantile_method="linear", std_ddof=0, text_pattern_version="literal-search-v1")
