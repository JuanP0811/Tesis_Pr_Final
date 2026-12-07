"""Validación del controlador. Nunca confiar en procedencia generada por el LLM."""

from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path

from jsonschema import Draft202012Validator

from .case import load_prepared
from .io import ROOT, canonical, digest, parse_json, read_json, scoped_file, sha256, write_new
from .legacy import observational_core


def delivered_records(root, case_id):
    records = {}
    lines = scoped_file(root, "private/mcp/tool-audit.jsonl").read_text(encoding="utf-8").splitlines()
    for sequence, line in enumerate(lines, 1):
        event = parse_json(line)
        if event["sequence"] != sequence or event["case_id"] != case_id or event["role"] != "b1":
            raise ValueError("Auditoría inconsistente")
        if event["status"] == "delivered":
            response = event["response"]
            returned = {r["evidence_id"]: r for r in response.get("records", [])}
            if set(response["citable_ids"]) != set(returned):
                raise ValueError("Auditoría de citas inconsistente")
            for eid, record in returned.items():
                if eid in records and canonical(records[eid]) != canonical(record):
                    raise ValueError("Colisión de evidencia en auditoría")
                records[eid] = record
    return records, len(lines)


def validate_result(diagnosis, snapshot, records):
    Draft202012Validator(read_json(ROOT / "schemas/diagnosis.schema.json")).validate(diagnosis)
    ranking = diagnosis["ranking"]
    if (diagnosis["status"] == "diagnosed") != bool(ranking):
        raise ValueError("Estado incompatible con ranking")
    if not ranking and not diagnosis["limitations"]:
        raise ValueError("Una abstención requiere explicación en limitations")
    services = [r["service"] for r in ranking]
    if len(set(services)) != len(services) or not set(services).issubset(snapshot["services"]):
        raise ValueError("Servicios inventados o duplicados")
    cited = {eid for entry in ranking for eid in entry["evidence_ids"]}
    if not cited.issubset(records):
        raise ValueError("Cita de evidencia no entregada en esta ejecución")
    interpretations = {i["evidence_id"]: i for i in diagnosis["evidence_interpretations"]}
    if len(interpretations) != len(diagnosis["evidence_interpretations"]) or set(interpretations) != cited:
        raise ValueError("Interpretaciones deben cubrir exactamente las citas sin duplicados")
    selected = []
    for eid, interpretation in interpretations.items():
        evidence = observational_core(records[eid])
        # Preservar valores/eventos y limitaciones, sin resumirlos mediante LLM.
        # El contrato no admite data/caveats en campos separados.
        evidence["observation"]["summary"] = canonical({
            "signal": evidence["signal"]["name"], "data": records[eid]["data"],
            "caveats": records[eid].get("caveats", []),
            "truncated": records[eid].get("truncated", False)})
        evidence["interpretation"] = {k: deepcopy(v) for k, v in interpretation.items() if k != "evidence_id"}
        selected.append(evidence)
    availability = [{"source": source, "entity": {"type": "service", "name": service}, **deepcopy(state)}
                    for service, sources in snapshot["availability"].items() for source, state in sources.items()]
    package = {"schema_version": "1.0.0-rc.1", "evidences": selected, "signal_availability": availability}
    Draft202012Validator(read_json(ROOT / "schemas/evidence-package.schema.json")).validate(package)
    return package


def normalize_interpretations(diagnosis):
    """Descarta las interpretaciones de registros que ningún candidato cita (variante S2).

    Solo quita contabilidad sobrante: las citas, el ranking y las interpretaciones de lo citado no cambian.
    Una cita sin interpretación, un duplicado o una cita no entregada siguen rechazándose en validate_result.
    Devuelve el diagnóstico (copia si hubo cambios) y los identificadores descartados.
    """
    if diagnosis.get("status") != "diagnosed":
        return diagnosis, []
    cited = {eid for entry in diagnosis.get("ranking", []) for eid in entry["evidence_ids"]}
    items = diagnosis.get("evidence_interpretations", [])
    dropped = sorted({i["evidence_id"] for i in items if i["evidence_id"] not in cited})
    if not dropped:
        return diagnosis, []
    normalized = deepcopy(diagnosis)
    normalized["evidence_interpretations"] = [i for i in items if i["evidence_id"] in cited]
    return normalized, dropped


