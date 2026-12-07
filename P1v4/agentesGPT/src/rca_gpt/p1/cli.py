"""Entradas del controlador P1; ninguna llamada LLM implícita. Uso: python -B -m rca_gpt.p1 <comando>."""

import argparse
from pathlib import Path
import sys

from ..io import canonical, read_json
from .prompts import role_of


def slot_arg(value):
    try:
        role_of(value)
    except ValueError:
        raise argparse.ArgumentTypeError("rol o instancia P1 inválida: %s" % value) from None
    return value


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="P1: preparación, servidor por rol, pool y finalización")
    commands = parser.add_subparsers(dest="command", required=True)
    prepare = commands.add_parser("prepare")
    prepare.add_argument("case_dir", type=Path)
    prepare.add_argument("--out", type=Path, required=True)
    prepare.add_argument("--case-id", required=True)
    prepare.add_argument("--model", choices=("gpt-6-luna", "gpt-6.1-terra"), default="gpt-6-luna")
    prepare.add_argument("--reasoning-effort", choices=("low", "medium", "high"), default="high")
    serve = commands.add_parser("serve")
    serve.add_argument("prepared", type=Path)
    serve.add_argument("--role", type=slot_arg, required=True)
    serve.add_argument("--guarded", action="store_true")
    for name in ("stage-launch", "isolation-status", "verify-isolation", "smoke-sandbox"):
        command = commands.add_parser(name)
        command.add_argument("prepared", type=Path)
        command.add_argument("--role", type=slot_arg, required=True)
        if name == "stage-launch":
            command.add_argument("--codex-exe", type=Path)
    plan = commands.add_parser("plan")
    plan.add_argument("prepared", type=Path)
    run_parser = commands.add_parser("run")
    run_parser.add_argument("prepared", type=Path)
    run_parser.add_argument("--allow-model-request", action="store_true")
    pool = commands.add_parser("build-pool")
    pool.add_argument("prepared", type=Path)
    pool.add_argument("--outcomes", type=Path, required=True)
    finalize = commands.add_parser("finalize")
    finalize.add_argument("prepared", type=Path)
    finalize.add_argument("--diagnosis", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "prepare":
            from .prepare import P1Config, prepare_p1
            config = P1Config(model=args.model, reasoning_effort=args.reasoning_effort)
            result = {"status": "prepared", "path": str(prepare_p1(args.case_dir, args.out, case_id=args.case_id, config=config)),
                      "live_execution_enabled": False}
        elif args.command == "serve":
            from .server import run
            run(args.prepared, args.role, guarded=args.guarded)
            return 0
        elif args.command == "stage-launch":
            from .launch import stage_role
            result = stage_role(args.prepared, args.role, codex_executable=args.codex_exe)
        elif args.command == "isolation-status":
            from .launch import isolation_status_role
            result = isolation_status_role(args.prepared, args.role)
        elif args.command == "verify-isolation":
            from .launch import verify_isolation_role
            result = verify_isolation_role(args.prepared, args.role)
            if result.get("status") != "verified":
                print(canonical(result))
                return 2
        elif args.command == "smoke-sandbox":
            from .validate import sandbox_smoke_role
            result = sandbox_smoke_role(args.prepared, args.role)
        elif args.command == "plan":
            from .plan import integration_plan_p1
            result = integration_plan_p1(args.prepared)
        elif args.command == "run":
            from .runner import run_p1
            result = run_p1(args.prepared, allow_model_request=args.allow_model_request)
        elif args.command == "build-pool":
            from .pool import build_pool
            result = build_pool(args.prepared, read_json(args.outcomes))
        else:
            from .finalize import finalize_p1
            result = finalize_p1(args.prepared, args.diagnosis)
    except (ValueError, OSError) as error:
        print("Error: " + str(error), file=sys.stderr)
        return 2
    print(canonical(result))
    return 0
