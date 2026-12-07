"""Inspección local del catálogo renderizado de Codex para un rol de P1, sin turn/start ni inferencia.

Usa un CODEX_HOME vacío para reproducir la exclusión de configuración de usuario
de exec --ignore-user-config. No copia credenciales. debug y exec son superficies
distintas: el informe declara esta limitación y no habilita el modelo.
"""

import argparse
import json
import os
from pathlib import Path
import re
import sys

project = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True
sys.path.insert(0, str(project / "src"))

from rca_gpt.io import canonical, digest, read_json, sha256, write_new
from rca_gpt.isolation import auxiliary_policy_digest, config_arguments
from rca_gpt.p1.launch import load_stage_role
from rca_gpt.p1.prepare import audit_path
from rca_gpt.p1.prompts import role_of, role_tools
from rca_gpt.process import run_process


def flatten_tools(tools, prefix=""):
    names = []
    for tool in tools:
        name = prefix + tool.get("name", tool.get("function", {}).get("name", "?"))
        if tool.get("type") == "namespace":
            names.extend(flatten_tools(tool["tools"], name + "."))
        else:
            names.append(name)
    return names


def inspect(prepared, role):
    root, config, _, receipt, stage, spec, manifest = load_stage_role(prepared, role)
    expected_tools = list(role_tools(role))
    output = stage / "native-inspection"
    output.mkdir(exist_ok=False)
    inspection_home = output / "codex-profile"
    inspection_home.mkdir()
    # Este cambio afecta solo a este proceso de inspección y sus hijos, nunca
    # al shell del usuario ni a la configuración o autenticación existentes.
    os.environ["CODEX_HOME"] = str(inspection_home)
    settings = {**spec["exec_settings"], "model": config.model}
    base_command = [spec["codex_executable"], *config_arguments(settings)]
    validation = run_process([spec["codex_executable"], "app-server", "--strict-config",
                              *config_arguments(settings), "--print-startup-config"],
                             cwd=root / "agents" / role, timeout_seconds=30,
                             stdout_path=output / "startup.json", stderr_path=output / "startup.stderr")
    if validation.returncode:
        raise ValueError("Codex rechazó la configuración estricta; revisar startup.stderr")
    rendered = run_process([*base_command, "debug", "prompt-input",
                            "CONTROL LOCAL: inspeccionar sesión sin diagnosticar ni ejecutar herramientas."],
                           cwd=root / "agents" / role, timeout_seconds=35,
                           stdout_path=output / "rendered-input.json", stderr_path=output / "render.stderr")
    if rendered.returncode:
        raise ValueError("No se pudo renderizar la sesión local; revisar render.stderr")
    data = json.loads(rendered.stdout)
    helpers = [name for item in data if item.get("type") == "additional_tools"
               for name in flatten_tools(item.get("tools", []))]
    declared = set()
    no_direct_io = False
    for item in data:
        if item.get("type") == "additional_tools":
            for namespace in item["tools"]:
                for tool in namespace.get("tools", []):
                    declared.update(re.findall(r"### `([^`]+)`", tool.get("description", "")))
                    if namespace.get("name") == "functions" and tool.get("name") == "exec":
                        no_direct_io = "no Node, no file system, no network access" in tool.get("description", "")
    # debug prompt-input puede cerrar sus servidores al terminar sin emitir un
    # cierre MCP limpio. Registrar ese hecho, sin falsificar un marcador y sin
    # relajar la exigencia de cierre que conserva el lanzador de diagnósticos.
    ready = read_json(root / "private/p1" / role / "mcp/mcp-ready.json")
    if (ready["run_identity_sha256"] != receipt["identity_sha256"]
            or ready["stage_identity_sha256"] != manifest["identity_sha256"]):
        raise ValueError("La conexión MCP pertenece a otra preparación")
    if ready["tools"] != expected_tools:
        raise ValueError("El catálogo MCP no corresponde al rol")
    text = canonical(data)
    controls = {
        "subagent_tools_absent_from_render": not any(name.startswith("collaboration.") or "spawn_agent" in name for name in helpers),
        "human_input_tools_absent_from_render": not any("request_user_input" in name for name in helpers),
        "strict_configuration_accepted": validation.returncode == 0,
        "only_expected_mcp_tools": ready["tools"] == expected_tools,
        "model_visible_read_only_sandbox": "`sandbox_mode` is `read-only`" in text,
        "credentials_copied": False,
        "executor_declares_no_direct_io": no_direct_io,
        "native_nested_apis_absent": not declared,
        "only_expected_auxiliaries": sorted(helpers) == ["clock.sleep", "functions.exec", "functions.wait"],
        "native_namespaces_excluded": settings.get("features.code_mode") == {
            "enabled": True, "excluded_tool_namespaces": ["functions", "clock"]},
    }
    approved = all(value for name, value in controls.items() if name != "credentials_copied")
    report = {
        "status": "approved_bounded_auxiliaries" if approved else "inspected_not_strictly_compliant",
        "bounded_auxiliaries_approved": approved,
        "policy_sha256": auxiliary_policy_digest(settings),
        "role": role, "strict_seven_tools_only": False,
        "model_requested": config.model, "model_called": False, "diagnosis_generated": False,
        "model_access_verified": False, "auth_verified": False,
        "input_case_manifest_sha256": receipt["source_manifest_sha256"],
        "run_identity_sha256": receipt["identity_sha256"],
        "stage_identity_sha256": manifest["identity_sha256"],
        "codex_sha256": spec["codex_sha256"],
        "mcp_tools": ready["tools"], "native_helpers": helpers,
        "helper_api_declarations": sorted(declared), "controls": controls,
        "rendered_input_sha256": sha256(output / "rendered-input.json"),
        "startup_config_sha256": sha256(output / "startup.json"),
        "audit_sha256": sha256(audit_path(root, role)),
        "clean_mcp_close_marker_present": (root / "private/p1" / role / "mcp/mcp-closed.json").exists(),
        "limitations": [
            "Se inspeccionó debug prompt-input; no se inició una ejecución de diagnóstico con exec.",
            "Las declaraciones de APIs en descripciones no acreditan ejecución exitosa ni una fuga de datos.",
            "El perfil de inspección no contiene credenciales; no verifica acceso de la suscripción al modelo.",
            "Se aprueba la política de las herramientas MCP del rol más tres auxiliares sin I/O directo; no se afirma que no existan otros nombres de herramientas.",
        ],
    }
    write_new(output / "report.json", report)
    return report, output


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("prepared", type=Path)
    parser.add_argument("--role", required=True, help="rol o instancia de ronda (p. ej. traces.r1)")
    args = parser.parse_args()
    role_of(args.role)
    report, output = inspect(args.prepared, args.role)
    print(canonical({"status": report["status"], "strict_seven_tools_only": report["strict_seven_tools_only"],
                     "mcp_tools": report["mcp_tools"], "native_helpers": report["native_helpers"],
                     "controls": report["controls"], "model_called": False, "report": str(output / "report.json")}))
    raise SystemExit(0 if report["bounded_auxiliaries_approved"] else 2)
