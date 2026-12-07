"""Local create-only command line interface."""

import argparse
from collections import Counter
from pathlib import Path
import sys

from . import DtfError, __version__
from .diagnose_dtf import _diagnose_with_components, diagnose_case_dtf, validate_case_id
from .freeze import (canonical_json, check_output, create_freeze, file_sha256,
                     verify_freeze, write_new)
from .profile import DTF_PROFILE


def error_code(exc):
    if isinstance(exc, DtfError):
        return exc.code
    # Sibling exceptions expose only a stable code, never a free-form message.
    if getattr(exc, "code", None) in ("INPUT_INCONSISTENT",):
        return exc.code
    if isinstance(exc, FileNotFoundError):
        return "INPUT_MISSING"
    if isinstance(exc, OSError):
        return "IO_ERROR"
    return "INPUT_INVALID"


def batch(args):
    verification = None
    if args.freeze:
        if not args.localization_freeze or not args.diag_freeze:
            raise DtfError("FREEZE_ARGUMENTS_REQUIRED")
        verification = verify_freeze(args.freeze, args.localization_freeze, args.diag_freeze, args.run_dir)
        if verification["status"] != "OK":
            print(canonical_json(verification), end="")
            return 2
    out, run = Path(args.out_dir), Path(args.run_dir)
    check_output(out)
    if not (run / "predictions").is_dir():
        raise DtfError("INPUT_MISSING")
    cases = [p.name.removesuffix(".prediction.json")
             for p in sorted((run / "predictions").glob("*.prediction.json"))]
    for case in cases:
        validate_case_id(case)
    out.mkdir()
    (out / "diagnoses").mkdir()
    diagnoses, failures, components = [], [], {}
    for case in cases:
        try:
            diagnosis, detail = _diagnose_with_components(run, case)
            write_new(out / "diagnoses" / (case + ".diagnosis.json"), diagnosis)
            diagnoses.append(diagnosis)
            components[case] = detail
        except Exception as exc:
            failures.append({"case_id": case, "error_code": error_code(exc)})
    counts = Counter(d["status"] for d in diagnoses)
    aggregate = {
        "dtf_version": __version__, "diagnoses": diagnoses,
        "counts": {s: counts[s] for s in ("diagnosed", "localized_only", "abstained")},
        "failed_cases": failures,
        "freeze": {"status": "OK", "sha256": file_sha256(args.freeze)} if verification else None,
    }
    write_new(out / "diagnoses_aggregate.json", aggregate)
    write_new(out / "dtf_components.json", {"cases": components, "failed_cases": failures,
                                          "weights": DTF_PROFILE["weights"]})
    print(canonical_json({"status": "OK", "counts": aggregate["counts"], "failed_cases": failures}), end="")
    return 0


def parser():
    result = argparse.ArgumentParser(prog="b0_dtf")
    commands = result.add_subparsers(dest="command", required=True)
    diagnose = commands.add_parser("diagnose")
    for name in ("run-dir", "case-id", "out"):
        diagnose.add_argument("--" + name, required=True)
    many = commands.add_parser("batch")
    for name in ("run-dir", "out-dir"):
        many.add_argument("--" + name, required=True)
    for name in ("freeze", "localization-freeze", "diag-freeze"):
        many.add_argument("--" + name)
    freeze = commands.add_parser("freeze")
    actions = freeze.add_subparsers(dest="action", required=True)
    for action, target in (("create", "out"), ("verify", "freeze")):
        command = actions.add_parser(action)
        for name in (target, "localization-freeze", "diag-freeze", "run-dir"):
            command.add_argument("--" + name, required=True)
    return result


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        if args.command == "diagnose":
            check_output(args.out)
            write_new(args.out, diagnose_case_dtf(args.run_dir, args.case_id))
            return 0
        if args.command == "batch":
            return batch(args)
        if args.action == "create":
            create_freeze(args.out, args.localization_freeze, args.diag_freeze, args.run_dir)
            print(canonical_json({"status": "OK"}), end="")
            return 0
        result = verify_freeze(args.freeze, args.localization_freeze, args.diag_freeze, args.run_dir)
        print(canonical_json(result), end="")
        return 0 if result["status"] == "OK" else 2
    except Exception as exc:
        print(canonical_json({"error_code": error_code(exc)}), end="", file=sys.stderr)
        return 2
