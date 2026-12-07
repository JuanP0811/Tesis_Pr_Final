"""Revisión local de las citas de una ejecución B1 o P1. No ejecuta Codex ni modelos, no lee Ground Truth.

Comprueba de forma mecánica que cada ID citado en el ranking existe entre los registros que el agente
que diagnosticó recibió realmente, que el paquete de evidencias reproduce su valor y procedencia, y
que la ejecución no cambió. Imprime cada registro citado para su lectura manual. La valoración
semántica (si la cita respalda lo que se afirma) no se automatiza: es una lectura humana.

Uso: python -B scripts/review_citations.py <carpeta> [--dump-chars N]
"""

import argparse
import json
from pathlib import Path
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from rca_gpt.finalize import delivered_records as b1_records, validate_result
from rca_gpt.io import ROOT, canonical, digest, read_json, scoped_file, sha256, write_new


def load(root):
    execution = read_json(root / "artifacts/execution.json")
    if read_json(root / "artifacts/completed.json")["execution_sha256"] != digest(execution):
        raise ValueError("La ejecución final cambió")
    diagnosis = read_json(root / "artifacts/diagnosis.json")
    package = read_json(root / "artifacts/evidence-package.json")
    for name, value in (("diagnosis.json", diagnosis), ("evidence-package.json", package)):
        if digest(value) != execution["outputs_sha256"][name]:
            raise ValueError("Cambió una salida final: " + name)
    snapshot = read_json(root / "private/snapshot.json")
    return execution, diagnosis, package, snapshot


def b1_context(root, execution, snapshot):
    from rca_gpt.transport_seal import correlate_responses
    records, calls = b1_records(root, snapshot["case_id"])
    if correlate_responses(root) != calls:
        raise ValueError("Respuestas y auditoría no coinciden")
    if sha256(root / "private/mcp/tool-audit.jsonl") != execution["audit_sha256"]:
        raise ValueError("Cambió la auditoría")
    return records, {eid: "b1" for eid in records}, {}


def p1_context(root, execution, snapshot):
    from rca_gpt.p1.pool import delivered_records, read_audit
    from rca_gpt.p1.runner import correlate_responses_role
    from rca_gpt.p1.prompts import ROLES, SPECIALISTS
    case_id = snapshot["case_id"]
    events = {role: read_audit(root, role, case_id) for role in ROLES}
    for role in ROLES:
        if correlate_responses_role(root, role) != len(events[role]):
            raise ValueError("Respuestas y auditoría no coinciden en " + role)
        if sha256(root / "private/p1" / role / "mcp/tool-audit.jsonl") != execution["phases"][role]["audit_sha256"]:
            raise ValueError("Cambió la auditoría de " + role)
    records = delivered_records(events["rca"])
    origin = {}
    for role in SPECIALISTS:
        for eid in delivered_records(events[role]):
            origin.setdefault(eid, []).append(role)
    pool = read_json(root / "private/p1/pool/pool.json")
    cited_by = {}
    for kind, value in pool["units"]:
        if kind == "finding" and value["origin"] == "specialist_model_output_untrusted" and isinstance(value["value"], dict):
            for eid in value["value"].get("evidence_ids", []):
                cited_by.setdefault(eid, set()).add(value["role"])
    return records, {eid: origin.get(eid, ["?"]) for eid in records}, {e: sorted(r) for e, r in cited_by.items()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("--dump-chars", type=int, default=900)
    args = parser.parse_args()
    root = args.run.resolve()
    execution, diagnosis, package, snapshot = load(root)
    method = execution["method"]
    records, origin, cited_by_specialists = (b1_context if method == "b1" else p1_context)(root, execution, snapshot)
    if validate_result(diagnosis, snapshot, records) != package:
        raise ValueError("El paquete no coincide con las evidencias entregadas")
    package_by_id = {}
    for evidence in package["evidences"]:
        package_by_id[evidence["evidence_id"]] = evidence
    ranking = diagnosis["ranking"]
    interpretations = {i["evidence_id"]: i for i in diagnosis["evidence_interpretations"]}
    review = {"method": method, "run": str(root.relative_to(ROOT)), "status": diagnosis["status"],
              "ranking_length": len(ranking), "model_called_for_review": False, "ground_truth_consulted": False,
              "checks": {"completed_hash_valid": True, "output_hashes_valid": True,
                         "all_cited_ids_delivered_to_the_diagnosing_agent": True,
                         "package_matches_delivered_records": True, "responses_match_audit": True},
              "candidates": []}
    for position, row in enumerate(ranking, 1):
        entries = []
        for eid in row["evidence_ids"]:
            record = records[eid]
            entries.append({"id": eid, "source": record["source"], "signal": record["signal"],
                            "delivered_first_by": origin.get(eid), "cited_by_specialists": cited_by_specialists.get(eid),
                            "interpretation": interpretations[eid]})
            print("---", position, row["service"], row["failure_type"], eid, record["source"], record["signal"])
            print("   interp:", canonical({k: v for k, v in interpretations[eid].items() if k != "evidence_id"}))
            print("   window:", canonical(record["provenance"]["time_window"]), "caveats:", canonical(record.get("caveats")))
            print("   data:", canonical(record["data"])[:args.dump_chars])
        review["candidates"].append({"rank": position, "service": row["service"], "failure_type": row["failure_type"],
                                     "confidence": row["confidence"], "evidence": entries,
                                     "sources": sorted({e["source"] for e in entries})})
    target = root / "artifacts/citation-review.json"
    if target.exists():
        raise ValueError("Ya existe una revisión de citas para esta ejecución")
    write_new(target, review)
    print(canonical({"review": str(target), "ranking_length": len(ranking), "checks": review["checks"]}))


if __name__ == "__main__":
    main()
