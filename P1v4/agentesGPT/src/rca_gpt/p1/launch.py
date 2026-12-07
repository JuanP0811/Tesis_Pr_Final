"""Especificación de lanzamiento, etapa y aislamiento por rol de P1.

Parametriza lo de B1 sin modificarlo: mismos controles de Codex (idéntico digest de política
auxiliar), perfiles y servidor MCP propios de cada rol y una etapa por rol bajo
private/p1/<rol>/launcher. La etapa del correlacionador se crea después de sellar el pool.
"""

from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
import socket
import subprocess
import sys
import uuid

from ..io import ROOT, LEGACY_ROOT, canonical, digest, parse_json, read_json, scoped_file, sha256, write_new
from ..isolation import config_arguments, executor_settings, find_codex
from ..process import run_process
from .pool import load_sealed_pool, pool_files
from .prepare import (audit_path, load_instance, load_prepared_p1, rca_diagnosis_schema, role_dir, role_private,
                      specialized_findings_schema)
from .prompts import ROLES, role_of, ronda_of, role_tools, server_name

RELEASE_P1_PATH = ROOT / "config/codex-release-p1.json"
BOOTSTRAP_P1 = ROOT / "bootstrap_p1.py"
STRIP_KEYS = {"$schema", "minLength", "maxLength", "minItems", "maxItems", "uniqueItems", "minimum", "maximum"}
DISABLED_FEATURES = ("shell_tool", "multi_agent", "multi_agent_v2", "apps", "plugins", "hooks",
                     "memories", "browser_use", "computer_use", "image_generation", "view_image",
                     "workspace_dependencies", "skill_search",
                     "skill_mcp_dependency_install", "plugin_discovery_prefetch", "remote_plugin",
                     "in_app_browser", "enable_mcp_apps", "goals")


def stage_dir(root, role):
    return role_private(root, role, "launcher")


def _strip(value):
    if isinstance(value, dict):
        return {k: _strip(v) for k, v in value.items() if k not in STRIP_KEYS}
    if isinstance(value, list):
        return [_strip(x) for x in value]
    return value


def generation_schema_role(role, snapshot, root=None):
    """Subconjunto conservador para generación estricta; la validación final conserva los límites.

    Una instancia de ronda (p1-0.4.0) genera con el esquema público que el controlador le preparó."""
    if ronda_of(role) > 0:
        manifest = read_json(scoped_file(root, "private/p1/%s/instance.json" % role))
        schema = _strip(read_json(scoped_file(root, "agents/%s/%s" % (role, manifest["schema_file"]))))
    elif role_of(role) == "rca":
        # p1-0.4.0: el esquema público del rca puede incluir consultas; sin carpeta se usa el de p1-0.3.2.
        public = scoped_file(root, "agents/rca/diagnosis.schema.json") if root is not None else None
        schema = _strip(read_json(public) if public is not None else rca_diagnosis_schema(snapshot["services"]))
    else:
        return _strip(specialized_findings_schema(snapshot["services"]))
    if role_of(role) == "rca":
        schema["properties"]["ranking"]["items"]["properties"]["service"]["enum"] = snapshot["services"]
    return schema


