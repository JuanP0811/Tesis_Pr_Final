"""Command line entry point."""
import argparse

from . import freeze
from .official import canonical
from .runner import run_pipeline


def main(argv=None):
    parser = argparse.ArgumentParser(prog="b0_pipeline")
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run")
    run.add_argument("--mode", choices=("dev", "campaign"), required=True)
    run.add_argument("--cases-root", required=True)
    run.add_argument("--work-root", required=True)
    run.add_argument("--freeze")
    run.add_argument("--cases")
    freeze_parser = commands.add_parser("freeze")
    actions = freeze_parser.add_subparsers(dest="action", required=True)
    actions.add_parser("create").add_argument("--out", required=True)
    actions.add_parser("verify").add_argument("--freeze", required=True)
    args = parser.parse_args(argv)
    if args.command == "run" and args.mode == "campaign" and args.cases is not None:
        parser.error("--cases is available only in dev mode")
    try:
        if args.command == "run":
            result = run_pipeline(args.mode, args.cases_root, args.work_root, args.freeze, cases=args.cases)
        elif args.action == "create":
            result = freeze.create(args.out)
        else:
            result = freeze.verify(args.freeze)
    except (OSError, ValueError, KeyError, TypeError, ImportError) as error:
        result = {"status": "ERROR", "error": type(error).__name__}
    print(canonical(result).decode("utf-8"), end="")
    return 0 if result["status"] in ("OK", "COMPLETED") else 2
