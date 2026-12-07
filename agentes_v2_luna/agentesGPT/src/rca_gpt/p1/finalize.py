"""Finalizador P1: valida el diagnóstico del correlacionador y emite los artefactos estándar.

Solo se aceptan citas a registros que el correlacionador recibió por read_findings. Los registros
que vio un especialista pero el correlacionador no leyó no son citables.
"""

from datetime import datetime, timezone
from pathlib import Path

from jsonschema import Draft202012Validator

from ..finalize import normalize_interpretations, validate_result
from ..io import digest, read_json, scoped_file, sha256, write_new
from .pool import POOL_FILE, SEAL_FILE, delivered_records, load_sealed_pool, read_audit
from .prepare import load_prepared_p1, rca_diagnosis_schema
from .prompts import ROLES, SPECIALISTS


def codex_ledger(root, receipt, diagnosis_path, events):
    """Verifica el libro de fases escrito por el orquestador contra los archivos reales."""
    from .prepare import role_private
    doc = read_json(scoped_file(root, PHASES_FILE))
    if doc.get("status") != "completed":
        raise ValueError("La ejecución P1 no terminó con un diagnóstico del correlacionador")
    phases = {p["role"]: p for p in doc["phases"]}
    if [p["role"] for p in doc["phases"]] != list(ROLES):
        raise ValueError("Fases P1 incompletas o fuera de orden")
    rca_output = scoped_file(root, "private/p1/rca/launcher/output.raw.json")
    if rca_output.resolve() != Path(diagnosis_path).resolve() or phases["rca"]["status"] != "completed":
        raise ValueError("La entrega debe ser la salida capturada del correlacionador")
    threads = [p.get("thread_id") for p in phases.values() if p.get("thread_id")]
    if len(threads) != len(set(threads)):
        raise ValueError("Una misma sesión Codex no puede servir a dos roles")
    for role, phase in phases.items():
        stage = role_private(root, role, "launcher")
        if phase["status"] == "completed":
            if (phase["events_sha256"] != sha256(stage / "codex.events.jsonl")
                    or phase["audit_sha256"] != sha256(scoped_file(root, "private/p1/%s/mcp/tool-audit.jsonl" % role))
                    or phase["raw_output_sha256"] != sha256(stage / "output.raw.json")):
                raise ValueError("Fase %s alterada después de ejecutarse" % role)
    usages = [p.get("usage") for p in phases.values()]
    complete = all(isinstance(u, dict) for u in usages)
    total = ({f: sum(u.get(f, 0) for u in usages) for f in USAGE_FIELDS} if complete else None)
    reported = {p.get("model_reported") for p in phases.values()}
    return {"phases": phases, "usage": total, "usage_complete": complete,
            "wall_clock_seconds": doc["wall_clock_seconds"],
            "closure_kinds": {r: p.get("closure_kind") for r, p in phases.items()},
            "model_verified": reported.pop() if len(reported) == 1 and None not in reported else None}

SUPPORTED_KINDS = ("offline_wiring_test", "codex_subscription")
PHASES_FILE = "private/p1/phases.json"
USAGE_FIELDS = ("input_tokens", "cached_input_tokens", "cache_write_input_tokens", "output_tokens",
                "reasoning_output_tokens")


def split_assessment(output, services):
    """Valida la salida del correlacionador con su esquema y separa source_assessment del diagnóstico común."""
    Draft202012Validator(rca_diagnosis_schema(services)).validate(output)
    diagnosis = {k: v for k, v in output.items() if k != "source_assessment"}
    return diagnosis, output["source_assessment"]


def pool_suspects(units):
    """Pares (rol, servicio) a evaluar: sospechosos de los especialistas y contrapartes de llamada del controlador."""
    return sorted({(v["role"], v["value"]["service"]) for kind, v in units
                   if kind == "finding" and v.get("section") in ("suspects", "call_counterparts")
                   and isinstance(v.get("value"), dict)})


def assessment_coverage(assessment, suspects):
    """Cobertura descriptiva: no rechaza la entrega, solo registra qué sospechosos evaluó el correlacionador."""
    assessed = {(a["role"], a["service"]) for a in assessment}
    return {"items": len(assessment), "pool_suspects": len(suspects),
            "covered": sum(1 for s in suspects if s in assessed),
            "not_assessed": ["%s:%s" % s for s in suspects if s not in assessed],
            "not_in_pool": sorted("%s:%s" % s for s in assessed - set(suspects))}