def build_spec_role(root, config, receipt, codex, slot):
    """Especificación de una instancia. Ronda 0: slot == rol, idéntica a p1-0.3.2. El servidor MCP y las
    herramientas salen del rol (role_of); carpeta, auditoría, etapa y perfiles salen de la instancia."""
    role = role_of(slot)
    stage = stage_dir(root, slot)
    mcp = role_private(root, slot, "mcp")
    tag = receipt["identity_sha256"][:12]
    name = slot.replace(".", "_")
    agent_profile, server_profile = "p1_%s_agent_%s" % (name, tag), "p1_%s_server_%s" % (name, tag)
    probe = str(ROOT / "src/rca_gpt/isolation_probe.py")
    runtime = {str(Path(sys.base_prefix).resolve()): "read", str(Path(sys.prefix).resolve()): "read"}
    base_executable = getattr(sys, "_base_executable", None)
    if base_executable:
        runtime[str(Path(base_executable).resolve().parent)] = "read"
    agent_fs = {":root": "deny", ":minimal": "read", **runtime, str(role_dir(root, slot)): "read", probe: "read"}
    server_fs = {":root": "deny", ":minimal": "read", **runtime,
                 str(ROOT / "bootstrap.py"): "read", str(BOOTSTRAP_P1): "read", str(ROOT / "src"): "read",
                 str(codex): "read", str(RELEASE_P1_PATH): "read",
                 str(ROOT / "schemas"): "read", str(ROOT / "prompts"): "read",
                 str(LEGACY_ROOT / "agent_runtime"): "read",
                 str(ROOT / "requirements.windows-py313.lock.txt"): "read",
                 str(ROOT / "scripts/check_case_processes.ps1"): "read",
                 str(root / "agents"): "read", str(stage): "read",
                 str(root / "private/run.json"): "read", str(root / "private/snapshot.json"): "read",
                 str(mcp): "write"}
    if role == "rca":
        server_fs[str(root / "private/p1/pool")] = "read"
    if ronda_of(slot) > 0:   # p1-0.4.0: el servidor verifica el manifiesto de su instancia antes de servir
        server_fs[str(root / "private/p1" / slot / "instance.json")] = "read"
    profiles ={agent_profile: {"filesystem": agent_fs, "network": {"enabled": False}},
                server_profile: {"filesystem": server_fs, "network": {"enabled": False}}}
    common = {"windows.sandbox": "mxc", "approval_policy": "never", "permissions": profiles,
              "project_doc_max_bytes": 0, "project_doc_fallback_filenames": [], "web_search": "disabled"}
    server_settings = {**common, "default_permissions": server_profile}
    server_args = [*config_arguments(server_settings), "sandbox",
                   "--include-managed-config", "--permission-profile", server_profile, "--",
                   sys.executable, "-I", "-B", str(BOOTSTRAP_P1), "serve", str(root), "--role", slot, "--guarded"]
    tools = list(role_tools(role))
    settings = {**common, "default_permissions": agent_profile, "forced_login_method": "chatgpt",
                "model_provider": "openai", "model": config.model,
                "model_reasoning_effort": config.reasoning_effort,
                "agents.enabled": False, "tools.experimental_request_user_input.enabled": False,
                "tools.update_plan.enabled": False,
                "project_root_markers": [".rca-boundary"], "history.persistence": "none",
                "developer_instructions": "", "skills.bundled.enabled": False,
                "skills.include_instructions": False, "shell_environment_policy.inherit": "none",
                "shell_environment_policy.ignore_default_excludes": False,
                "analytics.enabled": False, "otel.exporter": "none",
                "mcp_servers": {server_name(role): {"command": str(codex), "args": server_args,
                    "cwd": str(role_dir(root, slot)), "required": True, "enabled_tools": tools,
                    "startup_timeout_sec": 30, "tool_timeout_sec": config.tool_timeout_seconds + 10}}}
    settings.update({"features." + name: False for name in DISABLED_FEATURES})
    settings.update(executor_settings())
    argv = [str(codex), "exec", "--ignore-user-config", "--ignore-rules", "--strict-config",
            "--skip-git-repo-check", "--json", "--color", "never",   # sin --ephemeral: D8, codex_session.py
            "--model", config.model, "--cd", str(role_dir(root, slot)), *config_arguments(settings),
            "--output-schema", str(stage / "generation.schema.json"),
            "--output-last-message", str(stage / "output.raw.json"), "-"]
    if len(subprocess.list2cmdline(argv)) > 30_000:
        raise ValueError("Configuración excede la longitud admitida; no se abrevia eliminando controles")
    return {"schema_version": 1, "role": slot, "run_identity_sha256": receipt["identity_sha256"],
            "codex_executable": str(codex), "codex_sha256": sha256(codex),
            "python_executable": sys.executable, "python_sha256": sha256(sys.executable),
            "agent_profile": agent_profile, "server_profile": server_profile,
            "common_settings": common, "exec_settings": settings, "argv": argv,
            "working_directory": str(role_dir(root, slot)), "sandbox": "mxc",
            "expected_tools": tools, "implementation_validation": "not_run"}


