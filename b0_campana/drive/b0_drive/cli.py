"""Public command line: no test-only switches."""

import argparse
import json
from pathlib import Path
import sys

from . import freeze
from .runner import run


def main(argv=None):
    parser = argparse.ArgumentParser(prog="b0_drive")
    commands = parser.add_subparsers(dest="command", required=True)
    frozen = commands.add_parser("freeze").add_subparsers(dest="operation", required=True)
    frozen.add_parser("create").add_argument("--out", required=True, type=Path)
    frozen.add_parser("verify").add_argument("--freeze", required=True, type=Path)
    execute = commands.add_parser("run")
    execute.add_argument("--mode", choices=("dev", "campaign"), required=True)
    for name in ("cases-root", "work-root"):
        execute.add_argument("--" + name, type=Path, required=True)
    execute.add_argument("--freeze", type=Path)
    execute.add_argument("--cases")
    execute.add_argument("--resume", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.command == "freeze":
            if args.operation == "create":
                freeze.create(args.out)
                result = {"status": "OK"}
            else:
                result = freeze.verify(args.freeze)
            print(json.dumps(result, ensure_ascii=False, sort_keys=True))
            return 0 if result["status"] == "OK" else 2
        result = run(args.mode, args.cases_root, args.work_root, args.freeze,
                     None if args.cases is None else args.cases.split(","), args.resume)
        print(json.dumps(result, ensure_ascii=False, sort_keys=True))
        return 2 if result["counts"]["failed"] or result["counts"]["needs_manual_cleanup"] or result["aggregate_status"] == "failed" else 0
    except (OSError, ValueError, TypeError, KeyError):
        print(json.dumps({"status": "ERROR", "code": "DRIVER_VALIDATION_OR_IO"}), file=sys.stderr)
        return 2
