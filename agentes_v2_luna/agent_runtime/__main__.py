"""CLI local con proveedor simulado por defecto y HTTP explícitamente confirmado."""

import argparse
import json

from .experiments import local_path, run_batch, run_case, SUMMARY_FIELDS
from .persistence import LocalWriteError
from .provider import ProviderError


def main(argv=None):
    parser = argparse.ArgumentParser(description="B1/P1: proveedor simulado o HTTP confirmado")
    commands = parser.add_subparsers(dest="command", required=True)
    preflight = commands.add_parser('preflight_campana')
    preflight.add_argument('--config', default='config/campana_gemini.json')
    preflight.add_argument('--out', default='runs_online')
    preflight.add_argument('--methods', choices=('b1', 'p1'), nargs='+', default=['b1', 'p1'])
    preflight.add_argument('--dataset-label', default='online')
    case = commands.add_parser("run_case")
    case.add_argument("--case-dir", required=True)
    case.add_argument("--method", choices=("b1", "p1"), required=True)
    case.add_argument("--config", required=True)
    case.add_argument("--repetition", type=int, required=True)
    case.add_argument("--out", required=True)
    case.add_argument("--dataset-label", default="online")
    batch = commands.add_parser("run_batch")
    batch.add_argument("--cases", help="JSON: lista de {case_dir,dataset_label}")
    batch.add_argument('--campaign-online', action='store_true', help='Selector congelado de los 17 casos reales')
    batch.add_argument('--dataset-label', default='online')
    batch.add_argument("--repetitions", type=int, nargs="+", required=True)
    batch.add_argument("--methods", choices=("b1", "p1"), nargs="+", default=["b1", "p1"])
    batch.add_argument("--seed", type=int, default=0, help='Solo orden aleatorio del lote genérico; no parámetro LLM')
    batch.add_argument("--config", default='config/campana_gemini.json')
    batch.add_argument("--out", default='runs_online/')
    for command in (case, batch):
        command.add_argument("--provider", choices=("simulated", "http"), default="simulated")
        command.add_argument("--confirm-real", action="store_true")
        command.add_argument("--dry-run", action="store_true")
    batch.add_argument("--max-total-tokens", type=int)
    batch.add_argument("--max-total-llm-calls", type=int)
    batch.add_argument("--max-total-seconds", type=float)
    args = parser.parse_args(argv)
    try:
        return execute(args)
    except (ValueError, ProviderError) as error:
        print("Error: " + str(error))
        return 2
    except LocalWriteError as error:
        print('Error: ' + str(error))
        return 2
    except OSError:
        print("Error: no se pudo leer o escribir un archivo local")
        return 2


def execute(args):
    if args.command == 'preflight_campana':
        from .campaign import preflight
        report = preflight(config_path=args.config, out=args.out, methods=args.methods, dataset_label=args.dataset_label)
        for item in report['checks']:
            print(item['status'] + ' ' + item['check'] + ': ' + json.dumps(item['detail'], ensure_ascii=False))
        if report['warning']:
            print('AVISO: ' + report['warning'])
        return 0 if report['passed'] else 1
    options = dict(provider=args.provider, confirm_real=args.confirm_real, dry_run=args.dry_run)
    if args.command == "run_case":
        result = run_case(case_dir=args.case_dir, method=args.method, config_path=args.config,
                          repetition=args.repetition, out=args.out, dataset_label=args.dataset_label, **options)
        if args.dry_run:
            print(json.dumps(result, indent=2))
            return 0
        print(json.dumps({"execution_id": result["execution_id"], "termination_reason": result["termination_reason"],
                          "consumption": result["consumption"], "package_validation": result["package_validation"],
                          "provider": result["provider"], "returned_models": result["returned_models"],
                          "effective_parameters": result["effective_parameters"],
                          "total_latency_seconds": result["total_latency_seconds"],
                          **{name: result[name] for name in SUMMARY_FIELDS}}))
        return 0
    if args.campaign_online:
        from .campaign import campaign_cases
        cases = json.loads(local_path(args.cases).read_text(encoding='utf-8')) if args.cases else campaign_cases(args.dataset_label)
    else:
        if not args.cases:
            raise ValueError('run_batch requiere --cases o --campaign-online')
        cases = json.loads(local_path(args.cases).read_text(encoding='utf-8'))
    statuses = run_batch(cases=cases, repetitions=args.repetitions, methods=args.methods,
                         seed=args.seed, config_path=args.config, out=args.out,
                         max_total_tokens=args.max_total_tokens, max_total_llm_calls=args.max_total_llm_calls,
                          max_total_seconds=args.max_total_seconds, campaign=args.campaign_online, **options)
    if args.dry_run:
        print(json.dumps(statuses, indent=2))
        return 0
    summary = json.loads(local_path(local_path(args.out) / "batch_summary.json").read_text(encoding="utf-8"))
    print(json.dumps({k: v for k, v in summary.items() if k not in ("statuses", "accounted_results", "attempts")}, indent=2))
    if summary["stop_reason"]:
        return 3
    if args.campaign_online:
        return int(any(v['failed'] for v in summary['by_method'].values()))
    return int(any(item["status"] == "failed" for item in statuses))


if __name__ == "__main__":
    raise SystemExit(main())
