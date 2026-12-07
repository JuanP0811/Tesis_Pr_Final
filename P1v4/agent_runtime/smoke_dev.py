"""Humo serial de desarrollo; simulado por defecto, tabla sin herramientas."""
import argparse
from pathlib import Path
import re

from .experiments import ROOT, configured_source, load_config, local_path, run_case

DEV_CASES = ('case-dev0001', 'case-dev0002', 'case-dev0003')


def validate_dev_cases(cases):
    if not cases or any(not re.fullmatch(r'case-dev[0-9]{4}', name) for name in cases):
        raise ValueError('Solo se permiten casos case-devNNNN')
    if len(set(cases)) != len(cases):
        raise ValueError('Casos de desarrollo duplicados')
    return [local_path(ROOT / 'fixtures_reales' / name) for name in cases]


def format_table(results):
    lines = ['metodo | caso | termination_reason | candidatos | servicio/tipo/confianza | tokens | segundos | agentes P1 (tokens:razon [modelo])']
    for name, result in results:
        ranking = result['diagnosis']['ranking']
        candidates = '; '.join(f"{c['service']}/{c['failure_type']}/{c['confidence']}" for c in ranking) or '-'
        agents = '; '.join(f"{role}={run['budget']['subbudget']['used']['tokens']}:{run['reason']} [{result['agent_models'][role]}]"
                           for role, run in result['agent_runs'].items()) if result['method'] == 'p1' else '-'
        usage = result['consumption']
        lines.append(f"{result['method']} | {name} | {result['termination_reason']} | {len(ranking)} | "
                     f"{candidates} | {usage['measured_tokens']} | {usage['seconds']:.3f} | {agents}")
    return '\n'.join(lines)


def run_smoke(*, cases=DEV_CASES, provider='simulated', confirm_real=False,
              config_path='config/campana_gemini.json', out='runs_smoke2/',
              repetition=1, dataset_label='smoke', methods=('b1', 'p1')):
    if Path.cwd().resolve() != ROOT:
        raise ValueError('Ejecutar desde la raíz de agentes.')
    paths = validate_dev_cases(cases)
    from .campaign import validate_methods
    validate_methods(methods)
    if repetition != 1 or dataset_label != 'smoke':
        raise ValueError('Humo exige repetición 1 y --dataset-label smoke')
    if provider == 'http' and not confirm_real:
        raise ValueError('http exige --confirm-real')
    config, _, _ = load_config(config_path)
    # Validar todas las identidades antes de la primera ejecución/cliente HTTP.
    sources = [configured_source(path, dataset_label, config) for path in paths]
    if any(source.original_case_id != name for name, source in zip(cases, sources)):
        raise ValueError('Identidad del manifiesto fuera del caso de desarrollo seleccionado')
    results = []
    for name, source in zip(cases, sources):
        for method in methods:
            result = run_case(source=source, method=method, config_path=config_path,
                              repetition=repetition, dataset_label=dataset_label, out=out,
                              provider=provider, confirm_real=confirm_real)
            results.append((name, result))
    print(format_table(results))
    return results


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--provider', choices=('simulated', 'http'), default='simulated')
    parser.add_argument('--confirm-real', action='store_true')
    parser.add_argument('--cases', nargs='+', default=list(DEV_CASES))
    parser.add_argument('--config', dest='config_path', default='config/campana_gemini.json')
    parser.add_argument('--methods', choices=('b1', 'p1'), nargs='+', default=['b1', 'p1'])
    parser.add_argument('--repetition', type=int, default=1)
    parser.add_argument('--dataset-label', default='smoke')
    parser.add_argument('--out', default='runs_smoke2/')
    args = parser.parse_args(argv)
    try:
        run_smoke(**vars(args))
    except (ValueError, OSError) as error:
        print('Error: ' + str(error))
        return 2
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
