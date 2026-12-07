"""CLI create-only; no relojes, red, clúster ni reintentos."""
import argparse
import json
from pathlib import Path
from . import MmError
from .diagnose_mm import diagnose_case_mm, canonical
from .agent_output import agent_output
from .freeze import snapshot, verify, write_new


def error_code(error):
    if isinstance(error, MmError):
        code = str(error)
        if code and all(c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_" for c in code):
            return code
        return "INPUT_INCONSISTENT"
    if isinstance(error, FileNotFoundError):
        return "INPUT_MISSING"
    if isinstance(error, FileExistsError):
        return "OUTPUT_EXISTS"
    if isinstance(error, OSError):
        return "IO_ERROR"
    return "INPUT_INCONSISTENT"


def freeze_args(parser):
    for flag in ("localization-freeze", "diag-freeze", "dtf-freeze", "run-dir"):
        parser.add_argument("--" + flag, required=True)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="b0_mm")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("diagnose", "batch"):
        cmd = commands.add_parser(name)
        for flag in ("run-dir", "cases-dir", "out-dir"):
            cmd.add_argument("--" + flag, required=True)
        if name == "diagnose":
            cmd.add_argument("--case-id", required=True)
        else:
            for flag in ("freeze", "localization-freeze", "diag-freeze", "dtf-freeze"):
                cmd.add_argument("--" + flag)
    freeze_cmd = commands.add_parser("freeze").add_subparsers(dest="freeze_command", required=True)
    for name in ("create", "verify"):
        cmd = freeze_cmd.add_parser(name)
        cmd.add_argument("--out" if name == "create" else "--freeze", required=True)
        freeze_args(cmd)
    args = parser.parse_args(argv)
    try:
        if args.command == "freeze" or (args.command == "batch" and args.freeze):
            if not all((args.localization_freeze, args.diag_freeze, args.dtf_freeze)):
                raise MmError("FREEZES_REQUIRED")
            actual = snapshot(args.run_dir, args.localization_freeze, args.diag_freeze, args.dtf_freeze)
            if args.command == "freeze" and args.freeze_command == "create":
                write_new(args.out, actual)
                print('{"status":"OK"}')
                return 0
            expected = json.loads(Path(args.freeze).read_text(encoding="utf-8"))
            result = verify(expected, actual)
            if result["status"] != "OK" or args.command == "freeze":
                print(canonical(result).decode("utf-8"), end="")
                return 0 if result["status"] == "OK" else 2
        out = Path(args.out_dir)
        if out.exists() or not out.parent.is_dir():
            raise MmError("OUTPUT_EXISTS_OR_PARENT_MISSING")
        if args.command == "diagnose":
            diagnosis = diagnose_case_mm(args.run_dir, args.cases_dir, args.case_id)
            result = agent_output(diagnosis)
            out.mkdir()
            write_new(out / (args.case_id + ".diagnosis.json"), diagnosis)
            write_new(out / (args.case_id + ".result_b0.json"), result)
        else:
            paths = sorted((Path(args.run_dir) / "predictions").glob("*.prediction.json"))
            out.mkdir()
            (out / "diagnoses").mkdir()
            (out / "results").mkdir()
            aggregate = {"diagnoses": [], "counts": {s: 0 for s in ("diagnosed", "localized_only", "abstained")}, "failed_cases": []}
            components = {}
            for path in paths:
                case_id = path.name.removesuffix(".prediction.json")
                try:
                    diagnosis = diagnose_case_mm(args.run_dir, args.cases_dir, case_id)
                    result = agent_output(diagnosis)
                    write_new(out / "diagnoses" / (case_id + ".diagnosis.json"), diagnosis)
                    write_new(out / "results" / (case_id + ".result_b0.json"), result)
                    aggregate["diagnoses"].append(diagnosis)
                    aggregate["counts"][diagnosis["status"]] += 1
                    components[case_id] = {"services": diagnosis["score_breakdown"], "trace_audit": diagnosis["trace_audit"]}
                except (OSError, ValueError, KeyError, TypeError, ArithmeticError, AttributeError) as error:
                    aggregate["failed_cases"].append({"case_id": case_id, "error": error_code(error)})
            write_new(out / "diagnoses_aggregate.json", aggregate)
            write_new(out / "mm_components.json", components)
            partial = bool(aggregate["failed_cases"])
            print(canonical({"counts": aggregate["counts"], "failed_cases": aggregate["failed_cases"],
                             "status": "PARTIAL" if partial else "OK"}).decode("utf-8"), end="")
            return 2 if partial else 0
        return 0
    except (OSError, ValueError, KeyError, TypeError, ArithmeticError, AttributeError) as error:
        print(canonical({"status": "ERROR", "error": error_code(error)}).decode("utf-8"), end="")
        return 2