def finalize_p1(prepared, diagnosis_path, *, execution_kind="offline_wiring_test"):
    if execution_kind not in SUPPORTED_KINDS:
        raise ValueError("Tipo de ejecución no soportado todavía en P1")
    root, config, snapshot, receipt = load_prepared_p1(prepared)
    units, pool_roles, seal = load_sealed_pool(root, receipt)
    diagnosis, assessment = split_assessment(read_json(diagnosis_path), snapshot["services"])
    diagnosis, dropped = normalize_interpretations(diagnosis)
    events = {role: read_audit(root, role, snapshot["case_id"]) for role in ROLES}
    records = delivered_records(events["rca"])
    package = validate_result(diagnosis, snapshot, records)
    ledger = codex_ledger(root, receipt, diagnosis_path, events) if execution_kind == "codex_subscription" else None
    phases = {role: {"tool_calls": len(events[role]),
                     "delivered_records": len(delivered_records(events[role])),
                     "forced": pool_roles[role]["forced"] if role in SPECIALISTS else False,
                     "forced_reason": pool_roles[role]["reason"] if role in SPECIALISTS else None,
                     "skipped": bool(pool_roles[role].get("skipped")) if role in SPECIALISTS else False,
                     "audit_sha256": (sha256(scoped_file(root, "private/p1/%s/mcp/tool-audit.jsonl" % role))
                                      if scoped_file(root, "private/p1/%s/mcp/tool-audit.jsonl" % role).exists()
                                      else None),
                     "usage": None} for role in ROLES}
    if ledger is not None:
        for role, phase in ledger["phases"].items():
            phases[role].update(status=phase["status"], usage=phase.get("usage"), thread_id=phase.get("thread_id"),
                                elapsed_seconds=phase.get("elapsed_seconds"), closure_kind=phase.get("closure_kind"),
                                reason=phase.get("reason"), events_sha256=phase.get("events_sha256"))
    outputs = {"diagnosis.json": diagnosis, "evidence-package.json": package, "source-assessment.json": assessment}
    execution = {"method": "p1", "case_id": snapshot["case_id"], "model_requested": config.model,
                 "model_verified": None, "execution_kind": execution_kind,
                 "isolation_status": receipt["isolation_status"], "diagnostic_quality_evaluated": False,
                 "forced_roles": seal["forced_roles"], "skipped_roles": seal.get("skipped_roles", []),
                 "phases": phases,
                 "interpretations_dropped": dropped,
                 "source_assessment": assessment_coverage(assessment, pool_suspects(units)),
                 "tool_calls": sum(p["tool_calls"] for p in phases.values()),
                 "delivered_evidences": len(records), "selected_evidences": len(package["evidences"]),
                 "usage": None, "subscription_usage": None, "additional_cost": None,
                 "validation": "passed", "run_identity_sha256": receipt["identity_sha256"],
                 "pool_sha256": sha256(scoped_file(root, POOL_FILE)),
                 "pool_seal_sha256": sha256(scoped_file(root, SEAL_FILE)),
                 "outputs_sha256": {name: digest(value) for name, value in outputs.items()},
                 "completed_at": datetime.now(timezone.utc).isoformat()}
    if ledger is not None:
        execution.update(usage=ledger["usage"], usage_complete=ledger["usage_complete"],
                         wall_clock_seconds=ledger["wall_clock_seconds"], closure_kinds=ledger["closure_kinds"],
                         model_verified=ledger["model_verified"],
                         model_identity_note="El modelo efectivo solo se confirma si figura en los eventos; no se infiere de tokens.")
    outputs["execution.json"] = execution
    targets = [scoped_file(root, "artifacts/" + name) for name in (*outputs, "completed.json")]
    if any(p.exists() for p in targets):
        raise ValueError("Ya existen artefactos finales")
    for name, value in outputs.items():
        write_new(scoped_file(root, "artifacts/" + name), value)
    write_new(scoped_file(root, "artifacts/completed.json"), {"execution_sha256": digest(execution)})
    return execution
