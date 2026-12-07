"""Campaña serial congelada. Sin acceso de red en selector ni preflight."""
import hashlib
import json
import os
from pathlib import Path
import tempfile

from .audit import prompt_hash
from .batch_budget import BatchBudget
from .batch_reporting import compliance_summary, ranking_metrics
from .persistence import WriteTracker, write_json_group
from .submission import prompt_hashes, prompt_directory
from .model_accounting import effective_models, model_summary

IDS = tuple(f'case-{i}' for i in range(2001, 2018))


def campaign_cases(dataset_label='online'):
    return [dict(case_dir=f'fixtures_reales/{name}', dataset_label=dataset_label) for name in IDS]


def validate_cases(cases, dataset_label='online'):
    from .experiments import ROOT, local_path
    if len(cases) != 17:
        raise ValueError('Campaña exige exactamente los 17 casos case-2001..case-2017; no case-dev')
    expected = [local_path(ROOT / 'fixtures_reales' / name) for name in IDS]
    if ([local_path(c['case_dir']) for c in cases] != expected
            or any(c['dataset_label'] != dataset_label for c in cases)):
        raise ValueError('Selector inválido: solo case-2001..case-2017 ordenados, sin case-dev, dataset online')


def validate_methods(methods):
    if list(methods) not in (['b1'], ['p1'], ['b1', 'p1']):
        raise ValueError('Campaña exige --methods b1, p1 o b1 p1 (sin duplicados)')


def validate_output(out, digest):
    """Rechazar mezclas antes de crear archivos, incluso sin estado de campaña."""
    from .experiments import local_path
    out = local_path(out)
    if not out.exists():
        return
    paths = [out / 'campaign_state.json', out / 'batch_summary.json', *out.rglob('*result.json')]
    for path in paths:
        path = local_path(path)
        if path.is_file():
            data = json.loads(path.read_text(encoding='utf-8'))
            previous = data.get('identity', data).get('config_hash')
            if previous is None and path.name != 'result.json' and path.name.endswith('.result.json'):
                continue  # Paquetes auxiliares antiguos sin identidad propia.
            if previous != digest:
                raise ValueError(f'Salida incompatible: config_hash distinto o ausente en {path}')


def hashes(prompts_dir=None):
    from .experiments import ROOT, role_prompt, SPECIALISTS
    return {'common': hashlib.sha256((prompt_directory(prompts_dir) / 'common.txt').read_bytes()).hexdigest(),
            **prompt_hashes(prompts_dir), **{r: hashlib.sha256(role_prompt(r, prompts_dir)).hexdigest() for r in ('b1', *SPECIALISTS, 'rca')}}


def classify(result):
    reasons = [r['reason'] for r in result['agent_runs'].values()]
    fatal = next((e.get('http_status') for e in result.get('llm_errors', [])
                  if e.get('http_status') in (400, 401, 403)), None)
    fatal = fatal or (result.get('http_status') if result.get('http_status') in (400, 401, 403) else None)
    infra = any(r['reason'] in ('llm_error', 'llm_timeout') and
                (r.get('http_status') is None or 500 <= r['http_status'] <= 599)
                for r in result['agent_runs'].values())
    failed = fatal or infra or any(r.startswith('llm_') for r in reasons)
    return fatal, infra, 'failed' if failed else ('forced' if any(r['forced'] for r in result['agent_runs'].values()) else 'completed')


