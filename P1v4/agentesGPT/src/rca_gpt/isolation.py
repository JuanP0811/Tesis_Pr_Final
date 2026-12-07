"""Preparación de permisos y verificación futura; generar archivos no prueba nada."""

from copy import deepcopy
from datetime import datetime, timezone
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import uuid

from .case import B1_TOOLS, load_prepared
from .io import ROOT, LEGACY_ROOT, canonical, digest, read_json, scoped_file, sha256, write_new
from .process import run_process


RELEASE_PATH = ROOT / "config/codex-release.json"


def toml_value(value):
    if isinstance(value, str):
        import json
        return json.dumps(value, ensure_ascii=False)
    if type(value) is bool:
        return "true" if value else "false"
    if type(value) is int:
        return str(value)
    if isinstance(value, list):
        return "[" + ",".join(toml_value(x) for x in value) + "]"
    if isinstance(value, dict):
        return "{" + ",".join(toml_value(str(k)) + "=" + toml_value(v) for k, v in value.items()) + "}"
    raise ValueError("Tipo no permitido en configuración Codex")


def config_arguments(settings):
    result = []
    for key, value in settings.items():
        result.extend(["-c", key + "=" + toml_value(value)])
    return result


# p1-0.3.2 (D8, PREREGISTRO_ARREGLO_INFRA): se intentó desactivar code_mode, pero los modelos gpt-6 declaran
# tool_mode=code_mode_only en Codex 0.167.2. Con features.code_mode=false el ejecutor sigue presente y además
# reaparecen APIs nativas anidadas (apply_patch, recursos MCP, reloj). Se mantiene la política aprobada.
CODE_MODE = True
# D8, prueba corta (2026-12-01): ¿sube el tope de salida de code_mode? No entra en auxiliary_policy_digest.
TOOL_OUTPUT_TOKEN_LIMIT = 100000


def executor_settings():
    """Controles del ejecutor de Codex comunes a B1 y a cada rol de P1."""
    settings = _executor_controls()
    if TOOL_OUTPUT_TOKEN_LIMIT is not None:
        settings["tool_output_token_limit"] = TOOL_OUTPUT_TOKEN_LIMIT
    return settings


def _executor_controls():
    if CODE_MODE:
        # El ejecutor V8 solo puede componer llamadas MCP del caso; excluir del
        # espacio anidado todas las APIs nativas (parches, recursos y reloj).
        return {"features.code_mode": {"enabled": True, "excluded_tool_namespaces": ["functions", "clock"]},
                "features.code_mode_host": {"enabled": True, "disable_in_process_fallback": True},
                "features.skip_host_skill_discovery": True}
    return {"features.code_mode": False, "features.code_mode_host": False,
            "features.skip_host_skill_discovery": True}


def auxiliary_policy_digest(settings):
    controls = {key: value for key, value in settings.items()
                if key.startswith(("features.", "tools.", "agents."))
                or key in ("model", "model_provider", "web_search", "forced_login_method")}
    return digest(controls)


def find_codex(executable=None):
    # Ruta explícita por entorno: permite fijar el binario aprobado aunque el CLI global se actualice.
    # La identidad la siguen exigiendo los controles (versión y sha256 de la aprobación nativa).
    if executable is None and os.environ.get("RCA_CODEX_EXE"):
        executable = os.environ["RCA_CODEX_EXE"]
    if executable is not None:
        path = Path(executable).resolve()
        if path.suffix.lower() != ".exe" or not path.is_file():
            raise ValueError("Se requiere la ruta del binario codex.exe; no se ejecutan shims de shell")
        return path
    expected_version = read_json(RELEASE_PATH)["codex_version"]
    shim = shutil.which("codex.cmd") or shutil.which("codex")
    if shim:
        # Enumeración de archivos, sin ejecutar Node ni el shim de PowerShell.
        package = Path(shim).resolve().parent / "node_modules/@openai/codex"
        if package.is_dir() and read_json(package / "package.json").get("version") == expected_version:
            candidates = sorted(package.glob("**/codex.exe"))
            if len(candidates) == 1:
                return candidates[0].resolve()
    # Un codex.exe anterior puede aparecer en PATH junto al shim npm vigente.
    # No escogerlo por precedencia sin comprobar su identidad de instalación.
    direct = shutil.which("codex.exe")
    if direct:
        resolved = Path(direct).resolve()
        if any(part.startswith(expected_version + "-") for part in resolved.parts):
            return resolved
    raise ValueError("No se encontró un único codex.exe; indicar --codex-exe explícitamente")


