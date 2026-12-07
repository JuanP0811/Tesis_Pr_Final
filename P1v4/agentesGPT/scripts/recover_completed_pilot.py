"""Recuperación auditada sin LLM de una salida completa con cierre abrupto MCP.

No falsifica mcp-closed.json. Exige proceso terminado, JSONL completo, coincidencia
exacta entre respuestas MCP y auditoría, citas válidas y la política de auxiliares.
Solo admite el fallo de marcador de cierre observado en este piloto.
"""

from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
import shutil
import sys

project = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True
sys.path.insert(0, str(project / "src"))

from rca_gpt.case import B1_TOOLS
from rca_gpt.events import CodexEvents
from rca_gpt.finalize import delivered_records, validate_result
from rca_gpt.io import canonical, digest, parse_json, read_json, sha256, write_new
from rca_gpt.isolation import auxiliary_policy_digest, load_stage
from rca_gpt.launcher import require_isolation, require_release


def recover(prepared):
    root, config, snapshot, receipt, stage, spec, manifest = load_stage(prepared)
    policy = require_release()
    isolation = require_isolation(root)
    if config.model != policy["allowed_model"] or receipt["source_manifest_sha256"] != policy["allowed_source_manifest_sha256"]:
        raise ValueError("Caso o modelo fuera del piloto autorizado")
    approval = read_json(project / policy["native_approval_report"])
    if auxiliary_policy_digest(spec["exec_settings"]) != approval["policy_sha256"]:
        raise ValueError("Política distinta de la aprobada")
    if read_json(stage / "process-exit-check.json") != []:
        raise ValueError("Todavía existen procesos ligados al caso")
    failure = read_json(stage / "failure.json")
    if failure["error_type"] != "FileNotFoundError":
        raise ValueError("La recuperación solo admite el fallo de cierre identificado")
    if read_json(root / "private/mcp/mcp-ready.json")["tools"] != list(B1_TOOLS):
        raise ValueError("Servidor inesperado")
    events = [parse_json(line) for line in (stage / "codex.events.jsonl").read_text(encoding="utf-8").splitlines()]
    parser = CodexEvents(config.model)
    journal = [parse_json(line) for line in (root / "private/mcp/tool-audit.jsonl").read_text(encoding="utf-8").splitlines()]
    actual = Counter()
    final_message = None
    for event in events:
        parser.feed(canonical(event))
        item = event.get("item", {})
        if event["type"] == "item.completed" and item.get("type") == "mcp_tool_call":
            if item.get("status") != "completed" or item.get("error"):
                raise ValueError("Hay una llamada MCP incompleta")
            response = parse_json(item["result"]["content"][0]["text"])
            actual[digest([item["tool"], item["arguments"], response])] += 1
        if event["type"] == "item.completed" and item.get("type") == "agent_message":
            final_message = parse_json(item["text"])
    observed = parser.finish()
    expected = Counter(digest([entry["tool"], entry["arguments"], entry["response"]])
                       for entry in journal if entry["status"] == "delivered")
    if any(entry["status"] != "delivered" for entry in journal) or actual != expected:
        raise ValueError("Las respuestas MCP y la auditoría no coinciden exactamente")
    diagnosis = read_json(stage / "diagnosis.raw.json")
    if diagnosis != final_message:
        raise ValueError("La salida final no coincide con la respuesta del modelo")
    records, calls = delivered_records(root, snapshot["case_id"])
    package = validate_result(diagnosis, snapshot, records)
    if any((root / "artifacts").iterdir()):
        raise ValueError("Ya existen resultados finales")
    # Conservar las fuentes exactas usadas antes de corregir el lanzador.
    archive = root / "private/controller-code-snapshot"
    archive.mkdir()
    archived = {}
    for name, expected_hash in {**receipt["architecture_sha256"], **receipt["controller_assets_sha256"]}.items():
        source = project / name
        if sha256(source) != expected_hash:
            raise ValueError("Una fuente cambió desde la ejecución")
        target = archive / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        archived[name] = expected_hash
    write_new(archive / "source-manifest.json", archived)
    seal = {"closure_kind": "controller_verified_process_exit", "mcp_clean_close": False,
            "case_processes_remaining": 0, "audit_sha256": sha256(root / "private/mcp/tool-audit.jsonl"),
            "event_responses_match_audit": True, "model_reexecuted": False,
            "run_identity_sha256": receipt["identity_sha256"]}
    write_new(root / "private/mcp/controller-seal.json", seal)
    attempt = read_json(stage / "attempt.json")
    elapsed = (datetime.fromisoformat(failure["completed_at"]) - datetime.fromisoformat(attempt["started_at"])).total_seconds()
    outputs = {"diagnosis.json": diagnosis, "evidence-package.json": package}
    execution = {"method": "b1", "case_id": snapshot["case_id"], "model_requested": config.model,
                 "model_verified": observed["model_reported"], "auth_method": "ChatGPT subscription",
                 "auth_status": "verified_before_request", "model_request_completed": True,
                 "execution_kind": "codex_subscription_reviewed_recovery", "usage": observed["usage"],
                 "subscription_usage": None, "additional_cost": None,
                 "elapsed_seconds": elapsed, "elapsed_scope": "attempt start to closure error; includes local checks",
                 "tool_calls": calls, "delivered_evidences": len(records), "selected_evidences": len(package["evidences"]),
                 "codex_version": policy["codex_version"], "codex_sha256": spec["codex_sha256"],
                 "isolation_status": "verified_scoped_probes", "isolation_report_sha256": digest(isolation),
                 "auxiliary_policy_sha256": approval["policy_sha256"], "validation": "passed_reviewed_recovery",
                 "diagnostic_quality_evaluated": False, "closure": seal,
                 "events_sha256": sha256(stage / "codex.events.jsonl"), "run_identity_sha256": receipt["identity_sha256"],
                 "outputs_sha256": {name: digest(value) for name, value in outputs.items()},
                 "completed_at": datetime.now(timezone.utc).isoformat()}
    for name, value in {**outputs, "execution.json": execution}.items():
        write_new(root / "artifacts" / name, value)
    write_new(root / "artifacts/completed.json", {"execution_sha256": digest(execution)})
    return execution


if __name__ == "__main__":
    print(canonical(recover(Path(sys.argv[1]))))
