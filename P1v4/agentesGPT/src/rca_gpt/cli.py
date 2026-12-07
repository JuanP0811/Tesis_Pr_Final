"""Entradas del controlador y del transporte; ninguna llamada LLM implícita."""

import argparse
from pathlib import Path
import sys

from .case import B1Config, prepare_case
from .codex_plan import integration_plan
from .finalize import finalize
from .io import canonical, write_new


def smoke(case_dir, output, *, case_id="case-0001"):
    from .tools import B1ToolSession

    root = prepare_case(case_dir, output, case_id=case_id)
    with B1ToolSession(root) as session:
        services = session.call("list_services", {})["services"]
        session.call("get_topology", {})
        service = services[0]
        for name, arguments in (
            ("query_metrics", {"service": service, "metrics": ["cpu_cores"]}),
            ("query_logs", {"service": service, "phase": "POST"}),
            ("query_traces", {"dst": service}),
            ("get_k8s_state", {"service": service}),
            ("resolve_ip", {"ip": "127.0.0.1"}),
        ):
            session.call(name, arguments)
    # Abstención guionada. Comprueba cableado, no calidad diagnóstica ni LLM.
    diagnosis = {"status": "abstained", "ranking": [], "evidence_interpretations": [],
                 "limitations": ["Prueba del recorrido sin modelo; no se realizó inferencia causal."]}
    path = root / "private/scripted-diagnosis.json"
    write_new(path, diagnosis)
    return finalize(root, path, execution_kind="offline_wiring_test")


def main(argv=None):
    # JSON y mensajes estables también bajo PowerShell con página de códigos local.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="B1: preparación, aislamiento y ejecución Codex controlada")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("prepare", "smoke"):
        command = commands.add_parser(name)
        command.add_argument("case_dir", type=Path)
        command.add_argument("--out", type=Path, required=True)
        command.add_argument("--case-id", required=True)
        if name == "prepare":
            command.add_argument("--model", choices=("gpt-6-luna", "gpt-6.1-terra"), default="gpt-6-luna")
            command.add_argument("--reasoning-effort", choices=("low", "medium", "high"), default="high")
    for name in ("plan", "serve", "finalize", "stage-launch", "isolation-status", "verify-isolation", "smoke-sandbox", "run"):
        command = commands.add_parser(name)
        command.add_argument("prepared", type=Path)
        if name == "finalize":
            command.add_argument("--diagnosis", type=Path, required=True)
        elif name == "stage-launch":
            command.add_argument("--codex-exe", type=Path)
        elif name == "serve":
            command.add_argument("--guarded", action="store_true")
        elif name == "run":
            command.add_argument("--allow-model-request", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.command == "prepare":
            root = prepare_case(args.case_dir, args.out, case_id=args.case_id, config=B1Config(model=args.model, reasoning_effort=args.reasoning_effort))
            result = {"status": "prepared", "path": str(root), "live_execution_enabled": False}
        elif args.command == "smoke":
            result = smoke(args.case_dir, args.out, case_id=args.case_id)
        elif args.command == "plan":
            result = integration_plan(args.prepared)
        elif args.command == "serve":
            from .mcp_server import run
            run(args.prepared, guarded=args.guarded)
            return 0
        elif args.command == "stage-launch":
            from .isolation import stage_launch
            result = stage_launch(args.prepared, codex_executable=args.codex_exe)
        elif args.command == "isolation-status":
            from .isolation import isolation_status
            result = isolation_status(args.prepared)
        elif args.command == "verify-isolation":
            from .isolation import verify_isolation
            result = verify_isolation(args.prepared)
        elif args.command == "run":
            from .launcher import run_b1
            result = run_b1(args.prepared, allow_model_request=args.allow_model_request)
        elif args.command == "smoke-sandbox":
            from .local_validation import sandbox_smoke
            result = sandbox_smoke(args.prepared)
        else:
            result = finalize(args.prepared, args.diagnosis)
    except (ValueError, OSError) as error:
        print("Error: " + str(error), file=sys.stderr)
        return 2
    print(canonical(result))
    if args.command == "verify-isolation" and result.get("status") != "verified":
        return 2
    return 0
