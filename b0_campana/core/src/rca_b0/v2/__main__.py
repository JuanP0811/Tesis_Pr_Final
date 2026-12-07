"""Separate v2 Metrics CLI; no flags enabling real analysis."""
import argparse
import json
import sys

from ..errors import BundleError
from .launcher import run_pipeline_v2


def main(argv=None):
    parser = argparse.ArgumentParser(prog='python -m rca_b0.v2')
    sub = parser.add_subparsers(dest='operation',required=True)
    run = sub.add_parser('run')
    for name in ('input-root','configuration-root','output-root'):
        run.add_argument('--'+name,required=True)
    run.add_argument('--synthetic-only',action='store_true',required=True)
    args = parser.parse_args(argv)
    try:
        receipt = run_pipeline_v2(args.input_root,args.configuration_root,args.output_root,synthetic_only=args.synthetic_only)
    except BundleError as exc:
        print(json.dumps(dict(status='FAILED',code=exc.code)),file=sys.stderr)
        return 2
    except (MemoryError,KeyboardInterrupt):
        print(json.dumps(dict(status='FAILED',code='V2_RESOURCE_OR_CANCELLED')),file=sys.stderr)
        return 3
    except Exception:
        print(json.dumps(dict(status='FAILED',code='V2_INTERNAL_ERROR')),file=sys.stderr)
        return 3
    print(json.dumps(receipt,ensure_ascii=False,allow_nan=False))
    return 0


if __name__=='__main__':
    sys.exit(main())
