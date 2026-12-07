"""CLI local sin ejecución de B0, clúster ni acceso a red."""

import argparse
from collections import Counter
import json
from pathlib import Path
import sys

from . import DiagnoseError, __version__
from .diagnose import diagnose_case
from .freeze import (canonical_json, create_freeze, file_sha256, read_json,
                     verify_freeze, write_new)


def _error_code(exc):
    if isinstance(exc, DiagnoseError):
        return exc.code
    if isinstance(exc, FileNotFoundError):
        return "INPUT_MISSING"
    if isinstance(exc, (ValueError, KeyError, TypeError, AttributeError, IndexError, ArithmeticError)):
        return "INPUT_INVALID"
    return "IO_ERROR"


def _case(case_id, pilot_dir, k8s_json, prediction_json):
    paths = {
        "ranking_decision_v2": Path(pilot_dir) / "ranking_decision_v2.json",
        "heuristic_findings_v2": Path(pilot_dir) / "heuristic_findings_v2.json",
        "k8s": Path(k8s_json), "prediction": Path(prediction_json),
    }
    # Hash y parseo sobre los mismos bytes, incluso si el productor cambia un archivo.
    import hashlib
    documents, hashes = {}, {}
    for name, path in paths.items():
        raw = path.read_bytes()
        hashes[name] = hashlib.sha256(raw).hexdigest()
        documents[name] = json.loads(raw.decode("utf-8"), parse_constant=_reject_constant)
    return diagnose_case(case_id, documents["ranking_decision_v2"],
                         documents["heuristic_findings_v2"], documents["k8s"],
                         documents["prediction"], hashes)


def _reject_constant(_):
    raise ValueError("non-finite JSON")


def _batch(args):
    if args.freeze and not args.localization_freeze:
        raise DiagnoseError("LOCALIZATION_FREEZE_REQUIRED")
    verification = None
    if args.freeze:
        verification = verify_freeze(args.freeze, args.localization_freeze, args.run_dir)
        if verification["status"] != "OK":
            print(canonical_json(verification), end="")
            return 2
    out = Path(args.out_dir)
    if out.exists() or not out.parent.is_dir():
        raise DiagnoseError("OUTPUT_EXISTS_OR_PARENT_MISSING")
    run = Path(args.run_dir)
    if not (run / "predictions").is_dir():
        raise DiagnoseError("INPUT_MISSING")
    cases = sorted((run / "predictions").glob("*.prediction.json"))
    # Los identificadores fallidos también aparecen en el agregado: validarlos
    # antes de crear el destino evita filtrar contenido prohibido por esa vía.
    canonical_json({"case_ids": [path.name.removesuffix(".prediction.json") for path in cases]})
    out.mkdir()
    diagnoses_dir = out / "diagnoses"
    diagnoses_dir.mkdir()
    diagnoses, failures = [], []
    for prediction_path in cases:
        case_id = prediction_path.name.removesuffix(".prediction.json")
        try:
            diagnosis = _case(case_id, run / "pilot" / case_id,
                              run / "k8s" / (case_id + ".json"), prediction_path)
            write_new(diagnoses_dir / (case_id + ".diagnosis.json"), diagnosis)
            diagnoses.append(diagnosis)
        except (DiagnoseError, OSError, ValueError, KeyError, TypeError,
                AttributeError, IndexError, ArithmeticError) as exc:
            failures.append({"case_id": case_id, "error_code": _error_code(exc)})
    counts = Counter(d["status"] for d in diagnoses)
    aggregate = {
        "diagnosis_version": __version__, "diagnoses": diagnoses,
        "counts": {status: counts[status] for status in ("diagnosed", "localized_only", "abstained")},
        "failed_cases": failures,
        "freeze": ({"status": "OK", "sha256": file_sha256(args.freeze)} if verification else None),
    }
    write_new(out / "diagnoses_aggregate.json", aggregate)
    print(canonical_json({"status": "OK", "counts": aggregate["counts"],
                          "failed_cases": failures}), end="")
    return 0


def _parser():
    parser = argparse.ArgumentParser(prog="b0_diagnose")
    commands = parser.add_subparsers(dest="command", required=True)
    diagnose = commands.add_parser("diagnose")
    for name in ("pilot-dir", "k8s-json", "prediction-json", "case-id", "out"):
        diagnose.add_argument("--" + name, required=True)
    batch = commands.add_parser("batch")
    batch.add_argument("--run-dir", required=True)
    batch.add_argument("--out-dir", required=True)
    batch.add_argument("--freeze")
    batch.add_argument("--localization-freeze")
    freeze = commands.add_parser("freeze")
    actions = freeze.add_subparsers(dest="freeze_action", required=True)
    create = actions.add_parser("create")
    create.add_argument("--out", required=True)
    create.add_argument("--localization-freeze", required=True)
    create.add_argument("--run-dir")
    verify = actions.add_parser("verify")
    verify.add_argument("--freeze", required=True)
    verify.add_argument("--localization-freeze")
    verify.add_argument("--run-dir")
    return parser


def main(argv=None):
    args = _parser().parse_args(argv)
    try:
        if args.command == "diagnose":
            out = Path(args.out)
            if out.exists() or not out.parent.is_dir():
                raise DiagnoseError("OUTPUT_EXISTS_OR_PARENT_MISSING")
            diagnosis = _case(args.case_id, args.pilot_dir, args.k8s_json, args.prediction_json)
            write_new(out, diagnosis)
            return 0
        if args.command == "batch":
            return _batch(args)
        if args.freeze_action == "create":
            create_freeze(args.out, args.localization_freeze, args.run_dir)
            print(canonical_json({"status": "OK"}), end="")
            return 0
        result = verify_freeze(args.freeze, args.localization_freeze, args.run_dir)
        print(canonical_json(result), end="")
        return 0 if result["status"] == "OK" else 2
    except (DiagnoseError, OSError, ValueError, KeyError, TypeError,
            AttributeError, IndexError, ArithmeticError) as exc:
        print(canonical_json({"error_code": _error_code(exc)}), end="", file=sys.stderr)
        return 2
