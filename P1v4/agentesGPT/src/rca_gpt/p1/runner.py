"""Ejecución de P1: una sesión Codex por rol, orquestada por el controlador.

Un fallo ANTES de lanzar Codex (política, aislamiento, versión, login) aborta toda la ejecución:
no se acepta nada. Un fallo DESPUÉS de lanzarlo en un especialista deja ese rol forzado (opción A);
en el correlacionador, el caso queda sin diagnóstico. Nunca se reintenta ni se cambia de modelo.
"""

from collections import Counter
from datetime import datetime, timezone
import os
from pathlib import Path
import re

from ..case import case_context
from ..io import ROOT, digest, parse_json, read_json, scoped_file, sha256, write_new
from ..events import transient_reconnect
from ..isolation import auxiliary_policy_digest
from ..offline import prompt_variant
from ..process import run_process
from .consultas import agrupar, respuesta_schema, split_consultas, validar_consultas, validar_respuesta
from .finalize import PHASES_FILE, RONDAS_FILE, finalize_p1
from .launch import (RELEASE_P1_PATH, isolation_status_role, load_stage_role, require_isolation_role,
                     stage_dir, stage_role, verify_isolation_role)
from .pool import build_pool, extend_pool, pool_files
from .prepare import (audit_path, consultable, load_prepared_p1, prepare_instance, rca_prompt_block, rca_schema,
                      role_private, session_limits)
from .prompts import (ROLES, SKIP_REASON, SPECIALISTS, compose_answer, compose_rca_round, role_of, role_tools,
                      server_name, slot_name, source_collected)

USAGE_FIELDS = ("input_tokens", "cached_input_tokens", "cache_write_input_tokens", "output_tokens",
                "reasoning_output_tokens")


class PreflightError(ValueError):
    """Fallo previo al lanzamiento de Codex: aborta el caso completo, no fuerza el rol."""


class RoleEvents:
    """Lectura restrictiva de eventos Codex de una sesión de un rol."""

    def __init__(self, requested_model, role):
        self.requested_model, self.role = requested_model, role
        self.server, self.tools = server_name(role), set(role_tools(role))
        self.thread_id = None
        self.completed = False
        self.turns_started = 0
        self.usage = None
        self.model_reported = None
        self.mcp_items = set()
        self.startup_warnings = []
        self.transient_reconnects = 0

    def feed(self, line):
        event = parse_json(line)
        if not isinstance(event, dict):
            raise ValueError("Evento Codex inválido")
        kind = event.get("type")
        model = event.get("model")
        if model is not None:
            if model != self.requested_model:
                raise ValueError("Codex notificó otro modelo; no se permite sustitución")
            self.model_reported = model
        if kind == "thread.started":
            if self.thread_id is not None or not isinstance(event.get("thread_id"), str):
                raise ValueError("Más de una sesión Codex o identificador ausente")
            self.thread_id = event["thread_id"]
        elif kind == "turn.started":
            self.turns_started += 1
            if self.turns_started != 1:
                raise ValueError("Cada sesión P1 admite un único turno")
        elif kind == "turn.completed":
            if self.completed:
                raise ValueError("Evento de finalización duplicado")
            usage = event.get("usage")
            if not isinstance(usage, dict):
                raise ValueError("Evento de consumo ausente")
            for field in ("input_tokens", "cached_input_tokens", "output_tokens"):
                if type(usage.get(field)) is not int or usage[field] < 0:
                    raise ValueError("Consumo de tokens inválido")
            if usage["cached_input_tokens"] > usage["input_tokens"]:
                raise ValueError("Conteo de caché inconsistente")
            self.usage = usage
            self.completed = True
        elif kind == "error" and transient_reconnect(event):
            # Aviso de reintento de Codex (p. ej. alta demanda): Codex reintenta por su cuenta. Si agota los
            # reintentos, emite turn.failed o termina con error y la sesión falla por esa vía.
            self.transient_reconnects += 1
        elif kind in ("turn.failed", "error"):
            raise ValueError("Codex notificó un error; consultar los registros privados")
        elif kind in ("item.started", "item.updated", "item.completed"):
            item = event.get("item", {})
            item_type = item.get("type")
            if (item_type == "error" and self.turns_started == 0
                    and item.get("message", "").startswith("Under-development features enabled: code_mode, skip_host_skill_discovery.")):
                self.startup_warnings.append(item["message"])
                return
            if item_type == "error":
                raise ValueError("Codex notificó un error de arranque/ejecución: " + item.get("message", "sin detalle"))
            if item_type == "mcp_tool_call":
                if item.get("server") != self.server or item.get("tool") not in self.tools:
                    raise ValueError("Llamada fuera de las capacidades autorizadas del rol " + self.role)
                if not isinstance(item.get("id"), str):
                    raise ValueError("Llamada MCP sin identificador")
                self.mcp_items.add(item["id"])
            elif item_type not in ("agent_message", "reasoning", "plan_update"):
                raise ValueError("Codex utilizó una capacidad no autorizada")
        else:
            raise ValueError("Formato de evento Codex no validado para este lanzador")

    def finish(self):
        if self.thread_id is None or self.turns_started != 1 or not self.completed:
            raise ValueError("Ejecución Codex incompleta")
        return {"thread_id": self.thread_id, "model_requested": self.requested_model,
                "model_reported": self.model_reported, "usage": self.usage,
                "startup_warning_count": len(self.startup_warnings),
                "transient_reconnects": self.transient_reconnects,
                "mcp_tool_calls_observed": len(self.mcp_items)}