def finalize(prepared, diagnosis_path, *, execution_kind="external_unverified"):
    diagnosis_path = Path(diagnosis_path)
    root, config, snapshot, receipt = load_prepared(prepared)
    diagnosis, dropped = normalize_interpretations(read_json(diagnosis_path))
    records, calls = delivered_records(root, snapshot["case_id"])
    package = validate_result(diagnosis, snapshot, records)
    if execution_kind not in ("offline_wiring_test", "external_unverified", "codex_subscription", "offline_sandbox_wiring_test"):
        raise ValueError("Tipo de ejecución no soportado")
    codex = None
    isolation = None
    if execution_kind == "codex_subscription":
        from .isolation import load_stage
        from .launcher import ready_evidence, require_isolation, require_release
        release = require_release()
        *_, stage, spec, manifest = load_stage(root)
        if scoped_file(root, "private/launcher/diagnosis.raw.json").resolve() != diagnosis_path.resolve():
            raise ValueError("La entrega debe ser la salida capturada por el lanzador")
        codex = read_json(scoped_file(root, "private/launcher/codex-result.json"))
        isolation = require_isolation(root)
        ready_evidence(root, receipt, manifest)
        if (codex["status"] != "completed" or codex["run_identity_sha256"] != receipt["identity_sha256"]
                or codex["stage_identity_sha256"] != manifest["identity_sha256"]
                or codex["codex_version"] != release["codex_version"]
                or codex["codex_sha256"] != spec["codex_sha256"]
                or codex["raw_diagnosis_sha256"] != sha256(diagnosis_path)
                or codex["events_sha256"] != sha256(stage / "codex.events.jsonl")
                or codex["audit_sha256"] != sha256(root / "private/mcp/tool-audit.jsonl")
                or codex["model_requested"] != config.model):
            raise ValueError("Resultado del lanzador inconsistente")
    outputs = {"diagnosis.json": diagnosis, "evidence-package.json": package}
    execution = {"method": "b1", "case_id": snapshot["case_id"], "model_requested": config.model,
                 "model_verified": None, "execution_kind": execution_kind,
                 "isolation_status": receipt["isolation_status"], "diagnostic_quality_evaluated": False,
                 "interpretations_dropped": dropped,
                 "tool_calls": calls, "delivered_evidences": len(records), "selected_evidences": len(package["evidences"]),
                 "usage": None, "subscription_usage": None, "additional_cost": None,
                 "validation": "passed", "run_identity_sha256": receipt["identity_sha256"],
                 "audit_sha256": sha256(scoped_file(root, "private/mcp/tool-audit.jsonl")),
                 "outputs_sha256": {name: digest(value) for name, value in outputs.items()},
                 "completed_at": datetime.now(timezone.utc).isoformat()}
    if codex is not None:
        execution.update(model_verified=codex["model_reported"], usage=codex["usage"],
                         codex_version=codex["codex_version"], elapsed_seconds=codex["elapsed_seconds"],
                         isolation_status="verified_scoped_probes",
                         isolation_report_sha256=digest(isolation),
                         events_sha256=codex["events_sha256"],
                         closure_kind=codex.get("closure_kind", "mcp_clean_close"),
                         model_identity_note="El modelo efectivo solo se confirma si figura en los eventos; no se infiere de tokens.")
    if execution_kind == "offline_sandbox_wiring_test":
        from .isolation import load_stage
        from .launcher import ready_evidence, require_isolation
        *_, _, _, manifest = load_stage(root)
        isolation = require_isolation(root)
        ready_evidence(root, receipt, manifest)
        execution.update(isolation_status="verified_scoped_probes", isolation_report_sha256=digest(isolation))
    outputs["execution.json"] = execution
    # No reemplazar salidas previas. El consumidor exige el marcador final.
    targets = [scoped_file(root, "artifacts/" + name) for name in (*outputs, "completed.json")]
    if any(p.exists() for p in targets):
        raise ValueError("Ya existen artefactos finales")
    for name, value in outputs.items():
        write_new(scoped_file(root, "artifacts/" + name), value)
    write_new(scoped_file(root, "artifacts/completed.json"), {"execution_sha256": digest(execution)})
    return execution
