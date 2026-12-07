"""Minimal, explicit JSON-only filesystem interface."""

import argparse
import hashlib
import json
from pathlib import Path
import sys

from . import CombineError, canonical_json
from .combine import build_prediction


def _load(path):
    data = path.read_bytes()
    return json.loads(data), hashlib.sha256(data).hexdigest()


def _aggregate(directory, expected):
    predictions = []
    seen = set()
    for path in sorted(directory.glob("*.prediction.json")):
        prediction, _ = _load(path)
        case = prediction["case_id"]
        if case in seen:
            raise CombineError("DUPLICATE_CASE_ID")
        seen.add(case)
        predictions.append(prediction)
    return {"predictions": sorted(predictions, key=lambda p: p["case_id"]),
            "missing_cases": sorted(expected - seen), "extra_cases": sorted(seen - expected)}


def main(argv=None):
    parser = argparse.ArgumentParser(prog="b0_combine")
    commands = parser.add_subparsers(dest="command", required=True)
    single = commands.add_parser("combine")
    single.add_argument("--pilot-dir", required=True, type=Path)
    single.add_argument("--k8s-json", required=True, type=Path)
    single.add_argument("--case-id", required=True)
    single.add_argument("--out", required=True, type=Path)
    aggregate = commands.add_parser("aggregate")
    aggregate.add_argument("--predictions-dir", required=True, type=Path)
    aggregate.add_argument("--expected-cases", required=True)
    aggregate.add_argument("--out", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        if args.out.exists():
            raise CombineError("OUTPUT_EXISTS")
        if not args.out.parent.is_dir():
            raise CombineError("OUTPUT_PARENT_MISSING")
        if args.command == "combine":
            ranking, ranking_hash = _load(args.pilot_dir / "ranking_decision_v2.json")
            k8s, k8s_hash = _load(args.k8s_json)
            result = build_prediction(args.case_id, ranking, k8s,
                                      {"ranking_decision_v2": ranking_hash, "k8s": k8s_hash})
        else:
            if not args.predictions_dir.is_dir():
                raise CombineError("PREDICTIONS_DIR_MISSING")
            expected = {case.strip() for case in args.expected_cases.split(",") if case.strip()}
            result = _aggregate(args.predictions_dir, expected)
        serialized = canonical_json(result).encode("utf-8")
        with args.out.open("xb") as output:
            output.write(serialized)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    return 0