def correlate_responses_role(root, role):
    stage = stage_dir(root, role)
    journal = [parse_json(line) for line in audit_path(root, role).read_text(encoding="utf-8").splitlines()]
    expected = Counter()
    for entry in journal:
        value = entry["response"] if entry["status"] == "delivered" else {"denied_reason": entry["reason"]}
        expected[digest([entry["tool"], entry["arguments"], value])] += 1
    actual, completed = Counter(), False
    for line in (stage / "codex.events.jsonl").read_text(encoding="utf-8").splitlines():
        event = parse_json(line)
        if event["type"] == "turn.completed":
            completed = True
        item = event.get("item", {})
        if event["type"] == "item.completed" and item.get("type") == "mcp_tool_call":
            # Una llamada rechazada por el servidor (argumento fuera de contrato, herramienta ajena)
            # llega como item "failed" con el texto del rechazo. Es legítima si coincide con una
            # entrada denied de la auditoría; una llamada sin resultado o con error de transporte no.
            if item.get("status") not in ("completed", "failed") or item.get("error") or not item.get("result"):
                raise ValueError("No se puede sellar una llamada MCP incompleta")
            text = item["result"]["content"][0]["text"]
            if item["status"] == "failed":
                value = {"denied_reason": text}
            else:
                try:
                    value = parse_json(text)
                except ValueError:
                    value = {"denied_reason": text}
            actual[digest([item["tool"], item["arguments"], value])] += 1
    if not completed or actual != expected:
        raise ValueError("El transporte no está completo o sus respuestas difieren de la auditoría")
    return len(journal)


def seal_after_job_role(root, role, result, receipt, manifest):
    """Sellado del controlador tras terminar el Job; no simula un cierre limpio MCP."""
    if result.returncode != 0 or not result.job_closed:
        raise ValueError("El proceso no terminó correctamente dentro de su Job")
    correlate_responses_role(root, role)
    stage = stage_dir(root, role)
    powershell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    check = run_process([str(powershell), "-NoLogo", "-NoProfile", "-NonInteractive", "-File",
                         str(ROOT / "scripts/check_case_processes.ps1"), "-CaseRoot", str(root),
                         "-ControllerPid", str(os.getpid())], cwd=root / "agents" / role, timeout_seconds=15,
                        stdout_path=stage / "process-exit.stdout", stderr_path=stage / "process-exit.stderr")
    if check.returncode != 0 or parse_json(check.stdout) != []:
        raise ValueError("No se pudo comprobar la terminación de los procesos del caso")
    seal = {"status": "closed", "closure_kind": "controller_job_shutdown", "mcp_clean_close": False,
            "process_job_closed": True, "case_processes_remaining": [], "event_responses_match_audit": True,
            "run_identity_sha256": receipt["identity_sha256"], "stage_identity_sha256": manifest["identity_sha256"],
            "audit_sha256": sha256(audit_path(root, role))}
    write_new(scoped_file(root, "private/p1/%s/launcher/controller-seal.json" % role), seal)
    return seal


