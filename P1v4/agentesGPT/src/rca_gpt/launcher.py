"""Lanzador sujeto a aprobación del modelo, caso, binario y política de capacidades."""

from datetime import datetime, timezone
import re

from .case import B1_TOOLS
from .events import CodexEvents
from .finalize import finalize
from .io import ROOT, digest, read_json, scoped_file, sha256, write_new
from .isolation import RELEASE_PATH, auxiliary_policy_digest, isolation_status, load_stage
from .process import run_process


def measure_session(stage, thread_id):
    """D8: copia el registro de sesión de Codex y mide el recorte de code_mode; nunca hace fallar la corrida."""
    from .codex_session import record_session
    try:
        return record_session(stage, thread_id)
    except Exception as error:  # noqa: BLE001  (medición auxiliar)
        return {"status": "error", "error_type": type(error).__name__}


def allowed_sources(policy):
    """Hashes de caso autorizados: la lista si existe; si no, el único valor histórico."""
    return policy.get("allowed_source_manifest_sha256s") or [policy["allowed_source_manifest_sha256"]]


def require_release():
    policy = read_json(RELEASE_PATH)
    if (policy.get("model_execution_enabled") is not True
            or policy.get("validation_status") != "passed"
            or policy.get("native_tool_catalog_verified") is not True):
        raise ValueError("Lanzamiento bloqueado: esta implementación todavía no ha sido validada")
    approval = scoped_file(ROOT, policy["native_approval_report"])
    report = read_json(approval)
    if sha256(approval) != policy["native_approval_sha256"] or report.get("bounded_auxiliaries_approved") is not True:
        raise ValueError("Falta evidencia válida de la política de auxiliares")
    return policy


def require_isolation(prepared):
    report = isolation_status(prepared)
    if report.get("status") != "verified":
        raise ValueError("Falta una verificación aprobada de los perfiles de aislamiento")
    age = (datetime.now(timezone.utc) - datetime.fromisoformat(report["created_at"])).total_seconds()
    if not 0 <= age <= 1800:
        raise ValueError("Verificación de aislamiento caducada; preparar una ejecución nueva")
    return report


def ready_evidence(root, receipt, manifest):
    ready = read_json(scoped_file(root, "private/mcp/mcp-ready.json"))
    close_path = scoped_file(root, "private/mcp/mcp-closed.json")
    if close_path.exists():
        closed = read_json(close_path)
    else:
        closed = read_json(scoped_file(root, "private/launcher/controller-seal.json"))
        if (closed.get("closure_kind") != "controller_job_shutdown"
                or closed.get("process_job_closed") is not True
                or closed.get("case_processes_remaining") != []
                or closed.get("event_responses_match_audit") is not True):
            raise ValueError("Sellado del controlador incompleto")
    for value in (ready, closed):
        if value["run_identity_sha256"] != receipt["identity_sha256"] or value["stage_identity_sha256"] != manifest["identity_sha256"]:
            raise ValueError("Servidor MCP de otra ejecución")
    if ready["tools"] != list(B1_TOOLS) or closed.get("status") != "closed":
        raise ValueError("Catálogo o cierre del servidor MCP inválido")
    audit = sha256(scoped_file(root, "private/mcp/tool-audit.jsonl"))
    if closed["audit_sha256"] != audit:
        raise ValueError("Auditoría cambió después del cierre del servidor MCP")
    return ready, closed