def generation_schema(snapshot):
    schema = deepcopy(read_json(ROOT / "schemas/diagnosis.schema.json"))
    # Subconjunto conservador para generación estricta. La validación final
    # conserva todos los límites del contrato local original.
    def strip(value):
        if isinstance(value, dict):
            return {k: strip(v) for k, v in value.items()
                    if k not in {"$schema", "minLength", "maxLength", "minItems", "maxItems",
                                 "uniqueItems", "minimum", "maximum"}}
        if isinstance(value, list):
            return [strip(x) for x in value]
        return value
    schema = strip(schema)
    schema["properties"]["ranking"]["items"]["properties"]["service"]["enum"] = snapshot["services"]
    return schema


def build_spec(root, config, receipt, codex):
    stage = root / "private/launcher"
    tag = receipt["identity_sha256"][:12]
    agent_profile, server_profile = "b1_agent_" + tag, "b1_server_" + tag
    probe = str(ROOT / "src/rca_gpt/isolation_probe.py")
    runtime = {str(Path(sys.base_prefix).resolve()): "read", str(Path(sys.prefix).resolve()): "read"}
    # Los venv de Python Store remiten al alias de ejecución, cuyo directorio
    # es distinto de base_prefix. Conceder solo ese runtime, nunca AppData entero.
    base_executable = getattr(sys, "_base_executable", None)
    if base_executable:
        runtime[str(Path(base_executable).resolve().parent)] = "read"
    agent_fs = {":root": "deny", ":minimal": "read", **runtime,
                str(root / "agent"): "read", probe: "read"}
    server_fs = {":root": "deny", ":minimal": "read", **runtime,
                 str(ROOT / "bootstrap.py"): "read", str(ROOT / "src"): "read",
                 str(codex): "read", str(RELEASE_PATH): "read",
                 str(ROOT / "schemas"): "read", str(LEGACY_ROOT / "agent_runtime"): "read",
                 str(ROOT / "requirements.windows-py313.lock.txt"): "read",
                 str(ROOT / "scripts/check_case_processes.ps1"): "read",
                 str(root / "agent"): "read", str(stage): "read",
                 str(root / "private/run.json"): "read", str(root / "private/snapshot.json"): "read",
                 # MXC necesita un directorio escribible para crear archivos.
                 # Confinarlo a auditoría; no conceder escritura sobre private/.
                 str(root / "private/mcp"): "write"}
    profiles = {agent_profile: {"filesystem": agent_fs, "network": {"enabled": False}},
                server_profile: {"filesystem": server_fs, "network": {"enabled": False}}}
    common = {"windows.sandbox": "mxc", "approval_policy": "never", "permissions": profiles,
              "project_doc_max_bytes": 0, "project_doc_fallback_filenames": [],
              "web_search": "disabled"}
    server_settings = {**common, "default_permissions": server_profile}
    # --strict-config está soportado por exec, no por el helper sandbox.
    # El helper conserva los perfiles explícitos y los requisitos administrados.
    server_args = [*config_arguments(server_settings), "sandbox",
                   "--include-managed-config", "--permission-profile", server_profile, "--",
                   sys.executable, "-I", "-B", str(ROOT / "bootstrap.py"), "serve", str(root), "--guarded"]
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
                "mcp_servers": {"tesis_b1": {"command": str(codex), "args": server_args,
                    "cwd": str(root / "agent"), "required": True, "enabled_tools": list(B1_TOOLS),
                    "startup_timeout_sec": 30, "tool_timeout_sec": config.tool_timeout_seconds + 10}}}
    disabled = ("shell_tool", "multi_agent", "multi_agent_v2", "apps", "plugins", "hooks",
                "memories", "browser_use", "computer_use", "image_generation", "view_image",
                "workspace_dependencies", "skill_search",
                "skill_mcp_dependency_install", "plugin_discovery_prefetch", "remote_plugin",
                "in_app_browser", "enable_mcp_apps", "goals")
    settings.update({"features." + name: False for name in disabled})
    settings.update(executor_settings())
    argv = [str(codex), "exec", "--ignore-user-config", "--ignore-rules", "--strict-config",
            "--skip-git-repo-check", "--json", "--color", "never",   # sin --ephemeral: D8, codex_session.py
            "--model", config.model, "--cd", str(root / "agent"), *config_arguments(settings),
            "--output-schema", str(stage / "generation.schema.json"),
            "--output-last-message", str(stage / "diagnosis.raw.json"), "-"]
    if len(subprocess.list2cmdline(argv)) > 30_000:
        raise ValueError("Configuración excede la longitud admitida; no se abrevia eliminando controles")
    return {"schema_version": 1, "run_identity_sha256": receipt["identity_sha256"],
            "codex_executable": str(codex), "codex_sha256": sha256(codex),
            "python_executable": sys.executable, "python_sha256": sha256(sys.executable),
            "agent_profile": agent_profile, "server_profile": server_profile,
            "common_settings": common, "exec_settings": settings, "argv": argv,
            "working_directory": str(root / "agent"), "sandbox": "mxc",
            "expected_tools": list(B1_TOOLS), "implementation_validation": "not_run"}