def ready_evidence_role(root, role, receipt, manifest):
    mcp = role_private(root, role, "mcp")
    ready = read_json(scoped_file(root, "private/p1/%s/mcp/mcp-ready.json" % role))
    if (mcp / "mcp-closed.json").exists():
        closed = read_json(scoped_file(root, "private/p1/%s/mcp/mcp-closed.json" % role))
    else:
        closed = read_json(scoped_file(root, "private/p1/%s/launcher/controller-seal.json" % role))
        if (closed.get("closure_kind") != "controller_job_shutdown" or closed.get("process_job_closed") is not True
                or closed.get("case_processes_remaining") != [] or closed.get("event_responses_match_audit") is not True):
            raise ValueError("Sellado del controlador incompleto")
    for value in (ready, closed):
        if value["run_identity_sha256"] != receipt["identity_sha256"] or value["stage_identity_sha256"] != manifest["identity_sha256"]:
            raise ValueError("Servidor MCP de otra ejecución")
    if ready["tools"] != list(role_tools(role)) or closed.get("status") != "closed":
        raise ValueError("Catálogo o cierre del servidor MCP inválido")
    if closed["audit_sha256"] != sha256(audit_path(root, role)):
        raise ValueError("Auditoría cambió después del cierre del servidor MCP")
    return ready, closed


def require_release_p1(role=None, path=RELEASE_P1_PATH):
    policy = read_json(path)
    if (policy.get("model_execution_enabled") is not True or policy.get("validation_status") != "passed"
            or policy.get("native_tool_catalog_verified") is not True
            or not isinstance(policy.get("campaign_enabled"), bool)):   # campaña: solo con los hashes autorizados
        raise ValueError("Lanzamiento P1 bloqueado: política no habilitada o validada")
    for name in ([role_of(role)] if role else ROLES):
        entry = policy["native_approval_reports"].get(name)
        if entry is None:
            raise ValueError("Falta la aprobación del catálogo nativo del rol " + name)
        approval = scoped_file(ROOT, entry["path"])
        report = read_json(approval)
        if sha256(approval) != entry["sha256"] or report.get("bounded_auxiliaries_approved") is not True:
            raise ValueError("Falta evidencia válida de la política de auxiliares del rol " + name)
    return policy


def _fail(stage, receipt, error, started):
    value = {"status": "failed", "run_identity_sha256": receipt["identity_sha256"],
             "error_type": type(error).__name__, "completed_at": datetime.now(timezone.utc).isoformat(),
             "diagnostic_result_accepted": False,
             "note": "No se reintenta automáticamente ni se sustituye el modelo."}
    write_new(stage / "failure.json", value)
    return value


