"""Offline inspect/extract plus the P7.3 synthetic-only pipeline launcher."""
import argparse
import json
import sys

from .errors import BundleError
from .ingestion import inspect_bundle


def main(argv=None):
    parser = argparse.ArgumentParser(prog="rca-b0")
    sub = parser.add_subparsers(dest="operation", required=True)
    inspect = sub.add_parser("inspect")
    inspect.add_argument("--input-root", required=True)
    inspect.add_argument("--manifest", default="run_manifest.json")
    extract = sub.add_parser("extract", help="Factual statistics only; no diagnosis")
    extract.add_argument("--input-root", required=True)
    extract.add_argument("--manifest", default="run_manifest.json")
    extract.add_argument("--output-root", required=True)
    extract.add_argument("--batch-rows", type=int, default=16384)
    extract.add_argument("--trace-role-column")
    extract.add_argument("--trace-protocol", choices=["grpc"])
    extract.add_argument("--duration-unit-column")
    extract.add_argument("--log-severity-column")
    extract.add_argument("--log-event-id-column")
    run = sub.add_parser("run", help="Complete pipeline for authorized synthetic fixtures only")
    run.add_argument("--input-root", required=True)
    run.add_argument("--manifest", default="run_manifest.json")
    run.add_argument("--configuration-root", required=True, help="Explicit root with pinned configuration_manifest.json")
    run.add_argument("--output-root", required=True)
    run.add_argument("--synthetic-only", action="store_true", required=True)
    args = parser.parse_args(argv)
    try:
        if args.operation == "inspect":
            result = inspect_bundle(args.input_root, args.manifest)
        elif args.operation == "run":
            from .launcher import run_pipeline
            result = run_pipeline(args.input_root, args.configuration_root, args.output_root,
                                  synthetic_only=args.synthetic_only, manifest_name=args.manifest)
        else:
            from .extraction import extract_bundle, write_extraction
            from .models import ExtractionConfig, LogProfile, TraceProfile
            config = ExtractionConfig(batch_rows=args.batch_rows,
                logs=LogProfile(args.log_severity_column, args.log_event_id_column),
                traces=TraceProfile(args.trace_role_column, args.trace_protocol, args.duration_unit_column))
            analytical, audit = extract_bundle(args.input_root, args.manifest, config)
            result = write_extraction(args.output_root, args.input_root, analytical, audit)
    except BundleError as exc:
        print(json.dumps({"status": "FAILED", "code": exc.code}), file=sys.stderr)
        if args.operation == "run" and exc.code in {"PIPELINE_TIME_LIMIT", "PIPELINE_CANCELLED", "DECODED_TABLE_LIMIT", "ROW_LIMIT", "INPUT_LIMIT", "OUTPUT_BYTE_LIMIT", "OUTPUT_ARTIFACT_LIMIT", "COOPERATIVE_TIME_LIMIT"}:
            return 3
        return 2
    except MemoryError:
        print(json.dumps({"status": "FAILED", "code": "PIPELINE_MEMORY_ERROR" if args.operation == "run" else "EXTRACTION_MEMORY_ERROR" if args.operation == "extract" else "INSPECTION_MEMORY_ERROR"}), file=sys.stderr)
        return 3
    except KeyboardInterrupt:
        if args.operation != "run":
            raise
        print(json.dumps({"status": "FAILED", "code": "PIPELINE_CANCELLED"}), file=sys.stderr)
        return 3
    except Exception:
        print(json.dumps({"status": "FAILED", "code": "PIPELINE_INTERNAL_ERROR" if args.operation == "run" else "EXTRACTION_INTERNAL_ERROR" if args.operation == "extract" else "INSPECTION_INTERNAL_ERROR"}), file=sys.stderr)
        return 3
    print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
    return 0