def run_campaign(*, cases, repetitions, methods, config_path, out, client_factory=None,
                 provider='simulated', confirm_real=False, dry_run=False):
    from .experiments import (load_config, local_path, configured_source, execution_key,
                              run_case, select_client, findings_queue_summary)
    dataset_label = cases[0]['dataset_label'] if cases else 'online'
    from .experiments import execution_key
    execution_key(dataset_label, IDS[0], 'p1', 1)
    validate_cases(cases, dataset_label)
    validate_methods(methods)
    if list(repetitions) != [1, 2]:
        raise ValueError('Campaña exige --repetitions 1 2 --methods b1 p1')
    config, _, digest = load_config(config_path)
    validate_output(out, digest)
    client = select_client(config, provider, confirm_real, dry_run)
    plan = [(c, m, r) for r in repetitions for c in cases for m in methods]
    identity = dict(config_hash=digest, prompt_hashes=hashes(config.get('prompts_dir')), provider=provider, plan=plan)
    if dry_run:
        return dict(**identity, execution_count=len(plan), global_limits=config['batch_limits'])
    out = local_path(out)
    out.mkdir(parents=True, exist_ok=True)
    state_path = local_path(out / 'campaign_state.json')
    state = json.loads(state_path.read_text(encoding='utf-8')) if state_path.exists() else dict(identity=identity, attempts=[])
    # JSON convierte las tuplas del plan en listas.
    if prompt_hash(state['identity']) != prompt_hash(identity):
        raise ValueError('Salida de campaña incompatible: configuración, prompts, proveedor o plan cambiaron')
    attempts = state['attempts']
    totals = {k: sum(a['consumption'].get(k, 0) for a in attempts) for k in
              ('measured_tokens', 'reserved_tokens', 'unknown_tokens_estimate', 'llm_calls', 'retries', 'seconds')}
    aggregate = BatchBudget(config['batch_limits'], state.get('totals', totals))
    tracker = WriteTracker()
    stop = None
    statuses = []

    def read_complete(path, key):
        value = json.loads(path.read_text(encoding='utf-8'))
        if (value.get('complete') is not True or value.get('execution_id') != key
                or value.get('config_hash') != digest or value.get('provider') != provider
                or not value.get('prompt_hashes')
                or any(identity['prompt_hashes'].get(k) != v for k, v in value['prompt_hashes'].items())
                or any(not (path.parent / name).is_file() for name in
                       (key + '.result.json', key + '.evidence.json', key + '.audit.jsonl'))):
            raise ValueError('Intento persistido incompleto o incompatible: revisar salida de campaña')
        return value

    def save():
        latest = {a['execution_id']: a for a in attempts}
        by_method = {}
        for method in methods:
            slots = [a for a in latest.values() if a['method'] == method]
            measured = [a for a in attempts if a['method'] == method]
            counts = {s: sum(a['status'] == s for a in slots) for s in ('completed', 'forced', 'failed')}
            counts.update({k: sum(a['consumption'].get(k, 0) for a in measured)
                           for k in ('measured_tokens', 'input_tokens', 'output_tokens', 'seconds')})
            counts['termination_reasons'] = {r: sum(a['reason'] == r for a in slots) for r in sorted({a['reason'] for a in slots})}
            counts['attempt_termination_reasons'] = {r: sum(a['reason'] == r for a in measured)
                                                    for r in sorted({a['reason'] for a in measured})}
            counts.update(compliance_summary(slots, method))
            by_method[method] = counts
        total = aggregate.snapshot()
        for k in ('input_tokens', 'output_tokens'):
            total[k] = sum(a['consumption'].get(k, 0) for a in attempts)
        summary = dict(config_hash=digest, prompt_hashes=identity['prompt_hashes'], planned_executions=len(plan),
                       findings_queue=findings_queue_summary(attempts),
                       by_method=by_method, totals=total, **model_summary(attempts, config),
                       stop_reason=stop, attempts=attempts, statuses=statuses)
        state['totals'] = aggregate.snapshot()
        write_json_group([state_path], lambda: state, tracker)
        write_json_group([local_path(out / 'batch_summary.json')], lambda: summary, tracker)
        return summary

    try:
        for case, method, repetition in plan:
            source = configured_source(case['case_dir'], dataset_label, config)
            case_id = source.snapshot()['case_id']
            if (case_id != Path(case['case_dir']).name or case_id not in IDS
                    or getattr(source, 'original_case_id', case_id) != case_id):
                raise ValueError('Identidad del manifiesto fuera de campaña')
            key = execution_key(dataset_label, case_id, method, repetition)
            previous = [a for a in attempts if a['execution_id'] == key]
            for attempt in previous:
                read_complete(local_path(out / attempt['result_path']), key)
            if previous and (previous[-1]['fatal_http_status'] or not previous[-1]['retryable'] or len(previous) >= 2):
                statuses.append(dict(execution_id=key, status='skipped'))
                if previous[-1]['fatal_http_status']:
                    stop = f"HTTP {previous[-1]['fatal_http_status']}: corregir configuración/credencial antes de continuar"
                    break
                continue
            while len(previous) < 2:
                if aggregate.exhausted():
                    stop = aggregate.exhausted()
                    break
                number = len(previous) + 1
                attempt_out = local_path(out / 'attempts' / key / f'attempt-{number}')
                # Recuperación tras escribir result.json pero antes de guardar estado.
                recovered = attempt_out / key / 'result.json'
                if recovered.exists():
                    result = read_complete(recovered, key)
                    for k in aggregate.totals:
                        aggregate.totals[k] += result['consumption'].get(k, 0)
                else:
                    aggregate.begin()
                    try:
                        result = run_case(source=source, method=method, config_path=config_path,
                                          repetition=repetition, out=attempt_out, dataset_label=dataset_label,
                                          client_factory=client_factory, provider=provider, confirm_real=confirm_real,
                                          aggregate=aggregate, shared_client=client, stop_on_fatal=True)
                    finally:
                        aggregate.end()
                fatal, retryable, status = classify(result)
                reason = result['termination_reason']
                if status == 'failed':
                    reason = next((r['reason'] for r in result['agent_runs'].values()
                                   if r['reason'].startswith('llm_')), reason)
                item = dict(execution_id=key, method=method, repetition=repetition, attempt=number,
                             findings_queue=result.get('findings_queue', {}),
                            **ranking_metrics(result),
                             status=status, reason=reason, consumption=result['consumption'],
                             tokens_by_model=result.get('tokens_by_model', {config['model_id']: result['consumption']}),
                            retryable=bool(retryable and not fatal), fatal_http_status=fatal,
                            http_status=result.get('http_status'), error_class=result.get('error_class'),
                            result_path=str(recovered.relative_to(out)))
                attempts.append(item)
                previous.append(item)
                statuses.append(dict(execution_id=key, status=status, attempt=number))
                if fatal:
                    stop = f'HTTP {fatal}: corregir configuración/credencial; lote detenido'
                save()
                if fatal or not retryable:
                    break
            if stop:
                break
    except KeyboardInterrupt:
        stop = 'interrupted'
    except Exception:
        stop = 'campaign_execution_failed; revisar archivos locales'
        report = save()
        print(json.dumps({k: v for k, v in report.items() if k not in ('attempts', 'statuses')}, indent=2))
        raise
    save()
    return statuses