def run_role_session(prepared, role, policy):
    """Una sesión Codex. Devuelve el resultado del rol; lanza PreflightError si no llegó a lanzarse."""
    root, config, snapshot, receipt, stage, spec, manifest = load_stage_role(prepared, role)
    entry = policy["native_approval_reports"][role_of(role)]   # la aprobación nativa es del rol, no de la instancia
    approval = read_json(scoped_file(ROOT, entry["path"]))
    try:
        if (config.model != policy["allowed_model"]
                or receipt["source_manifest_sha256"] not in (policy.get("allowed_source_manifest_sha256s") or [policy["allowed_source_manifest_sha256"]])
                or spec["codex_sha256"] != approval["codex_sha256"]
                or auxiliary_policy_digest(spec["exec_settings"]) != approval["policy_sha256"]):
            raise ValueError("El piloto no coincide con el modelo, caso o política autorizados")
        require_isolation_role(prepared, role)
        if policy["platform"] != "win32" or policy["sandbox"] != spec["sandbox"]:
            raise ValueError("La política validada no corresponde al entorno")
        used = ("attempt.json", "output.raw.json", "codex.events.jsonl", "codex.stderr.log")
        if any((stage / name).exists() for name in used) or audit_path(root, role).exists():
            raise ValueError("Un rol no puede reutilizarse para varios intentos")
        write_new(stage / "attempt.json", {"status": "started", "role": role,
                                           "run_identity_sha256": receipt["identity_sha256"],
                                           "stage_identity_sha256": manifest["identity_sha256"],
                                           "model_requested": config.model,
                                           "started_at": datetime.now(timezone.utc).isoformat()})
        started = datetime.now(timezone.utc)
        version = run_process([spec["codex_executable"], "--version"], cwd=root / "agents" / role,
            timeout_seconds=15, stdout_path=stage / "version.stdout", stderr_path=stage / "version.stderr")
        if version.returncode != 0 or re.fullmatch(r"codex-cli\s+" + re.escape(policy["codex_version"]), version.stdout.strip()) is None:
            raise ValueError("La versión de Codex no coincide con la versión validada")
        auth = run_process([spec["codex_executable"], "login", "status"], cwd=root / "agents" / role,
            timeout_seconds=15, stdout_path=stage / "auth.stdout", stderr_path=stage / "auth.stderr")
        auth_text = auth.stdout + (stage / "auth.stderr").read_text(encoding="utf-8")
        if auth.returncode != 0 or "Logged in using ChatGPT" not in auth_text:
            raise ValueError("Se requiere autenticación ChatGPT; no se inicia sesión ni se usa API key automáticamente")
    except (ValueError, OSError, TimeoutError) as error:
        raise PreflightError("%s: %s" % (role, error)) from error
    outcome = {"role": role, "status": "failed", "reason": None, "usage": None, "output": None}
    parser = RoleEvents(config.model, role)
    try:
        prompt = scoped_file(root, "agents/%s/prompt.md" % role).read_text(encoding="utf-8")
        remaining = session_limits(config, role)[1] - (datetime.now(timezone.utc) - started).total_seconds()
        result = run_process(spec["argv"], cwd=root / "agents" / role, input_text=prompt,
            timeout_seconds=remaining, stdout_path=stage / "codex.events.jsonl",
            stderr_path=stage / "codex.stderr.log", on_stdout=parser.feed)
        if result.returncode != 0:
            raise ValueError("Codex terminó con error; no se genera una salida alternativa")
        observed = parser.finish()
        from ..launcher import measure_session
        session = measure_session(stage, observed["thread_id"])
        if not (role_private(root, role, "mcp") / "mcp-closed.json").exists():
            seal_after_job_role(root, role, result, receipt, manifest)
        ready, closed = ready_evidence_role(root, role, receipt, manifest)
        raw = stage / "output.raw.json"
        outcome.update(usage=observed["usage"], thread_id=observed["thread_id"], model_reported=observed["model_reported"],
                       elapsed_seconds=result.elapsed_seconds, mcp_tool_calls_observed=observed["mcp_tool_calls_observed"],
                       closure_kind=closed.get("closure_kind", "mcp_clean_close"),
                       events_sha256=sha256(stage / "codex.events.jsonl"), audit_sha256=closed["audit_sha256"],
                       raw_output_sha256=sha256(raw), mcp_catalog_sha256=ready["catalog_sha256"],
                       codex_session=session)
        try:
            outcome["output"] = parse_json(raw.read_text(encoding="utf-8"))
            outcome["status"] = "completed"
        except ValueError:
            outcome["reason"] = "output_not_json"
    except BaseException as error:
        outcome.update(status="failed", reason="%s: %s" % (type(error).__name__, str(error)[:200]),
                       usage=parser.usage, thread_id=parser.thread_id)
        _fail(stage, receipt, error, started)
        if isinstance(error, KeyboardInterrupt):
            write_new(stage / "outcome.json", {k: v for k, v in outcome.items() if k != "output"})
            raise
    write_new(stage / "outcome.json", {k: v for k, v in outcome.items() if k != "output"})
    return outcome


