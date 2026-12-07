"""Contrato de integración de P1. No lanza Codex ni autoriza inferencia."""

from ..io import ROOT, read_json
from .launch import RELEASE_P1_PATH
from .prepare import load_prepared_p1, role_dir
from .prompts import ROLES, SPECIALISTS, role_tools, server_name


def integration_plan_p1(prepared):
    root, config, snapshot, receipt = load_prepared_p1(prepared)
    release = read_json(RELEASE_P1_PATH)
    return {
        "method": "p1", "case_id": snapshot["case_id"], "model": config.model,
        "reasoning_effort": config.reasoning_effort,
        "transport": "codex exec por rol + MCP stdio por rol", "authentication": "ChatGPT subscription",
        "sessions": [{"order": index, "role": role, "mcp_server": server_name(role),
                      "enabled_tools": list(role_tools(role)),
                      "agent_read_scope": str(role_dir(root, role)),
                      "output": "findings.schema.json" if role in SPECIALISTS else "diagnosis.schema.json"}
                     for index, role in enumerate(ROLES, 1)],
        "per_session_limits": {"max_tool_calls": config.max_tool_calls, "timeout_seconds": config.case_timeout_seconds,
                               "note": "Topes de seguridad, no presupuesto; los tokens solo se miden."},
        "launch_enabled": False,
        "release_policy_enabled": release.get("model_execution_enabled") is True,
        "release_validation_status": release.get("validation_status"),
        "approval_scope": release.get("approval_scope"),
        "campaign_enabled": release.get("campaign_enabled", False),
        "failure_policy": {"specialist_failed_after_launch": "rol forzado; el caso continúa",
                           "failure_before_launch": "se aborta el caso completo; no se acepta nada",
                           "rca_failed": "caso sin diagnóstico; no se reintenta automáticamente"},
        "blocking_checks": [
            "Política config/codex-release-p1.json habilitada, validada y con catálogo nativo aprobado por rol.",
            "Verificación de aislamiento reciente justo antes de cada sesión.",
            "Versión de Codex, login ChatGPT y modelo solicitado comprobados antes de cada sesión.",
            "Modelo y hash de caso permitidos en la política P1.",
            "La etapa del correlacionador se crea solo con el pool sellado.",
        ],
        "controller_only": [str(root / "private"), str(root / "artifacts")],
        "required_codex_controls": {
            "single_fresh_session_per_role": True, "web_search": "disabled", "multi_agent": False,
            "shell_tool": False, "apps": False, "plugins": False, "hooks": False,
            "personal_instructions_and_memory": False, "browser_and_computer_use": False,
            "command_network_access": False, "privilege_escalation": False,
        },
        "run_identity_sha256": receipt["identity_sha256"],
        "release_policy": str(RELEASE_P1_PATH),
        "note": "plan no autoriza ni inicia inferencia.",
    }