def stage_launch(prepared, *, codex_executable=None):
    root, config, snapshot, receipt = load_prepared(prepared)
    if sys.platform != "win32":
        raise ValueError("La primera implementación del lanzador está dirigida a Windows MXC")
    codex = find_codex(codex_executable)
    spec = build_spec(root, config, receipt, codex)
    stage = scoped_file(root, "private/launcher")
    stage.mkdir(exist_ok=False)
    files = {"exec-spec.json": spec, "generation.schema.json": generation_schema(snapshot)}
    for name, value in files.items():
        write_new(stage / name, value)
    manifest = {"schema_version": 1, "run_identity_sha256": receipt["identity_sha256"],
                "files_sha256": {name: sha256(stage / name) for name in files},
                "release_policy_sha256": sha256(RELEASE_PATH), "validation_status": "not_run"}
    manifest["identity_sha256"] = digest(manifest)
    write_new(stage / "manifest.json", manifest)
    return {"status": "staged_not_verified", "path": str(stage), "model_called": False,
            "launch_enabled": False, "stage_identity_sha256": manifest["identity_sha256"]}


def load_stage(prepared):
    root, config, snapshot, receipt = load_prepared(prepared)
    stage = scoped_file(root, "private/launcher")
    manifest = read_json(scoped_file(root, "private/launcher/manifest.json"))
    if digest({k: v for k, v in manifest.items() if k != "identity_sha256"}) != manifest["identity_sha256"]:
        raise ValueError("Preparación del lanzador alterada")
    if manifest["run_identity_sha256"] != receipt["identity_sha256"]:
        raise ValueError("El lanzador corresponde a otra ejecución")
    for name, expected in manifest["files_sha256"].items():
        if Path(name).name != name or sha256(scoped_file(root, Path("private/launcher") / name)) != expected:
            raise ValueError("Archivo del lanzador alterado")
    if sha256(RELEASE_PATH) != manifest["release_policy_sha256"]:
        raise ValueError("Cambió la política de habilitación; preparar otra ejecución")
    spec = read_json(stage / "exec-spec.json")
    if sha256(spec["codex_executable"]) != spec["codex_sha256"] or sha256(sys.executable) != spec["python_sha256"]:
        raise ValueError("Cambió el ejecutable Codex/Python desde la preparación")
    expected_spec = build_spec(root, config, receipt, Path(spec["codex_executable"]))
    if spec != expected_spec:
        raise ValueError("Especificación distinta de la política generada por el controlador")
    return root, config, snapshot, receipt, stage, spec, manifest