def _record(outcome):
    return {k: v for k, v in outcome.items() if k != "output"}


def run_p1(prepared, *, allow_model_request=False, runner=run_role_session, policy=None):
    """Orquesta una corrida P1. Ronda 0 idéntica a p1-0.3.2; después, rondas de consulta (p1-0.4.0).

    Cada rca entrega un diagnóstico y, mientras queden rondas, hasta MAX_CONSULTAS consultas. El controlador las
    valida, las ciega y lanza una sesión nueva por especialista consultado; sella el pool de la ronda con las
    respuestas validadas y lanza un rca nuevo (rca.r<n>) que lee ese pool. El diagnóstico final es el del último
    rca completado; si un rca de ronda falla, se conserva el diagnóstico de la ronda anterior y se registra.
    """
    if not allow_model_request:
        raise ValueError("El comando run requiere --allow-model-request para consumir la suscripción")
    policy = policy or require_release_p1()
    root, config, snapshot, receipt = load_prepared_p1(prepared)
    if (scoped_file(root, PHASES_FILE).exists() or any((root / "artifacts").iterdir())):
        raise ValueError("La ejecución ya contiene resultados; preparar una carpeta nueva")
    started = datetime.now(timezone.utc)
    phases, outcomes, rondas = [], {}, []
    variant = prompt_variant(snapshot)
    context = case_context(snapshot)

    def session(role):
        stage = stage_dir(root, role)
        if not (stage / "manifest.json").exists():
            stage_role(root, role)
        if isolation_status_role(root, role)["status"] != "verified":
            report = verify_isolation_role(root, role)
            if report["status"] != "verified":
                raise PreflightError("Sondas de aislamiento fallidas para el rol " + role)
        return runner(root, role, policy)

    final_slot, fallback = "rca", None
    try:
        for role in SPECIALISTS:
            if not source_collected(snapshot, role):
                # A1: fuente no recolectada en este conjunto de datos; el especialista no se lanza.
                phases.append({"role": role, "status": "skipped", "reason": SKIP_REASON,
                               "usage": {field: 0 for field in USAGE_FIELDS}})
                outcomes[role] = {"status": "skipped", "findings": None, "reason": SKIP_REASON}
                continue
            outcome = session(role)
            phases.append(_record(outcome))
            outcomes[role] = {"status": outcome["status"], "findings": outcome["output"], "reason": outcome["reason"]}
        pool = build_pool(root, outcomes)
        rca = session("rca")
        phases.append(_record(rca))
        disponibles = [r for r in consultable(snapshot) if r not in pool["forced_roles"]]
        ronda = 0
        while config.max_rondas > 0 and rca["status"] == "completed":
            entry = {"ronda": ronda, "rca": slot_name("rca", ronda), "ranking": None, "consultas_emitidas": 0,
                     "aceptadas": [], "rechazadas": [], "cierre": None}
            rondas.append(entry)
            try:
                diagnosis, consultas = split_consultas(rca["output"])
                entry["ranking"] = [{"service": r.get("service"), "confidence": r.get("confidence")}
                                    for r in diagnosis.get("ranking") or [] if isinstance(r, dict)]
            except ValueError:
                entry["cierre"] = "salida_sin_consultas"   # el finalizador decide si el diagnóstico es válido
                break
            entry["consultas_emitidas"] = len(consultas)
            if ronda >= config.max_rondas:
                entry["cierre"] = "ultima_ronda" + ("_consultas_ignoradas" if consultas else "")
                break
            if not consultas:
                entry["cierre"] = "sin_consultas"
                break
            aceptadas, rechazadas = validar_consultas(consultas, snapshot["services"], disponibles)
            entry["rechazadas"] = rechazadas
            if not aceptadas:
                entry["cierre"] = "consultas_invalidas"
                break
            ronda += 1
            por_rol, registro = agrupar(aceptadas, case_id=snapshot["case_id"], ronda=ronda)
            entry["aceptadas"] = registro
            answers = {}
            for role, preguntas in por_rol.items():
                slot = slot_name(role, ronda)
                ids = [q["pregunta_id"] for q in preguntas]
                prepare_instance(root, slot, prompt=compose_answer(role, variant, preguntas,
                                                                    config.answer_max_tool_calls, context),
                                 schema_file="respuesta.schema.json", schema=respuesta_schema(snapshot["services"], ids),
                                 inputs={"preguntas": preguntas})
                outcome = session(slot)
                phases.append(_record(outcome))
                answers[role] = {"slot": slot, "status": outcome["status"], "output": outcome["output"],
                                 "reason": outcome["reason"]}
            services = snapshot["services"]
            resumen = extend_pool(root, ronda, registro, answers,
                                  lambda output, ids, observed, swaps: validar_respuesta(output, services, ids, observed, swaps))
            entry["respuestas"] = resumen["respuestas"]
            vistas = {"aceptadas": [{"pregunta_id": e["pregunta_id"], "para": e["para"], **{k: e["original"][k] for k in (
                          "servicios", "hipotesis_a", "hipotesis_b", "si_a_se_observaria", "si_b_se_observaria", "pregunta")}}
                          for e in registro],
                      "descartadas": [{"motivo": r["motivo"], **(consultas[r["indice"]] if isinstance(consultas[r["indice"]], dict) else {})}
                                      for r in rechazadas]}
            slot = slot_name("rca", ronda)
            prepare_instance(root, slot, prompt=compose_rca_round(variant, ronda, vistas,
                                                                  rca_prompt_block(config, snapshot, ronda), context),
                             schema_file="diagnosis.schema.json", schema=rca_schema(config, snapshot),
                             inputs={"vistas": vistas, "pool_seal_sha256": sha256(scoped_file(root, pool_files(ronda)[1]))})
            nuevo = session(slot)
            phases.append(_record(nuevo))
            if nuevo["status"] != "completed":
                fallback = {"slot": slot, "reason": nuevo["reason"], "kept": final_slot}
                rondas.append({"ronda": ronda, "rca": slot, "cierre": "rca_fallido_se_conserva_" + final_slot})
                break
            rca, final_slot = nuevo, slot
    except BaseException as error:
        write_new(scoped_file(root, PHASES_FILE), {"status": "aborted", "error_type": type(error).__name__,
                                                   "error": str(error)[:300], "phases": phases, "rondas": rondas})
        raise
    scoped_file(root, RONDAS_FILE).parent.mkdir(exist_ok=False)
    write_new(scoped_file(root, RONDAS_FILE), {"max_rondas": config.max_rondas, "final_rca": final_slot,
                                               "rca_fallback": fallback, "rondas": rondas})
    write_new(scoped_file(root, PHASES_FILE), {
        "status": "completed" if rca["status"] == "completed" else "rca_failed", "phases": phases,
        "final_rca": final_slot, "rca_fallback": fallback,
        "started_at": started.isoformat(), "completed_at": datetime.now(timezone.utc).isoformat(),
        "wall_clock_seconds": (datetime.now(timezone.utc) - started).total_seconds(),
        "forced_roles": pool["forced_roles"], "skipped_roles": pool["skipped_roles"]})
    if rca["status"] != "completed":
        return {"status": "rca_failed", "reason": rca["reason"], "forced_roles": pool["forced_roles"],
                "diagnostic_result_accepted": False}
    return finalize_p1(root, stage_dir(root, final_slot) / "output.raw.json", execution_kind="codex_subscription")