def preflight(*, config_path='config/campana_gemini.json', out='runs_online',
              methods=('b1', 'p1'), dataset_label='online', environ=None):
    from .experiments import load_config, local_path
    from .case_source import OnlineCaseSource
    checks = []
    def check(name, operation):
        try:
            detail = operation()
            checks.append(dict(check=name, status='PASS', detail=detail))
        except Exception:
            checks.append(dict(check=name, status='FAIL', detail='Comprobación local fallida'))
    def config_check():
        config, _, digest = load_config(config_path)
        return dict(config_hash=digest, prompt_hashes=hashes(config.get('prompts_dir')),
                    agent_models=effective_models(config))
    check('config', config_check)
    cases = campaign_cases(dataset_label)
    check('selector_sin_dev', lambda: validate_cases(cases, dataset_label))
    def selection():
        from .experiments import execution_key
        validate_methods(methods)
        execution_key(dataset_label, IDS[0], 'p1', 1)
        return dict(methods=list(methods), dataset_label=dataset_label)
    check('parametros', selection)
    check('salida_config_hash', lambda: validate_output(out, load_config(config_path)[2]))
    for case in cases:
        def load(case=case):
            source = OnlineCaseSource(local_path(case['case_dir']))
            if (source.snapshot()['case_id'] != Path(case['case_dir']).name
                    or source.original_case_id != Path(case['case_dir']).name):
                raise ValueError('Identidad incorrecta')
            return 'Manifiesto SHA256 y carga correctos'
        check(Path(case['case_dir']).name, load)
    env = os.environ if environ is None else environ
    length = len(env.get('GEMINI_API_KEY', ''))
    checks.append(dict(check='GEMINI_API_KEY', status='PASS' if length else 'FAIL',
                       detail=dict(present=bool(length), length=length)))
    def writable():
        directory = local_path(out)
        directory.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryFile(dir=directory) as handle:
            handle.write(b'preflight')
        return 'Salida escribible'
    check('salida_escribible', writable)
    directory = local_path(out)
    warning = directory.exists() and any(directory.iterdir())
    return dict(checks=checks, warning=f'{out} ya contiene resultados/archivos' if warning else None,
                passed=all(c['status'] == 'PASS' for c in checks))
