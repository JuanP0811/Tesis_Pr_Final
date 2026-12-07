"""Interfaz de línea de comandos (sin acceso a red ni clúster)."""

import argparse
import sys

from .convert import ConversionError, convert_case


def main(argv=None):
    parser = argparse.ArgumentParser(prog="case_to_b0")
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser("convert")
    command.add_argument("--case-dir", required=True)
    command.add_argument("--out-root", required=True)
    command.add_argument("--purpose", required=True, choices=(
        "campaign_evaluation", "development_integration"))
    command.add_argument("--campaign-scope")
    command.add_argument("--authorization-basis", required=True)
    args = parser.parse_args(argv)
    try:
        result = convert_case(
            args.case_dir, args.out_root, args.purpose,
            args.authorization_basis, args.campaign_scope,
        )
    except (ConversionError, OSError, ValueError, TypeError, OverflowError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print(result)
    return 0
