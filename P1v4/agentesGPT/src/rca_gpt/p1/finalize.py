"""Finalizador P1: valida el diagnóstico del correlacionador y emite los artefactos estándar.

Solo se aceptan citas a registros que el correlacionador recibió por read_findings. Los registros
que vio un especialista pero el correlacionador no leyó no son citables.

p1-0.4.0: el diagnóstico final es el del último rca completado (rca o rca.r<n>), y sus citas se validan contra la
auditoría de ESA sesión. Las consultas se separan del diagnóstico antes de validarlo con el esquema de p1-0.3.2, y
la bitácora de rondas se publica como artifacts/consultas.json.
"""

from datetime import datetime, timezone
from pathlib import Path

from jsonschema import Draft202012Validator

from ..finalize import normalize_interpretations, validate_result
from ..io import digest, read_json, scoped_file, sha256, write_new
from .pool import delivered_records, load_sealed_pool, pool_files, read_audit
from .prepare import load_prepared_p1, rca_diagnosis_schema
from .prompts import ROLES, SPECIALISTS, role_of, ronda_of

SUPPORTED_KINDS = ("offline_wiring_test", "codex_subscription")
PHASES_FILE = "private/p1/phases.json"
RONDAS_FILE = "private/p1/consultas/rondas.json"
USAGE_FIELDS = ("input_tokens", "cached_input_tokens", "cache_write_input_tokens", "output_tokens",
                "reasoning_output_tokens")


def _check_phase_order(slots):
    """Ronda 0 en el orden de p1-0.3.2; después, por ronda: respuestas de especialistas y luego rca.r<n>."""
    if slots[:len(ROLES)] != list(ROLES):
        raise ValueError("Fases P1 incompletas o fuera de orden")
    expected_round = 1
    for slot in slots[len(ROLES):]:
        if ronda_of(slot) != expected_round:
            raise ValueError("Fases P1 incompletas o fuera de orden")
        if role_of(slot) == "rca":
            expected_round += 1
    if len(slots) != len(set(slots)):
        raise ValueError("Fases P1 repetidas")


def codex_ledger(root, receipt, diagnosis_path, events, final_slot):
    """Verifica el libro de fases escrito por el orquestador contra los archivos reales."""
    from .prepare import role_private
    doc = read_json(scoped_file(root, PHASES_FILE))
    if doc.get("status") != "completed":
        raise ValueError("La ejecución P1 no terminó con un diagnóstico del correlacionador")
    phases = {p["role"]: p for p in doc["phases"]}
    _check_phase_order([p["role"] for p in doc["phases"]])
    if doc.get("final_rca", "rca") != final_slot or final_slot not in phases:
        raise ValueError("El diagnóstico final no corresponde al rca registrado por el orquestador")
    rca_output = scoped_file(root, "private/p1/%s/launcher/output.raw.json" % final_slot)
    if rca_output.resolve() != Path(diagnosis_path).resolve() or phases[final_slot]["status"] != "completed":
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


def split_assessment(output, services):
    """Valida la salida del correlacionador con su esquema y separa source_assessment del diagnóstico común.

    p1-0.4.0: si la salida trae consultas (esquema con rondas), se separan antes; el resto se valida con el esquema
    de p1-0.3.2. Las consultas del rca final no se ejecutan: quedan en la bitácora de rondas.
    """
    if isinstance(output, dict) and "consultas" in output:
        from .consultas import split_consultas
        output, _ = split_consultas(output)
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


def _final_slot(root, diagnosis_path, execution_kind):
    if execution_kind != "codex_subscription":
        return "rca"
    return read_json(scoped_file(root, PHASES_FILE)).get("final_rca", "rca")


