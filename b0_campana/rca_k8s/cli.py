"""Exclusive-create JSON output for the evaluate command."""

import argparse
import json
from pathlib import Path
import sys

from .loader import CaseFormatError
from .rules import evaluate_case


def main(argv=None):
    parser = argparse.ArgumentParser(prog="rca_k8s", allow_abbrev=False)
    commands = parser.add_subparsers(dest="command", required=True)
    evaluate = commands.add_parser("evaluate", allow_abbrev=False)
    evaluate.add_argument("--case-dir", required=True)
    evaluate.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    output = Path(args.out)
    if output.exists():
        print("OUTPUT_EXISTS", file=sys.stderr)
        return 2
    if not output.parent.is_dir():
        print("OUTPUT_PARENT_MISSING", file=sys.stderr)
        return 2
    try:
        text = json.dumps(evaluate_case(args.case_dir), sort_keys=True, indent=2,
                          ensure_ascii=False, allow_nan=False) + "\n"
        with output.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
    except FileExistsError:
        print("OUTPUT_EXISTS", file=sys.stderr)
        return 2
    except (CaseFormatError, OSError, ValueError) as exc:
        print(exc.code if isinstance(exc, CaseFormatError) else "OUTPUT_OR_ENCODING_ERROR", file=sys.stderr)
        return 2
    return 0
