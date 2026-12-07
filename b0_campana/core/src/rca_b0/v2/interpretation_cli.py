"""Opt-in, separate interpretation entrypoint. Never runs the baseline or notebooks."""
import argparse
import json
from pathlib import Path
import sys

from ..errors import BundleError
from ..publishing import safe_read
from .interpretation_io import _neutral_path, enrich_publication
from .pilot_transport import read_json


def main(argv=None):
    parser = argparse.ArgumentParser(prog='python -m rca_b0.v2.interpretation_cli')
    parser.add_argument('--publication', required=True)
    parser.add_argument('--completion-sha256', required=True)
    parser.add_argument('--output-root', required=True)
    parser.add_argument('--interpretation-only', action='store_true', required=True)
    parser.add_argument('--fresh-read-permit')
    parser.add_argument('--fresh-correlation-read', action='store_true')
    args = parser.parse_args(argv)
    try:
        authorization = None
        if args.fresh_read_permit:
            authorization = read_json(safe_read(_neutral_path(Path(args.fresh_read_permit)), 1048576), 1048576)
        result = enrich_publication(args.publication, args.completion_sha256, args.output_root,
            interpretation_only=args.interpretation_only, fresh_authorization=authorization,
            allow_fresh_read=args.fresh_correlation_read)
    except (BundleError, PermissionError, ValueError, TypeError, KeyError) as exc:
        print(json.dumps(dict(status='TECHNICAL_FAILURE', code=exc.code if isinstance(exc, BundleError)
                             else type(exc).__name__, scoring_changed=False)), file=sys.stderr)
        return 2
    except (MemoryError, KeyboardInterrupt):
        print(json.dumps(dict(status='TECHNICAL_FAILURE', code='INTERPRETATION_RESOURCE_OR_CANCELLED')), file=sys.stderr)
        return 3
    except Exception as exc:
        print(json.dumps(dict(status='TECHNICAL_FAILURE', code='INTERPRETATION_INTERNAL_' + type(exc).__name__)), file=sys.stderr)
        return 3
    print(json.dumps(result, ensure_ascii=True, allow_nan=False))
    return 0


if __name__ == '__main__':
    sys.exit(main())