def run_b1(prepared, *, allow_model_request=False):
    if not allow_model_request:
        raise ValueError("El comando run requiere --allow-model-request para consumir la suscripción")
    release = require_release()
    root, config, snapshot, receipt, stage, spec, manifest = load_stage(prepared)
    approval = read_json(scoped_file(ROOT, release["native_approval_report"]))
    if (config.model != release["allowed_model"]
            or receipt["source_manifest_sha256"] not in allowed_sources(release)
            or spec["codex_sha256"] != approval["codex_sha256"]
            or auxiliary_policy_digest(spec["exec_settings"]) != approval["policy_sha256"]):
        raise ValueError("El piloto no coincide con el modelo, caso o política autorizados")
    isolation = require_isolation(prepared)
    if release["platform"] != "win32" or release["sandbox"] != spec["sandbox"]:
        raise ValueError("La política validada no corresponde al entorno")
    used = ("attempt.json", "diagnosis.raw.json", "codex.events.jsonl", "codex.stderr.log")
    if any((stage / name).exists() for name in used) or scoped_file(root, "private/mcp/tool-audit.jsonl").exists():
        raise ValueError("Una carpeta no puede reutilizarse para varios intentos")
    if any((root / "artifacts").iterdir()):
        raise ValueError("La ejecución ya contiene resultados")
    attempt = {"status": "started", "run_identity_sha256": receipt["identity_sha256"],
               "stage_identity_sha256": manifest["identity_sha256"], "model_requested": config.model,
               "started_at": datetime.now(timezone.utc).isoformat()}
    write_new(stage / "attempt.json", attempt)
    started = datetime.now(timezone.utc)
    try:
        version = run_process([spec["codex_executable"], "--version"], cwd=root / "agent",
            timeout_seconds=15, stdout_path=stage / "version.stdout", stderr_path=stage / "version.stderr")
        if version.returncode != 0 or re.fullmatch(r"codex-cli\s+" + re.escape(release["codex_version"]), version.stdout.strip()) is None:
            raise ValueError("La versión de Codex no coincide con la versión validada")
        auth = run_process([spec["codex_executable"], "login", "status"], cwd=root / "agent",
            timeout_seconds=15, stdout_path=stage / "auth.stdout", stderr_path=stage / "auth.stderr")
        auth_text = auth.stdout + (stage / "auth.stderr").read_text(encoding="utf-8")
        if auth.returncode != 0 or "Logged in using ChatGPT" not in auth_text:
            raise ValueError("Se requiere autenticación ChatGPT; no se inicia sesión ni se usa API key automáticamente")
        parser = CodexEvents(config.model)
        prompt = scoped_file(root, "agent/prompt.md").read_text(encoding="utf-8")
        remaining = config.case_timeout_seconds - (datetime.now(timezone.utc) - started).total_seconds()
        result = run_process(spec["argv"], cwd=root / "agent", input_text=prompt,
            timeout_seconds=remaining, stdout_path=stage / "codex.events.jsonl",
            stderr_path=stage / "codex.stderr.log", on_stdout=parser.feed)
        if result.returncode != 0:
            raise ValueError("Codex terminó con error; no se genera un diagnóstico alternativo")
        observed = parser.finish()
        session = measure_session(stage, observed["thread_id"])
        if not (root / "private/mcp/mcp-closed.json").exists():
            from .transport_seal import seal_after_job
            seal_after_job(root, result, receipt, manifest)
        ready, closed = ready_evidence(root, receipt, manifest)
        execution = {**observed, "status": "completed", "codex_version": release["codex_version"],
                     "codex_sha256": spec["codex_sha256"], "elapsed_seconds": result.elapsed_seconds,
                     "run_identity_sha256": receipt["identity_sha256"],
                     "stage_identity_sha256": manifest["identity_sha256"],
                     "isolation_report_sha256": digest(isolation), "mcp_catalog_sha256": ready["catalog_sha256"],
                     "audit_sha256": closed["audit_sha256"], "events_sha256": sha256(stage / "codex.events.jsonl"),
                     "closure_kind": closed.get("closure_kind", "mcp_clean_close"),
                     "raw_diagnosis_sha256": sha256(stage / "diagnosis.raw.json"),
                     "codex_session": session}
        write_new(stage / "codex-result.json", execution)
        return finalize(root, stage / "diagnosis.raw.json", execution_kind="codex_subscription")
    except BaseException as error:
        failure = {"status": "failed", "run_identity_sha256": receipt["identity_sha256"],
                   "error_type": type(error).__name__, "completed_at": datetime.now(timezone.utc).isoformat(),
                   "diagnostic_result_accepted": False,
                   "note": "No se reintenta automáticamente ni se sustituye el modelo."}
        write_new(stage / "failure.json", failure)
        raise
