"""Contrato de integración. No lanza Codex antes de verificar aislamiento real."""

import sys

from .case import B1_TOOLS, load_prepared
from .io import ROOT, read_json


def integration_plan(prepared):
    root, config, snapshot, receipt = load_prepared(prepared)
    release = read_json(ROOT / "config/codex-release.json")
    return {
        "method": "b1", "case_id": snapshot["case_id"], "model": config.model,
        "reasoning_effort": config.reasoning_effort,
        "transport": "codex exec + MCP stdio", "authentication": "ChatGPT subscription",
        "launch_enabled": False,
        "release_policy_enabled": release.get("model_execution_enabled") is True,
        "approval_scope": release.get("approval_scope"),
        "campaign_enabled": release.get("campaign_enabled", False),
        "blocking_checks": [
            "Preparar perfiles y verificar aislamiento reciente para esta ejecución específica.",
            "Exigir binario y política aprobados: siete consultas B1 y tres auxiliares sin I/O directo.",
            "Comprobar versión, login ChatGPT y modelo solicitado al ejecutar run.",
            "Exigir coincidencia con el modelo y hash de caso permitidos en codex-release.json.",
        ],
        "agent_read_scope": str(root / "agent"),
        "agent_write_scope": "ninguno; el controlador captura la respuesta final",
        "controller_only": [str(root / "private"), str(root / "artifacts")],
        "mcp": {"name": "tesis_b1", "required": True, "enabled_tools": list(B1_TOOLS),
                "command": sys.executable,
                "args": ["-B", str(ROOT / "bootstrap.py"), "serve", str(root)]},
        "required_codex_controls": {
            "single_fresh_session": True, "web_search": "disabled", "multi_agent": False,
            "shell_tool": False, "apps": False, "plugins": False, "hooks": False,
            "personal_instructions_and_memory": False, "browser_and_computer_use": False,
            "command_network_access": False, "privilege_escalation": False,
        },
        "run_identity_sha256": receipt["identity_sha256"],
        "note": "plan no autoriza ni inicia inferencia. El piloto anterior no sustituye los controles de esta ejecución.",
        "implementation": {"launcher": "pilot_completed_with_reviewed_recovery", "stage_command": "stage-launch",
                           "isolation_command": "verify-isolation", "run_command": "run --allow-model-request",
                           "release_policy": str(ROOT / "config/codex-release.json")},
    }
