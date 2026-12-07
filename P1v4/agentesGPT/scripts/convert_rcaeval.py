"""Convierte un caso RCAEval (manifiesto neutral + parquet) en offline_case.json para rca_gpt.

Se ejecuta con un Python que tenga pyarrow (el controlador de rca_gpt no lo instala). Reutiliza
sin modificarlo agent_runtime/offline_source.py: mismas estadísticas, mismas plantillas de logs y
mismo cruce de spans. Lo único nuevo es que los mensajes de log se precomputan (mensaje distinto
y conteo por fase), porque las sesiones de B1/P1 solo pueden leer el snapshot preparado y no el
parquet. No lee ni recibe Ground Truth: el manifiesto de entrada solo trae ventanas y nombres de
archivo, y OfflineParquetSource descarta el resto de sus campos.

uso: python -I convert_rcaeval.py <carpeta_raw_del_caso> <carpeta_salida>
"""

from collections import defaultdict
import hashlib
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve()
LEGACY_ROOT = HERE.parents[2]
sys.dont_write_bytecode = True
sys.path.insert(0, str(LEGACY_ROOT))

from agent_runtime.offline_source import OfflineParquetSource, PHASES  # noqa: E402

FORMAT = "rcaeval-offline-0.1"
DATASET_LABEL = "online-boutique-rcaeval"
# Entidades de la malla Istio que aparecen como columnas de métricas pero no son servicios de la
# aplicación: se conservan consultables como "other" y no son candidatas. Decisión por nombre,
# igual para los 24 casos y anterior a cualquier resultado.
ENTITY_TYPES = {"InboundPassthroughClusterIpv4": "other", "PassthroughCluster": "other"}


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def convert(raw_dir, out_dir):
    raw_dir, out_dir = Path(raw_dir).resolve(), Path(out_dir).resolve()
    source = OfflineParquetSource(raw_dir, config={"dataset_label": DATASET_LABEL, "alias_hints": False,
                                                    "entity_types": ENTITY_TYPES})
    snapshot = source.snapshot()
    messages = defaultdict(lambda: defaultdict(lambda: [0, 0]))
    file = source._pq.ParquetFile(source.paths["logs"])
    for rows in source._batches(file, ["timestamp", "container_name", "message"]):
        for timestamp, entity, message in rows:
            phase = source._phase(timestamp)
            if phase is not None:
                messages[entity][message][PHASES.index(phase)] += 1
    traces = snapshot.pop("traces")
    value = {
        "format": FORMAT,
        "source_files_sha256": source.execution_hashes(),
        "source_rows": {k: v["rows"] for k, v in source.formats.items()},
        "taxonomy": source.taxonomy, "entity_types": source.entity_types,
        "snapshot": snapshot,
        "trace_groups": [[e, o, phases] for (e, o), phases in sorted(traces["groups"].items())],
        "trace_edges": [[c, e, o, phases] for (c, e, o), phases in sorted(traces["edges"].items())],
        "trace_orphans": traces["orphans"],
        "log_messages": {entity: [[m, *counts] for m, counts in sorted(items.items())]
                         for entity, items in sorted(messages.items())},
    }
    out_dir.mkdir(parents=True, exist_ok=False)
    path = out_dir / "offline_case.json"
    path.write_text(canonical(value) + "\n", encoding="utf-8")
    return path, value


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    path, value = convert(sys.argv[1], sys.argv[2])
    snap = value["snapshot"]
    print(snap["case_id"], "servicios=%d entidades=%d mensajes=%d tamaño=%.1fMB avisos=%s" % (
        len(snap["services"]), len(snap["entities"]), sum(len(v) for v in value["log_messages"].values()),
        path.stat().st_size / 1e6, snap["warnings"]))
    print("  sha256", hashlib.sha256(path.read_bytes()).hexdigest())