def stage_role(prepared, role, *, codex_executable=None):
    role_of(role)
    root, config, snapshot, receipt = load_prepared_p1(prepared)
    instance = load_instance(root, receipt, role)["identity_sha256"] if ronda_of(role) > 0 else None
    if sys.platform != "win32":
        raise ValueError("El lanzador está dirigido a Windows MXC")
    pool_sha = None
    if role_of(role) == "rca":
        # el correlacionador solo se prepara con el pool sellado de su ronda (p1-0.4.0: rca.r<n> → pool v<n>)
        load_sealed_pool(root, receipt, ronda_of(role))
        pool_sha = sha256(scoped_file(root, pool_files(ronda_of(role))[1]))
    spec = build_spec_role(root, config, receipt, find_codex(codex_executable), role)
    stage = stage_dir(root, role)
    if any(stage.iterdir()):
        raise ValueError("La etapa de este rol ya fue preparada")
    files = {"exec-spec.json": spec, "generation.schema.json": generation_schema_role(role, snapshot, root)}
    for name, value in files.items():
        write_new(stage / name, value)
    manifest = {"schema_version": 1, "role": role, "run_identity_sha256": receipt["identity_sha256"],
                "files_sha256": {name: sha256(stage / name) for name in files},
                "release_policy_sha256": sha256(RELEASE_P1_PATH), "pool_seal_sha256": pool_sha,
                "validation_status": "not_run"}
    if instance is not None:   # p1-0.4.0: la etapa queda ligada al manifiesto de la instancia
        manifest["instance_identity_sha256"] = instance
    manifest["identity_sha256"] = digest(manifest)
    write_new(stage / "manifest.json", manifest)
    return {"status": "staged_not_verified", "role": role, "path": str(stage), "model_called": False,
            "launch_enabled": False, "stage_identity_sha256": manifest["identity_sha256"]}


def load_stage_role(prepared, role):
    root, config, snapshot, receipt = load_prepared_p1(prepared)
    stage = stage_dir(root, role)
    manifest = read_json(scoped_file(root, "private/p1/%s/launcher/manifest.json" % role))
    if digest({k: v for k, v in manifest.items() if k != "identity_sha256"}) != manifest["identity_sha256"]:
        raise ValueError("Preparación del lanzador alterada")
    if manifest["run_identity_sha256"] != receipt["identity_sha256"] or manifest["role"] != role:
        raise ValueError("El lanzador corresponde a otra ejecución o rol")
    if ronda_of(role) > 0 and manifest.get("instance_identity_sha256") != load_instance(root, receipt, role)["identity_sha256"]:
        raise ValueError("La etapa corresponde a otra preparación de la instancia")
    for name, expected in manifest["files_sha256"].items():
        if Path(name).name != name or sha256(scoped_file(root, "private/p1/%s/launcher/%s" % (role, name))) != expected:
            raise ValueError("Archivo del lanzador alterado")
    if sha256(RELEASE_P1_PATH) != manifest["release_policy_sha256"]:
        raise ValueError("Cambió la política de habilitación P1; preparar otra ejecución")
    if role_of(role) == "rca":
        _, _, _ = load_sealed_pool(root, receipt, ronda_of(role))
        if manifest["pool_seal_sha256"] != sha256(scoped_file(root, pool_files(ronda_of(role))[1])):
            raise ValueError("La etapa del correlacionador corresponde a otro pool")
    spec = read_json(stage / "exec-spec.json")
    if sha256(spec["codex_executable"]) != spec["codex_sha256"] or sha256(sys.executable) != spec["python_sha256"]:
        raise ValueError("Cambió el ejecutable Codex/Python desde la preparación")
    if spec != build_spec_role(root, config, receipt, Path(spec["codex_executable"]), role):
        raise ValueError("Especificación distinta de la política generada por el controlador")
    return root, config, snapshot, receipt, stage, spec, manifest