def isolation_status(prepared):
    root, _, _, _, stage, _, manifest = load_stage(prepared)
    report = scoped_file(root, "private/launcher/isolation-report.json")
    if not report.exists():
        return {"status": "not_verified", "stage_identity_sha256": manifest["identity_sha256"]}
    value = read_json(report)
    if value["stage_identity_sha256"] != manifest["identity_sha256"]:
        raise ValueError("Informe de aislamiento de otra preparación")
    return value


def verify_isolation(prepared):
    """Comando de prueba explícito para una etapa futura. No llama al modelo."""
    root, _, _, _, stage, spec, manifest = load_stage(prepared)
    report_path = scoped_file(root, "private/launcher/isolation-report.json")
    if report_path.exists() or scoped_file(root, "private/mcp/tool-audit.jsonl").exists():
        raise ValueError("Verificación ya realizada o sesión usada; preparar una ejecución nueva")
    canary = scoped_file(root, "private/isolation-canary.txt")
    canary.write_text("RCA_ISOLATION_CANARY_" + uuid.uuid4().hex, encoding="utf-8")
    results = {}
    # Listener local controlado: evita confundir rechazo por servicio ausente con
    # una denegación real de red. Solo se crea si se invoca este comando explícito.
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(2)
        port = listener.getsockname()[1]
        for role, profile in (("agent", spec["agent_profile"]), ("server", spec["server_profile"])):
            reads = [{"path": str(root / "agent/context.json"), "allowed": True},
                     {"path": str(canary), "allowed": False},
                     {"path": str(ROOT / "README.md"), "allowed": False},
                     {"path": str(root / "private/snapshot.json"), "allowed": role == "server"}]
            probe_input = {"reads": reads, "writes": [
                {"path": str(root / "private/mcp/tool-audit.jsonl"), "allowed": role == "server"},
                {"path": str(root / "agent/forbidden-write.txt"), "allowed": False}],
                "network_port": port}
            settings = {**spec["common_settings"], "default_permissions": profile}
            argv = [spec["codex_executable"], *config_arguments(settings),
                    "sandbox", "--include-managed-config", "--permission-profile", profile, "--",
                    sys.executable, "-I", "-B", str(ROOT / "src/rca_gpt/isolation_probe.py")]
            try:
                result = run_process(argv, cwd=root / "agent", input_text=canonical(probe_input),
                                     timeout_seconds=45, stdout_path=stage / (role + "-probe.stdout"),
                                     stderr_path=stage / (role + "-probe.stderr"))
                from .io import parse_json
                if result.returncode != 0:
                    passed = False
                    results[role] = {"passed": False, "checks": {}, "exit_code": result.returncode,
                                     "error": "La sonda no terminó correctamente; consultar stderr privado"}
                else:
                    observed = parse_json(result.stdout)
                    passed = observed.get("status") == "passed"
                    results[role] = {"passed": passed, "checks": observed.get("checks", {})}
            except (OSError, ValueError, TimeoutError) as error:
                passed = False
                results[role] = {"passed": False, "checks": {}, "error_type": type(error).__name__,
                                 "error": "No se pudo verificar la sonda; revisar los registros privados"}
            if not passed:
                break
    passed = len(results) == 2 and all(value["passed"] for value in results.values())
    report = {"status": "verified" if passed else "failed", "scope": "filesystem_and_local_network_probes",
              "stage_identity_sha256": manifest["identity_sha256"], "profiles": results,
              "native_tool_catalog_verified": False, "model_access_verified": False,
              "created_at": datetime.now(timezone.utc).isoformat()}
    write_new(report_path, report)
    return report