def _consultas_summary(root):
    path = scoped_file(root, RONDAS_FILE)
    if not path.exists():
        return None, None
    rondas = read_json(path)
    preguntas = [e for r in rondas["rondas"] for e in r.get("aceptadas", [])]
    veredictos = {}
    for r in rondas["rondas"]:
        for info in (r.get("respuestas") or {}).values():
            for verdict in info["veredictos"].values():
                veredictos[verdict] = veredictos.get(verdict, 0) + 1
    top = [r["ranking"][0]["service"] if r.get("ranking") else None for r in rondas["rondas"] if "ranking" in r]
    summary = {"max_rondas": rondas["max_rondas"], "final_rca": rondas["final_rca"],
               "rondas_con_consultas": sum(1 for r in rondas["rondas"] if r.get("aceptadas")),
               "consultas_emitidas": sum(r.get("consultas_emitidas", 0) for r in rondas["rondas"]),
               "consultas_aceptadas": len(preguntas),
               "consultas_rechazadas": sum(len(r.get("rechazadas", [])) for r in rondas["rondas"]),
               "destinos": {role: sum(1 for e in preguntas if e["para"] == role) for role in SPECIALISTS},
               "veredictos": veredictos, "top1_por_ronda": top,
               "top1_cambio": len(top) > 1 and top[0] != top[-1], "rca_fallback": rondas["rca_fallback"]}
    return summary, rondas


def finalize_p1(prepared, diagnosis_path, *, execution_kind="offline_wiring_test"):
    if execution_kind not in SUPPORTED_KINDS:
        raise ValueError("Tipo de ejecución no soportado todavía en P1")
    root, config, snapshot, receipt = load_prepared_p1(prepared)
    final_slot = _final_slot(root, diagnosis_path, execution_kind)
    final_round = ronda_of(final_slot)
    units, pool_roles, seal = load_sealed_pool(root, receipt, final_round)
    diagnosis, assessment = split_assessment(read_json(diagnosis_path), snapshot["services"])
    diagnosis, dropped = normalize_interpretations(diagnosis)
    slots = list(ROLES)
    if execution_kind == "codex_subscription":
        slots = [p["role"] for p in read_json(scoped_file(root, PHASES_FILE))["phases"]]
    events = {slot: read_audit(root, slot, snapshot["case_id"]) for slot in slots}
    records = delivered_records(events[final_slot])
    package = validate_result(diagnosis, snapshot, records)
    ledger = (codex_ledger(root, receipt, diagnosis_path, events, final_slot)
              if execution_kind == "codex_subscription" else None)
    phases = {slot: {"tool_calls": len(events[slot]),
                     "delivered_records": len(delivered_records(events[slot])),
                     "forced": pool_roles[slot]["forced"] if slot in SPECIALISTS else False,
                     "forced_reason": pool_roles[slot]["reason"] if slot in SPECIALISTS else None,
                     "skipped": bool(pool_roles[slot].get("skipped")) if slot in SPECIALISTS else False,
                     "audit_sha256": (sha256(scoped_file(root, "private/p1/%s/mcp/tool-audit.jsonl" % slot))
                                      if scoped_file(root, "private/p1/%s/mcp/tool-audit.jsonl" % slot).exists()
                                      else None),
                     "usage": None} for slot in slots}
    if ledger is not None:
        for slot, phase in ledger["phases"].items():
            phases[slot].update(status=phase["status"], usage=phase.get("usage"), thread_id=phase.get("thread_id"),
                                elapsed_seconds=phase.get("elapsed_seconds"), closure_kind=phase.get("closure_kind"),
                                reason=phase.get("reason"), events_sha256=phase.get("events_sha256"))
    outputs = {"diagnosis.json": diagnosis, "evidence-package.json": package, "source-assessment.json": assessment}
    consultas, rondas = _consultas_summary(root)
    if rondas is not None:
        outputs["consultas.json"] = rondas
    pool_file, seal_file = pool_files(final_round)
    execution = {"method": "p1", "case_id": snapshot["case_id"], "model_requested": config.model,
                 "model_verified": None, "execution_kind": execution_kind,
                 "architecture_version": receipt["architecture_version"],
                 "isolation_status": receipt["isolation_status"], "diagnostic_quality_evaluated": False,
                 "forced_roles": seal["forced_roles"], "skipped_roles": seal.get("skipped_roles", []),
                 "phases": phases, "final_rca": final_slot, "consultas": consultas,
                 "interpretations_dropped": dropped,
                 "source_assessment": assessment_coverage(assessment, pool_suspects(units)),
                 "tool_calls": sum(p["tool_calls"] for p in phases.values()),
                 "delivered_evidences": len(records), "selected_evidences": len(package["evidences"]),
                 "usage": None, "subscription_usage": None, "additional_cost": None,
                 "validation": "passed", "run_identity_sha256": receipt["identity_sha256"],
                 "pool_sha256": sha256(scoped_file(root, pool_file)),
                 "pool_seal_sha256": sha256(scoped_file(root, seal_file)),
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
