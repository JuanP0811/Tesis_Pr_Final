"""Revisión local del único piloto autorizado; no ejecuta Codex ni modelos."""

from datetime import datetime, timezone
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from rca_gpt.events import CodexEvents
from rca_gpt.finalize import delivered_records, validate_result
from rca_gpt.io import ROOT, canonical, digest, read_json, sha256, write_new
from rca_gpt.transport_seal import correlate_responses


def main():
    root = ROOT / "pilots/luna-case-dev0001-03"
    artifacts = root / "artifacts"
    execution = read_json(artifacts / "execution.json")
    diagnosis = read_json(artifacts / "diagnosis.json")
    package = read_json(artifacts / "evidence-package.json")
    snapshot = read_json(root / "private/snapshot.json")
    if read_json(artifacts / "completed.json")["execution_sha256"] != digest(execution):
        raise ValueError("La ejecución final cambió")
    for name, expected in execution["outputs_sha256"].items():
        if digest(read_json(artifacts / name)) != expected:
            raise ValueError("Cambió una salida final")
    for relative, expected in (("private/launcher/codex.events.jsonl", execution["events_sha256"]),
                               ("private/mcp/tool-audit.jsonl", execution["closure"]["audit_sha256"])):
        if sha256(root / relative) != expected:
            raise ValueError("Cambió la evidencia del transporte")
    records, calls = delivered_records(root, snapshot["case_id"])
    if validate_result(diagnosis, snapshot, records) != package:
        raise ValueError("El paquete no coincide con las evidencias entregadas")
    if correlate_responses(root) != calls:
        raise ValueError("Respuestas y auditoría no coinciden")
    parser = CodexEvents(execution["model_requested"])
    for line in (root / "private/launcher/codex.events.jsonl").read_text(encoding="utf-8").splitlines():
        parser.feed(line)
    if parser.finish()["usage"] != execution["usage"]:
        raise ValueError("El consumo no coincide con los eventos")
    selected = {item["evidence_id"] for item in package["evidences"]}
    review = {
        "review_kind": "local_evidence_review_without_ground_truth",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "run_identity_sha256": execution["run_identity_sha256"],
        "execution_sha256": digest(execution), "model_called_for_review": False,
        "checks": {"completed_hash_valid": True, "output_hashes_valid": True,
                   "diagnosis_schema_valid": True, "evidence_package_schema_valid": True,
                   "selected_evidences_delivered": True, "package_matches_journal": True,
                   "all_mcp_responses_match_journal": True, "usage_matches_events": True},
        "counts": {"tool_calls": calls, "delivered_records": len(records), "selected_evidences": len(selected)},
        "assessment": {
            "component": "currencyservice", "failure_type": "oom_killed",
            "localization": "well_supported_by_observations",
            "failure_phenotype": "direct_OOMKilled_metric_with_exit_137_and_restarts",
            "propagation": "supported_by_client_logs_and_traces",
            "causal_mechanism": "not_established",
            "uncertainty": "explicit_limitations_but_confidence_not_calibrated",
            "model_confidence": diagnosis["ranking"][0]["confidence"],
            "observed_memory_limit_mib": {"reference_pod": 128, "affected_pod": 24},
            "missed_opportunity": "El menor límite de memoria coincide con un cambio de pod; el diagnóstico no desarrolla esta hipótesis.",
            "wording_issue": "La limitación habla de memoria que se elevó; también puede explicar el OOM un límite menor.",
            "evidence_classification_caveat": "Los eventos de probes y BackOff apoyan indisponibilidad y reinicios; no prueban OOM por sí solos.",
            "k8s_snapshot_caveat": "La fotografía es posterior; sus eventos conservan marcas temporales propias.",
            "ground_truth_consulted": False, "top1_accuracy": None,
            "improvement_vs_previous_provider": None,
        },
        "verdict": "plausible_grounded_diagnosis_with_uncertainty_improvements_needed",
        "sources": {"diagnosis": "diagnosis.json", "evidence_package": "evidence-package.json", "execution": "execution.json"},
        "limitations": ["Un único caso de desarrollo no valida una campaña ni la comparación B1/P1.",
                        "La identidad efectiva del modelo no figura en los eventos; se conserva el modelo solicitado.",
                        "Esta revisión no modifica las salidas originales ni su marcador de finalización.",
                        "El cierre del piloto fue recuperado y revisado; no fue una finalización automática sin errores."],
    }
    target = artifacts / "review.json"
    write_new(target, review)
    print(canonical({"review": str(target), "verdict": review["verdict"], "counts": review["counts"]}))


if __name__ == "__main__":
    main()