def isolation_status_role(prepared, role):
    root, _, _, _, stage, _, manifest = load_stage_role(prepared, role)
    report = scoped_file(root, "private/p1/%s/launcher/isolation-report.json" % role)
    if not report.exists():
        return {"status": "not_verified", "stage_identity_sha256": manifest["identity_sha256"]}
    value = read_json(report)
    if value["stage_identity_sha256"] != manifest["identity_sha256"]:
        raise ValueError("Informe de aislamiento de otra preparación")
    return value


def require_isolation_role(prepared, role):
    report = isolation_status_role(prepared, role)
    if report.get("status") != "verified":
        raise ValueError("Falta una verificación aprobada de los perfiles de aislamiento del rol " + role)
    age = (datetime.now(timezone.utc) - datetime.fromisoformat(report["created_at"])).total_seconds()
    if not 0 <= age <= 1800:
        raise ValueError("Verificación de aislamiento caducada; repetirla")
    return report


def verify_isolation_role(prepared, role):
    """Sondas locales de archivos y red para los dos perfiles del rol. No llama al modelo."""
    root, _, _, _, stage, spec, manifest = load_stage_role(prepared, role)
    report_path = scoped_file(root, "private/p1/%s/launcher/isolation-report.json" % role)
    if report_path.exists() or audit_path(root, role).exists():
        raise ValueError("Verificación ya realizada o sesión usada; preparar una ejecución nueva")
    canary = scoped_file(root, "private/isolation-canary.txt")
    if not canary.exists():
        canary.write_text("RCA_ISOLATION_CANARY_" + uuid.uuid4().hex, encoding="utf-8")
    other = next(r for r in ROLES if r != role and r != role_of(role))
    results = {}
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(2)
        port = listener.getsockname()[1]
        for kind, profile in (("agent", spec["agent_profile"]), ("server", spec["server_profile"])):
            reads = [{"path": str(role_dir(root, role) / "context.json"), "allowed": True},
                     {"path": str(canary), "allowed": False},
                     {"path": str(ROOT / "README.md"), "allowed": False},
                     {"path": str(root / "private/snapshot.json"), "allowed": kind == "server"},
                     {"path": str(role_dir(root, other) / "prompt.md"), "allowed": kind == "server"}]
            probe_input = {"reads": reads, "writes": [
                {"path": str(audit_path(root, role)), "allowed": kind == "server"},
                {"path": str(role_dir(root, role) / "forbidden-write.txt"), "allowed": False}],
                "network_port": port}
            settings = {**spec["common_settings"], "default_permissions": profile}
            argv = [spec["codex_executable"], *config_arguments(settings),
                    "sandbox", "--include-managed-config", "--permission-profile", profile, "--",
                    sys.executable, "-I", "-B", str(ROOT / "src/rca_gpt/isolation_probe.py")]
            try:
                result = run_process(argv, cwd=role_dir(root, role), input_text=canonical(probe_input),
                                     timeout_seconds=45, stdout_path=stage / (kind + "-probe.stdout"),
                                     stderr_path=stage / (kind + "-probe.stderr"))
                if result.returncode != 0:
                    passed = False
                    results[kind] = {"passed": False, "checks": {}, "exit_code": result.returncode,
                                     "error": "La sonda no terminó correctamente; consultar stderr privado"}
                else:
                    observed = parse_json(result.stdout)
                    passed = observed.get("status") == "passed"
                    results[kind] = {"passed": passed, "checks": observed.get("checks", {})}
            except (OSError, ValueError, TimeoutError) as error:
                passed = False
                results[kind] = {"passed": False, "checks": {}, "error_type": type(error).__name__,
                                 "error": "No se pudo verificar la sonda; revisar los registros privados"}
            if not passed:
                break
    passed = len(results) == 2 and all(value["passed"] for value in results.values())
    report = {"status": "verified" if passed else "failed", "role": role,
              "scope": "filesystem_and_local_network_probes",
              "stage_identity_sha256": manifest["identity_sha256"], "profiles": results,
              "native_tool_catalog_verified": False, "model_access_verified": False,
              "created_at": datetime.now(timezone.utc).isoformat()}
    write_new(report_path, report)
    return report
