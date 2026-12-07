"""Command-line interface for the isolated RCAEval converter."""

import argparse
import sys

from .builder import build_case


def main(argv=None):
    parser = argparse.ArgumentParser(description="Convert a raw RCAEval case.")
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("build", help="Create an exporter-format case folder")
    build.add_argument("--case-dir", required=True)
    build.add_argument("--case-id", required=True)
    build.add_argument("--out-dir", required=True)
    args = parser.parse_args(argv)
    try:
        build_case(args.case_dir, args.out_dir, args.case_id)
    except Exception as exc:
        print(f"rcaeval_to_case: {exc}", file=sys.stderr)
        return 1
    return 0
