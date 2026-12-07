"""Preserve Arrow masks, declared mappings and integer timestamps per source."""
from dataclasses import dataclass
import numpy as np
import pandas as pd

from ..errors import BundleError
from ..ingestion import FACTOR, timestamps_to_ns
from ..models import Fact, SampleScope, selection_digest


def text(value):
    return value if isinstance(value, str) and value else None


@dataclass
class ObservationFrame:
    descriptor: dict
    manifest: object
    manifest_sha256: str
    data: pd.DataFrame
    null_masks: dict
    semantic_config_sha256: str

    def unit(self, column):
        entry = next((u for u in self.descriptor["units"] if u["field"] == column), None)
        return dict(entry) if entry else dict(field=column, unit="unknown", status="missing_declaration", native_identity=None)

    def scope(self, rows, phase, population, summary=None):
        rows = np.asarray(rows, dtype=np.int64)
        summary = summary or dict(n_valid=len(rows), n_null=0, n_invalid=0)
        window = self.manifest.data["observation_windows"].get("reference" if phase == "PRE" else "analysis", {})
        return SampleScope(phase, population, window, len(rows), int(summary["n_valid"]), int(summary["n_null"]),
                           int(summary["n_invalid"]), selection_digest(rows), tuple(int(v) for v in np.sort(rows)[:3]))

    def fact(self, entity, signal, population, phase, statistic, value, unit, scopes, filters,
             operation=None, relation=None, assessability="assessable", limitations=()):
        d = self.descriptor
        return Fact(d["source"], d["alias"], d["sha256"], entity, signal, operation, population, phase, statistic,
                    value, unit, tuple(scopes), filters,
                    dict(case_id=self.manifest.data["case_id"], dataset_alias=self.manifest.data["dataset_alias"],
                         manifest_sha256=self.manifest_sha256, windows=self.manifest.data["observation_windows"],
                         column_map=d["column_map"], semantic_config_sha256=self.semantic_config_sha256),
                    assessability, tuple(limitations), relation).to_dict()


def normalize(table, descriptor, manifest, manifest_sha256, semantic_config_sha256):
    if {'_time_ns','_phase','_row','_purpose'} & set(table.column_names):
        raise BundleError('RESERVED_SOURCE_COLUMN')
    data = table.to_pandas(types_mapper=pd.ArrowDtype)
    masks = {f.name: table[f.name].is_null().to_numpy() for f in table.schema}
    ticks = timestamps_to_ns(table[descriptor["timestamp"]["column"]].to_pylist(), descriptor["timestamp"]["unit"])
    data["_time_ns"] = pd.array(ticks, dtype="Int64")
    values = data["_time_ns"]
    a, b = manifest.reference, manifest.analysis
    pre = (values.ge(a.start * FACTOR['s']) & values.lt(a.end_exclusive * FACTOR['s'])).fillna(False).to_numpy(bool)
    post = (values.ge(b.start * FACTOR['s']) & values.lt(b.end_exclusive * FACTOR['s'])).fillna(False).to_numpy(bool)
    data["_phase"] = np.select([pre, post], ['PRE', 'POST'], default='OUT')
    data["_row"] = np.arange(len(data), dtype=np.int64)
    return ObservationFrame(descriptor, manifest, manifest_sha256, data, masks, semantic_config_sha256)


def require_profile_column(frame, name, kind="string"):
    if name is None:
        return
    column = next((c for c in frame.descriptor['schema_columns'] if c['name'] == name), None)
    allowed = {'string', 'large_string'} if kind == 'string' else {'int64', 'float64'}
    if column is None or column['logical_type'] not in allowed:
        raise BundleError('PROFILE_COLUMN')
