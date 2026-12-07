"""B1/P1 en serie, configuración común y persistencia local reanudable."""

from dataclasses import asdict
from copy import copy, deepcopy
import hashlib
import json
import math
from pathlib import Path
import random
import re
import uuid

from .audit import canonical, clean, JsonlLogger, prompt_hash
from .batch_budget import BatchBudget
from .budget import AgentBudget, BudgetLimits, CaseBudget
from .case_source import OnlineCaseSource
from .diagnosis import DiagnosisPolicy, parse_json
from .llm import FakeLLM, LLMResponse, Message, TokenUsage, ToolCall, ToolSpec
from .online_tools import OnlineToolBackend
from .runtime import Agent
from .provider import HTTPProviderClient, validate_preserved_fields
from .tools import Evidence, ToolBackend, ToolResult
from .submission import DEFAULTS, settings, prompt_hashes, prompt_directory
from .persistence import WriteTracker, write_json_group, LocalWriteError
from .model_accounting import effective_models, validate_pricing, model_summary

ROOT = Path(__file__).resolve().parent.parent
SPECIALISTS = ("metrics", "logs", "traces", "k8s")
SUMMARY_FIELDS = ('submission_attempts', 'ignored_fields', 'write_retries',
                  'tokens_investigation', 'tokens_delivery', 'tool_usage', 'timeout_floor_applications',
                  'timeout_cap_applications', 'llm_errors', 'http_status', 'error_class')


def delivery_summary(items):
    result = dict(submission_attempts=[], ignored_fields=[], write_retries=0,
                  tokens_investigation=0, tokens_delivery=0, tool_usage={}, timeout_floor_applications=0,
                   timeout_cap_applications=0, llm_errors=[], http_status=None, error_class=None)
    for item in items:
        for key in ('submission_attempts', 'ignored_fields', 'llm_errors'):
            result[key].extend(item.get(key, []))
        for key in ('write_retries', 'tokens_investigation', 'tokens_delivery', 'timeout_floor_applications',
                    'timeout_cap_applications'):
            result[key] += item.get(key, 0)
        for name, count in item.get('tool_usage', {}).items():
            result['tool_usage'][name] = result['tool_usage'].get(name, 0) + count
    result['ignored_fields'] = sorted(set(result['ignored_fields']))
    if result['llm_errors']:
        result.update(result['llm_errors'][-1])
    return result


def local_path(path):
    path = Path(path).resolve()
    if not path.is_relative_to(ROOT):
        raise ValueError("Ruta fuera de agentes")
    return path


def merge_config(base, overrides):
    merged = deepcopy(base)
    for key, value in overrides.items():
        merged[key] = (merge_config(merged[key], value) if isinstance(value, dict)
                       and isinstance(merged.get(key), dict) else deepcopy(value))
    return merged


def load_config(path, _seen=()):
    path = local_path(path)
    if path in _seen:
        raise ValueError("Ciclo de configuración extends")
    raw = path.read_bytes()
    config = parse_json(raw.decode("utf-8"))
    remove = config.pop("parameters_remove", []) if isinstance(config, dict) else []
    if (not isinstance(remove, list) or any(not isinstance(key, str) for key in remove)
            or len(remove) != len(set(remove))):
        raise ValueError("parameters_remove debe ser una lista de nombres únicos")
    parent_hash = ""
    if isinstance(config, dict) and "extends" in config:
        parent, _, parent_hash = load_config(path.parent / config["extends"], (*_seen, path))
        # Fusión recursiva, también para agent_models. Las listas se sustituyen.
        config = merge_config(parent, {k: v for k, v in config.items() if k != "extends"})
    if remove:
        parameters = config.get("parameters")
        if not isinstance(parameters, dict):
            raise ValueError("parameters_remove requiere parameters como objeto")
        missing = set(remove) - set(parameters)
        if missing:
            raise ValueError("parameters_remove: parámetros inexistentes: " + ", ".join(sorted(missing)))
        for key in remove:
            del parameters[key]
    if isinstance(config, dict) and (not isinstance(config.get("model_id"), str) or not config["model_id"].strip()):
        raise ValueError("Modelo no definido: model_id es obligatorio")
    required = {"model_id", "parameters", "budget", "fractions", "diagnosis_policy",
                "max_result_chars", "provider_policy", "findings_limits", "inference_level"}
    if (not isinstance(config, dict) or not required.issubset(config)
            or set(config) - required - {"http", "batch_limits", "offline_source", "pricing", "agent_models", "allowed_models", "findings_policy", "prompts_dir"} - set(DEFAULTS)):
        raise ValueError("Campos de configuración inválidos")
    if 'prompts_dir' in config:
        if config['prompts_dir'] is None:
            raise ValueError('Configuración prompts_dir: se requiere una cadena de ruta relativa')
        prompt_directory(config['prompts_dir'])
    if 'findings_policy' in config:
        findings_policy = config['findings_policy']
        if (not isinstance(findings_policy, dict)
                or set(findings_policy) - {'omit_raw_evidence_for_clean_specialists'}
                or type(findings_policy.get('omit_raw_evidence_for_clean_specialists', False)) is not bool):
            raise ValueError('findings_policy requiere omit_raw_evidence_for_clean_specialists booleano')
        config['findings_policy'] = {'omit_raw_evidence_for_clean_specialists':
                                     findings_policy.get('omit_raw_evidence_for_clean_specialists', False)}
    config.update(settings({key: config[key] for key in DEFAULTS if key in config}))
    models = effective_models(config)
    for allowed_models in (config.get('allowed_models'), config['provider_policy'].get('allowed_models')):
        if allowed_models is not None:
            if (not isinstance(allowed_models, list) or any(not isinstance(m, str) or not m.strip() for m in allowed_models)
                    or set(models.values()) - set(allowed_models)):
                raise ValueError('allowed_models: modelo no permitido o lista inválida')
    BudgetLimits(**config["budget"])
    fractions = config["fractions"]
    if (set(fractions) != {*SPECIALISTS, "rca"} or any(type(x) not in (int, float)
            or not math.isfinite(x) or not 0 <= x <= 1 for x in fractions.values())
            or math.fsum(fractions.values()) > 1):
        raise ValueError("Fracciones inválidas: suma <= 1")
    if not isinstance(config["model_id"], str) or not config["model_id"].strip() or not isinstance(config["parameters"], dict):
        raise ValueError("Modelo o parámetros inválidos")
    if "http" in config and not isinstance(config["http"], dict):
        raise ValueError("Configuración http inválida")
    allowed = config.get("http", {}).get("allowed_parameters", ["temperature", "top_p", "seed", "chat_template_kwargs", "parallel_tool_calls", "tool_choice"])
    if not isinstance(allowed, list) or any(not isinstance(x, str) for x in allowed):
        raise ValueError("Lista de parámetros permitidos inválida")
    if set(config["parameters"]) - set(allowed):
        raise ValueError("Parámetros de generación no permitidos")
    policy_raw = local_path(path.parent / config["diagnosis_policy"]).read_bytes()
    policy_data = parse_json(policy_raw.decode("utf-8"))
    if set(policy_data) != {"allowed_services", "allowed_failure_types"}:
        raise ValueError("Política inválida")
    if any(not isinstance(v, list) for v in policy_data.values()):
        raise ValueError("La política requiere listas JSON")
    policy = DiagnosisPolicy(**{k: tuple(v) for k, v in policy_data.items()})
    if any(not values or len(values) != len(set(values)) for values in
           (policy.allowed_services, policy.allowed_failure_types)):
        raise ValueError("Listas cerradas vacías o duplicadas")
    limits = config["findings_limits"]
    if set(limits) != {"observations", "suspects", "missing_signals", "evidence_ids", "text_chars"} or any(type(v) is not int or v < 1 for v in limits.values()):
        raise ValueError("Máximos de hallazgos inválidos")
    if type(config["max_result_chars"]) is not int or config["max_result_chars"] < 1600:
        raise ValueError("max_result_chars inválido")
    if config["inference_level"] not in ("direct", "inferred"):
        raise ValueError("inference_level inválido")
    provider = config["provider_policy"]
    if (set(provider) - {'allowed_models'} != {"max_retries", "retry_base_seconds", "retry_cap_seconds", "failed_request_tokens_policy"}
            or type(provider["max_retries"]) is not int or provider["max_retries"] < 0
            or any(type(provider[k]) not in (int, float) or not math.isfinite(provider[k]) or provider[k] < 0
                   for k in ("retry_base_seconds", "retry_cap_seconds"))
            or provider["failed_request_tokens_policy"] not in ("zero", "input_estimate", "all")):
        raise ValueError("Política de proveedor inválida")
    config["diagnosis_policy"] = str(local_path(path.parent / config["diagnosis_policy"]))
    if "http" in config:
        http = config["http"]
        if (not isinstance(http, dict) or set(http) - {"preserve_tool_call_fields"} != {"endpoint", "key_env", "output_limit_parameter", "allowed_parameters"}
                or not isinstance(http["allowed_parameters"], list)
                or any(not isinstance(x, str) for x in http["allowed_parameters"])
                or not isinstance(http["key_env"], str) or not http["key_env"].strip()):
            raise ValueError("Configuración http inválida; solo se admite el nombre key_env, nunca una clave")
        names = http.get("preserve_tool_call_fields", [])
        if not isinstance(names, list):
            raise ValueError("preserve_tool_call_fields requiere una lista")
        validate_preserved_fields(names)
    if "batch_limits" in config:
        BatchBudget(config["batch_limits"])
    if "pricing" in config:
        validate_pricing(config['pricing'])
    digest = hashlib.sha256(raw + b"\0" + policy_raw + parent_hash.encode()
                            + canonical({key: config[key] for key in DEFAULTS}).encode()
                            + canonical(config["parameters"]).encode()
                            + (canonical(models).encode() if 'agent_models' in config else b'')
                            + (canonical(config['findings_policy']).encode() if 'findings_policy' in config else b'')
                            + (canonical(config['prompts_dir']).encode() if 'prompts_dir' in config else b'')).hexdigest()
    return config, policy, digest


def configured_source(case_dir, dataset_label, config):
    if "offline_source" in config:
        from .offline_source import OfflineParquetSource
        options = config["offline_source"]
        if options.get("dataset_label") != dataset_label:
            raise ValueError("dataset_label obligatorio y coincidente con offline_source")
        return OfflineParquetSource(local_path(case_dir), config=options)
    return OnlineCaseSource(local_path(case_dir), dataset=dataset_label)


def select_client(config, provider, confirm_real, dry_run, shared_client=None):
    if provider not in ("simulated", "http"):
        raise ValueError("Proveedor inválido")
    if provider == "http":
        if not confirm_real and not dry_run:
            raise ValueError("http exige --confirm-real (o --dry-run sin peticiones)")
        if "http" not in config:
            raise ValueError("Falta configuración http")
        if not dry_run:
            return shared_client or HTTPProviderClient(model=config["model_id"],
                **config["http"], **{k: v for k, v in config["provider_policy"].items() if k != 'allowed_models'})
    return None


def execution_plan(cases, repetitions, methods, seed, config, provider):
    plan = [(case, method, repetition) for case in cases for method in methods for repetition in repetitions]
    random.Random(seed).shuffle(plan)
    entries = []
    for case, method, repetition in plan:
        snapshot = configured_source(case["case_dir"], case["dataset_label"], config).snapshot()
        key = execution_key(case["dataset_label"], snapshot["case_id"], method, repetition)
        entries.append({"execution_id": key, "case": case, "method": method, "repetition": repetition})
    n = len(plan)
    return {"provider": provider, "seed": seed, "executions": entries, "execution_count": n,
            "per_case_limits": config["budget"], "fractions": config["fractions"],
            "theoretical_max_tokens": n * config["budget"]["tokens"],
            "theoretical_max_llm_calls": n * config["budget"]["llm_calls"],
            "theoretical_max_http_attempts": n * config["budget"]["llm_calls"] * (1 + config["provider_policy"]["max_retries"])}


def role_prompt(role, prompts_dir=None):
    directory = prompt_directory(prompts_dir)
    common = (directory / "common.txt").read_bytes()
    suffix = (directory / (role + ".txt")).read_bytes()
    return common + b"\n" + suffix


class FindingsBackend(ToolBackend):
    """Lectura paginada, sin cambiar ni reidentificar registros originales.

    Cada página mantiene el orden de roles. Solo los registros efectivamente
    devueltos autorizan citas; topología/disponibilidad del correlacionador no.
    """

    def __init__(self, backend, findings, runs, maximum, findings_policy=None):
        self.backend, self.maximum = backend, maximum
        self.delivered_units = set()
        self.units = []
        omitted = retained_cited = 0
        omit_clean = (findings_policy or {}).get('omit_raw_evidence_for_clean_specialists', False)
        cited_by_role = {role: {eid for item in findings[role]['observations'] + findings[role]['suspects']
                                for eid in item['evidence_ids']} for role in SPECIALISTS} if omit_clean else {}
        for role in SPECIALISTS:
            for section in ("observations", "suspects", "missing_signals"):
                for item in findings[role][section]:
                    self.units.append(("finding", {"role": role, "section": section, "value": item}))
            for record in (runs[role].evidence_records if role in runs else ()):
                if omit_clean and not runs[role].forced:
                    if record['evidence_id'] not in cited_by_role[role]:
                        omitted += 1
                        continue
                    retained_cited += 1
                self.units.append(("record", record))
        self.queue_summary = dict(total_units=len(self.units) + omitted,
                                  added_units=len(self.units), raw_evidence_units_omitted=omitted,
                                  raw_evidence_units_retained_cited=retained_cited)

    @property
    def specifications(self):
        return self.backend.specifications + (ToolSpec("read_findings",
            "Read validated findings and original evidence; cursor is a UNIT offset, not a page number. Follow next_cursor until null; do not guess cursor+1 or parallel cursors. Already returned units remain in history and are not repeated. Fixed order: metrics, logs, traces, k8s.",
            {"type": "object", "additionalProperties": False, "required": [],
              "properties": {"cursor": {"type": "integer", "minimum": 0, "maximum": len(self.units)}}}),)

    def begin_run(self):
        self.delivered_units.clear()

    def with_result_limit(self, maximum):
        """Comparte cursores entregados, pero no modifica los techos originales."""
        if type(maximum) is not int or not 1600 <= maximum <= self.maximum:
            raise ValueError("max_result_chars fuera del límite del backend")
        backend = copy(self)
        backend.maximum = maximum
        backend.backend = self.backend.with_result_limit(min(maximum, self.backend.max_result_chars))
        return backend

    def validate_arguments(self, name, arguments):
        if name != "read_findings":
            self.backend.validate_arguments(name, arguments)

    def execute(self, name, arguments, timeout_seconds):
        if name != "read_findings":
            result = self.backend.execute(name, arguments, timeout_seconds)
            # Contexto accesible, pero no autoriza nuevas citas para el correlacionador.
            return ToolResult((), result.data)
        cursor = arguments.get("cursor", 0)
        findings, records = [], []
        delivered = []
        def result(next_cursor):
            return ToolResult(tuple(Evidence(r["evidence_id"], None) for r in records),
                              {"specialist_order": list(SPECIALISTS), "findings": findings,
                               "records": records, "next_cursor": next_cursor})
        while cursor < len(self.units):
            if cursor in self.delivered_units:
                cursor += 1
                continue
            kind, value = self.units[cursor]
            target = records if kind == "record" else findings
            target.append(deepcopy(value))
            if len(canonical(asdict(result(cursor + 1)))) > self.maximum:
                target.pop()
                if not records and not findings:
                    # Registro original completo en envoltura mínima, sin truncarlo.
                    if kind == "record":
                        minimal = ToolResult((Evidence(value["evidence_id"], None),),
                                             {"records": [deepcopy(value)], "next_cursor": cursor + 1})
                        if len(canonical(asdict(minimal))) <= self.maximum:
                            self.delivered_units.add(cursor)
                            return minimal
                    raise ValueError("Unidad de hallazgos excede max_result_chars")
                self.delivered_units.update(delivered)
                return result(cursor)
            delivered.append(cursor)
            cursor += 1
        self.delivered_units.update(delivered)
        return result(None)


def execution_key(dataset_label, case_id, method, repetition):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}", dataset_label):
        raise ValueError("dataset_label inválido")
    if not re.fullmatch(r"case-[0-9]{4,8}", case_id) or method not in ("b1", "p1") or type(repetition) is not int or repetition < 0:
        raise ValueError("Identidad de ejecución inválida")
    return f"{dataset_label}__{case_id}__{method}__r{repetition}"


def findings_queue_summary(items):
    """Suma unidades por ejecución/intento, sin duplicar resultados reanudados."""
    return {key: sum(item.get('findings_queue', {}).get(key, 0) for item in items)
            for key in ('total_units', 'added_units', 'raw_evidence_units_omitted',
                        'raw_evidence_units_retained_cited')}


def run_case(*, case_dir=None, source=None, method, config_path, repetition, out,
             dataset_label="online", client_factory=None, provider="simulated",
             confirm_real=False, dry_run=False, aggregate=None, shared_client=None, stop_on_fatal=False):
    config, policy, config_hash = load_config(config_path)
    # La confirmación se comprueba antes de construir un cliente o leer credenciales.
    client = select_client(config, provider, confirm_real, dry_run, shared_client)
    if provider == "http" and client_factory is not None:
        raise ValueError("http usa un único HTTPProviderClient compartido")
    if dry_run:
        if source is not None:
            raise ValueError("dry-run requiere case_dir")
        return {**execution_plan([{"case_dir": str(case_dir), "dataset_label": dataset_label}],
                              [repetition], [method], 0, config, provider), "config_hash": config_hash}
    source = source if source is not None else configured_source(case_dir, dataset_label, config)
    snapshot = source.snapshot()
    if snapshot["dataset"] != dataset_label:
        raise ValueError("dataset_label no coincide con la fuente")
    if hasattr(source, "tool_backend"):
        policy = DiagnosisPolicy(tuple(snapshot["services"]), policy.allowed_failure_types)
        source.execution_hashes()
        config_hash = hashlib.sha256((config_hash + canonical(source.config)
                                    + getattr(source, "topology_hash", "")).encode()).hexdigest()
    elif not set(snapshot["services"]).issubset(policy.allowed_services):
        raise ValueError("Servicios del caso fuera de la política externa")
    key = execution_key(dataset_label, snapshot["case_id"], method, repetition)
    directory = local_path(out) / key
    directory.mkdir(parents=True, exist_ok=True)
    local_path(directory)
    for name in ("result.json", "result.pending.json", key + ".audit.jsonl",
                 key + ".result.json", key + ".evidence.json"):
        local_path(directory / name)
    tracker = WriteTracker()
    for filename in ('result.json', key + '.result.json', key + '.evidence.json'):
        tracker.run(lambda: (directory / filename).unlink(missing_ok=True), directory / filename)
    audit_path = directory / (key + ".audit.jsonl")
    previous_audit = None
    if audit_path.exists():
        previous_audit = key + '.attempt-' + uuid.uuid4().hex + '.audit.jsonl'
        tracker.run(lambda: audit_path.replace(directory / previous_audit), audit_path)
    logger = JsonlLogger(audit_path, tracker)
    logger.write({'event': 'execution_start', 'execution_id': key,
                  'attempt_id': uuid.uuid4().hex, 'previous_audit': previous_audit}, lambda s: s)
    if hasattr(source, "file_hashes"):
        logger.write({"event": "source_hashes", "algorithm": "sha256", "files": source.file_hashes}, lambda s: s)
    budget = CaseBudget(snapshot["case_id"], BudgetLimits(**config["budget"]), aggregate=aggregate)
    runs, findings, hashes, skipped_roles = {}, {}, {}, {}
    models = effective_models(config)
    returned_models = {r: [] for r in (('b1',) if method == 'b1' else (*SPECIALISTS, 'rca'))}
    tokens_by_model = {}
    if client_factory is None:
        client_factory = lambda role, cfg: client if client is not None else OfflineSimulation(cfg, role)
    sanitizer = client.sanitize if client is not None else lambda s: s
    def execute(role, backend, subbudget):
        role_config = deepcopy(config)
        role_config['model_id'] = models[role]
        client = client_factory(role, role_config)
        if provider == 'http' and client.model != config['model_id']:
            raise ValueError('Modelo del cliente compartido distinto al configurado')
        if provider == 'http' and client.model != models[role]:
            # Copia aislada: conserva transporte, endpoint y credencial comunes;
            # nunca muta el cliente compartido ni su modelo durante una petición.
            client = copy(client)
            client.model = models[role]
        if client.model != models[role]:
            raise ValueError("Modelo distinto al configurado")
        expected_policy = tuple(config["provider_policy"][k] for k in
                                ("max_retries", "retry_base_seconds", "retry_cap_seconds", "failed_request_tokens_policy"))
        if client.case_policy != expected_policy:
            raise ValueError("Política del cliente distinta a configuración común")
        if provider == "http" and (client.output_limit_parameter != config["http"]["output_limit_parameter"]
                or client.allowed_parameters != frozenset(config["http"]["allowed_parameters"])
                or client.preserve_tool_call_fields != tuple(config["http"].get("preserve_tool_call_fields", []))):
            raise ValueError("Parámetros del cliente distintos a configuración común")
        prompt = role_prompt(role, config.get('prompts_dir'))
        hashes[role] = hashlib.sha256(prompt).hexdigest()
        agent = Agent(client, backend, subbudget, logger, agent_id=role,
                      parameters=config["parameters"], diagnosis_policy=policy,
                      submission_options={key: config[key] for key in DEFAULTS},
                      prompts_dir=config.get('prompts_dir'),
                      findings_limits=config["findings_limits"] if role in SPECIALISTS else None)
        before = budget.snapshot()
        call_start = len(budget.call_details)
        run = agent.run([Message("system", prompt.decode("utf-8"))])
        returned_models[role] = list(dict.fromkeys(c['model'] for c in budget.call_details[call_start:] if c['model'] is not None))
        usage = tokens_by_model.setdefault(models[role], dict(input_tokens=0, output_tokens=0))
        after = budget.snapshot()
        for name in usage:
            usage[name] += after[name] - before[name]
        runs[role] = run
        if stop_on_fatal and run.http_status in (400, 401, 403):
            budget.stop('llm_error')
        return run
    def backend(role):
        if hasattr(source, "tool_backend"):
            return source.tool_backend(role=role, max_result_chars=config["max_result_chars"])
        return OnlineToolBackend(source, role=role, max_result_chars=config["max_result_chars"])
    queue_summary = findings_queue_summary([])
    if method == "b1":
        final = execute("b1", backend("b1"), budget)
    else:
        for role in SPECIALISTS:
            channel = "kubernetes" if role == "k8s" else role
            states = [v[channel] for v in snapshot["availability"].values()]
            if (getattr(source, "config", {}).get("skip_roles_without_data", False)
                    and states and all(v["status"] == "not_collected" for v in states)):
                reason = "; ".join(sorted({v["reason"] for v in states}))
                skipped_roles[role] = {"reason": reason, "unspent_fraction": config["fractions"][role]}
                findings[role] = {"observations": [], "suspects": [], "missing_signals": [reason]}
                hashes[role] = hashlib.sha256(role_prompt(role, config.get('prompts_dir'))).hexdigest()
                logger.write({"event": "role_skipped", "role": role, **skipped_roles[role]}, sanitizer)
                continue
            findings[role] = execute(role, backend("p1_" + role),
                                     AgentBudget(budget, config["fractions"][role])).diagnosis
        findings_backend = FindingsBackend(backend("p1_rca"), findings, runs,
                                          config["max_result_chars"], config.get('findings_policy'))
        queue_summary = findings_backend.queue_summary
        final = execute("rca", findings_backend,
                        AgentBudget(budget, config["fractions"]["rca"]))
    all_records = {r["evidence_id"]: r for run in runs.values() for r in run.evidence_records}
    cited = list(dict.fromkeys(eid for entry in final.diagnosis["ranking"] for eid in entry["evidence_ids"]))
    if set(cited) - set(all_records):
        raise ValueError("Cita sin registro original")
    summary = delivery_summary(asdict(run) for run in runs.values())
    # La frontera del caso es su primera entrega, también si la hace un
    # especialista P1; cada agente conserva además su propia frontera local.
    investigation = 0
    for run in runs.values():
        investigation += run.tokens_investigation
        if run.submission_attempts:
            break
    summary['tokens_investigation'] = investigation
    summary['tokens_delivery'] = budget.snapshot()['measured_tokens'] - investigation
    summary['write_retries'] = tracker.write_retries
    result = {"complete": True, "execution_id": key, "dataset_label": dataset_label, **summary,
              "case_id": snapshot["case_id"], "method": method, "repetition": repetition,
              "model_id": config["model_id"], "config_hash": config_hash,
              "provider": provider, "effective_parameters": config["parameters"],
              "agent_models": {r: models[r] for r in (("b1",) if method == 'b1' else (*SPECIALISTS, 'rca'))},
              "returned_models": returned_models,
              "llm_calls_detail": budget.call_details,
              "total_latency_seconds": sum(c["latency_seconds"] for c in budget.call_details),
              "usage_unknown": not budget.usage_known,
              "submission_channel": final.submission_channel,
              **{key: config[key] for key in DEFAULTS},
              "prompt_hashes": {"common": hashlib.sha256((prompt_directory(config.get('prompts_dir')) / "common.txt").read_bytes()).hexdigest(), **prompt_hashes(config.get('prompts_dir')), **hashes},
              "diagnosis": final.diagnosis, "evidence_records": [all_records[eid] for eid in cited],
              "consumption": budget.snapshot(), "termination_reason": final.reason,
               "agent_runs": {role: {"reason": run.reason, "forced": run.forced,
                                     "submission_channel": run.submission_channel,
                                      "empty_args_retries": run.empty_args_retries,
                                      **{name: getattr(run, name) for name in SUMMARY_FIELDS},
                                    "observed_ids": list(run.observed_ids), "budget": run.budget}
                             for role, run in runs.items()},
                "findings": findings, "findings_queue": queue_summary,
                "signal_availability": snapshot["availability"],
               "skipped_roles": skipped_roles,
               **({"source_hashes": source.file_hashes} if hasattr(source, "file_hashes") else {}),
               **({"entity_types": source.entity_types} if hasattr(source, "entity_types") else {}),
              "inference_level": config["inference_level"]}
    result = clean(result, sanitizer)
    result['tokens_by_model'] = tokens_by_model
    if (logger.counts['llm_request'] != budget.llm_calls
            or logger.counts['tool_call'] != budget.tool_calls):
        raise ValueError('Audit counts do not match case consumption')
    result['audit_counts'] = dict(llm_calls=logger.counts['llm_request'],
                                tool_calls=logger.counts['tool_call'])
    result['audit_run_ids'] = {role: run.run_id for role, run in runs.items()}
    logger.write({"event": "case_final", "execution_id": key, "config_hash": config_hash,
                  "prompt_hashes": result["prompt_hashes"], "budget": result["consumption"]}, sanitizer)
    from .evidence_package import to_evidence_package
    def persistence_failed(error):
        logger.write({'event': 'persistence_failed', 'write_retries': tracker.write_retries}, sanitizer)
        result['write_retries'] = tracker.write_retries
        error.delivery_summary = {name: result[name] for name in SUMMARY_FIELDS}
        error.consumption = budget.snapshot()
    try:
        validation = to_evidence_package(result, directory / (key + ".evidence.json"), tracker=tracker)
    except LocalWriteError as error:
        persistence_failed(error)
        raise
    result["package_validation"] = validation
    def final_content():
        logger.write({'event': 'write_status', 'write_retries': tracker.write_retries}, sanitizer)
        result['write_retries'] = tracker.write_retries
        return result
    try:
        write_json_group([directory / (key + '.result.json'), directory / 'result.json'], final_content, tracker)
    except LocalWriteError as error:
        persistence_failed(error)
        raise
    return result


class OfflineSimulation(FakeLLM):
    """Demostración de cableado: lee contexto y se abstiene, sin inferir etiquetas."""

    def __init__(self, config, role):
        model = config["model_id"]
        def response(name, args):
            return LLMResponse(model, Message("assistant", tool_calls=(ToolCall(name, name, canonical(args)),)), TokenUsage(1, 1))
        if role in SPECIALISTS:
            script = [response("list_services", {}), response("submit_findings", {
                "observations": [], "suspects": [], "missing_signals": ["Simulación sin inferencia diagnóstica"]})]
        elif role == "rca":
            script = [response("read_findings", {}), response("submit_diagnosis", {
                "ranking": [], "missing_signals": ["Simulación sin inferencia diagnóstica"], "confidence": 0})]
        else:
            script = [response("list_services", {}), response("submit_diagnosis", {
                "ranking": [], "missing_signals": ["Simulación sin inferencia diagnóstica"], "confidence": 0})]
        super().__init__(script, model=model)
        self.case_policy = tuple(config["provider_policy"][k] for k in
                                 ("max_retries", "retry_base_seconds", "retry_cap_seconds", "failed_request_tokens_policy"))


def run_batch(*, cases, repetitions, methods, seed, config_path, out, client_factory=None,
              provider="simulated", confirm_real=False, dry_run=False,
              max_total_tokens=None, max_total_llm_calls=None, max_total_seconds=None, campaign=False):
    """cases: [{case_dir, dataset_label}]. Una avería no interrumpe el lote."""
    from .batch_reporting import compliance_summary, ranking_metrics
    out = local_path(out)
    config, _, digest = load_config(config_path)
    if campaign:
        from .campaign import run_campaign
        if any(v is not None for v in (max_total_tokens, max_total_llm_calls, max_total_seconds)):
            raise ValueError('Campaña congelada: no se permiten overrides de topes')
        return run_campaign(cases=cases, repetitions=repetitions, methods=methods, config_path=config_path,
                            out=out, client_factory=client_factory, provider=provider,
                            confirm_real=confirm_real, dry_run=dry_run)
    limits = dict(config.get("batch_limits", {}))
    limits.update({k: v for k, v in dict(max_total_tokens=max_total_tokens,
                   max_total_llm_calls=max_total_llm_calls, max_total_seconds=max_total_seconds).items() if v is not None})
    if provider == "http" and not confirm_real and not dry_run:
        raise ValueError("http exige --confirm-real (o --dry-run sin peticiones)")
    if provider == "http" or limits:
        BatchBudget(limits)
    client = select_client(config, provider, confirm_real, dry_run)
    if provider == "http" and client_factory is not None:
        raise ValueError("http usa un único HTTPProviderClient compartido")
    if dry_run:
        return {**execution_plan(cases, repetitions, methods, seed, config, provider),
                "global_limits": limits, "config_hash": digest}
    out.mkdir(parents=True, exist_ok=True)
    plan = [(case, method, repetition) for case in cases for method in methods for repetition in repetitions]
    random.Random(seed).shuffle(plan)
    plan_hash = prompt_hash([plan, seed, digest, provider])
    tracker = WriteTracker()
    logger = JsonlLogger(local_path(out / ("batch-" + plan_hash[:16] + ".jsonl")), tracker)
    state_path = local_path(out / ("batch-" + plan_hash[:16] + ".state.json"))
    summary_path = local_path(out / "batch_summary.json")
    previous = parse_json(state_path.read_text(encoding="utf-8")) if state_path.exists() else {}
    totals = {name: previous.get('totals', {}).get(name, 0) for name in
               ('measured_tokens', 'reserved_tokens', 'unknown_tokens_estimate', 'llm_calls', 'retries', 'seconds')}
    aggregate = BatchBudget(limits, totals) if limits else None
    failures = dict(previous.get("failure_attempt_reasons", {}))
    accounted = set(previous.get("accounted_results", []))
    sanitizer = client.sanitize if client else lambda s: s
    statuses = []
    stop_reason = None
    def save_summary():
        by_item = {prompt_hash([s["case"], s["method"], s["repetition"]]): s
                   for s in [*previous.get("statuses", []), *statuses]}
        known_statuses = list(by_item.values())
        delivery = delivery_summary(s.get('delivery_summary', {}) for s in known_statuses)
        delivery['write_retries'] += previous.get('batch_write_retries', 0) + tracker.write_retries
        summary = {"plan_hash": plan_hash, "config_hash": digest, "provider": provider, **delivery,
                    "findings_queue": findings_queue_summary(known_statuses),
                    **model_summary(known_statuses, config),
                   "by_method": {method: compliance_summary([s for s in known_statuses if s['method'] == method], method)
                                 for method in methods},
                   "planned_executions": len(plan),
                   "complete_executions": sum(s["status"] in ("completed", "skipped") for s in known_statuses),
                   "forced_executions": sum(s.get("forced", False) for s in known_statuses),
                   "failed_executions": sum(s["status"] == "failed" for s in known_statuses), "failure_reasons": {},
                   "failed_execution_attempts": sum(failures.values()), "failure_attempt_reasons": failures,
                    "forced_reasons": {}, "totals": dict(aggregate.snapshot() if aggregate else totals),
                   "global_limits": limits, "stop_reason": stop_reason,
                   "accounted_results": sorted(accounted), "statuses": known_statuses}
        for item in known_statuses:
            if item["status"] == "failed":
                reason = item["reason"]
                summary["failure_reasons"][reason] = summary["failure_reasons"].get(reason, 0) + 1
            for reason in item.get("forced_reasons", []):
                summary["forced_reasons"][reason] = summary["forced_reasons"].get(reason, 0) + 1
        denominator = summary['complete_executions']
        summary['forced_percentages'] = {reason: 100 * count / denominator if denominator else 0
                                         for reason, count in summary['forced_reasons'].items()}
        summary['totals'].update({name: delivery[name] for name in
                                  ('write_retries', 'tokens_investigation', 'tokens_delivery', 'tool_usage',
                                   'timeout_floor_applications', 'timeout_cap_applications')})
        summary['totals']['submission_attempts'] = len(delivery['submission_attempts'])
        summary['totals']['ignored_fields'] = sum(len(s.get('delivery_summary', {}).get('ignored_fields', [])) for s in known_statuses)
        summary = clean(summary, sanitizer)
        def content():
            logger.write({'event': 'write_status', 'write_retries': tracker.write_retries}, sanitizer)
            summary['write_retries'] = delivery['write_retries'] + tracker.write_retries - batch_retries_before
            summary['totals']['write_retries'] = summary['write_retries']
            summary['batch_write_retries'] = previous.get('batch_write_retries', 0) + tracker.write_retries
            return summary
        batch_retries_before = tracker.write_retries
        try:
            write_json_group([state_path, summary_path], content, tracker)
        except LocalWriteError:
            logger.write({'event': 'persistence_failed', 'write_retries': tracker.write_retries}, sanitizer)
            raise
        return summary
    logger.write({"event": "batch_start", "seed": seed, "plan": plan, "config_hash": digest}, sanitizer)
    for case, method, repetition in plan:
        status = {"case": case, "method": method, "repetition": repetition}
        try:
            source = configured_source(case["case_dir"], case["dataset_label"], config)
            key = execution_key(case["dataset_label"], source.snapshot()["case_id"], method, repetition)
            result_path = out / key / "result.json"
            try:
                existing = parse_json(result_path.read_text(encoding="utf-8")) if result_path.exists() else {}
                if not isinstance(existing, dict):
                    existing = {}
            except (ValueError, OSError):
                existing = {}
            roles = ("b1",) if method == "b1" else (*SPECIALISTS, "rca")
            hashes = {"common": hashlib.sha256((prompt_directory(config.get('prompts_dir')) / "common.txt").read_bytes()).hexdigest(),
                      **prompt_hashes(config.get('prompts_dir')),
                      **{r: hashlib.sha256(role_prompt(r, config.get('prompts_dir'))).hexdigest() for r in roles}}
            effective_digest = digest
            if hasattr(source, "tool_backend"):
                effective_digest = hashlib.sha256((digest + canonical(source.config)
                                   + getattr(source, "topology_hash", "")).encode()).hexdigest()
            complete = (existing.get("complete") is True and existing.get("execution_id") == key
                        and existing.get("config_hash") == effective_digest and existing.get("prompt_hashes") == hashes
                        and (not hasattr(source, "file_hashes") or existing.get("source_hashes") == source.file_hashes)
                        and existing.get("provider", "simulated") == provider
                        and all(k in existing for k in ("diagnosis", "consumption", "termination_reason", "package_validation")))
            complete = (complete and (out / key / (key + ".result.json")).is_file()
                        and (out / key / (key + ".evidence.json")).is_file()
                        and (out / key / (key + ".audit.jsonl")).is_file())
            if complete:
                status["status"] = "skipped"
                result = existing
                # También contabiliza resultados completos importados de una ejecución
                # individual o recuperados tras una interrupción antes de guardar estado.
                if prompt_hash(existing) not in accounted:
                    target = aggregate.totals if aggregate else totals
                    for name in target:
                        target[name] += existing["consumption"][name]
            else:
                if aggregate and aggregate.exhausted():
                    stop_reason = aggregate.exhausted()
                    break
                if aggregate:
                    aggregate.begin()
                try:
                    result = run_case(source=source, method=method, config_path=config_path, repetition=repetition,
                             out=out, dataset_label=case["dataset_label"], client_factory=client_factory,
                             provider=provider, confirm_real=confirm_real, aggregate=aggregate, shared_client=client)
                finally:
                    if aggregate:
                        aggregate.end()
                if not aggregate:
                    for name in totals:
                        totals[name] += result["consumption"][name]
                status["status"] = "completed"
            accounted.add(prompt_hash(result))
            status.update(ranking_metrics(result))
            status["forced"] = any(r["forced"] for r in result["agent_runs"].values())
            status["forced_reasons"] = sorted({r["reason"] for r in result["agent_runs"].values() if r["forced"]})
            status['delivery_summary'] = {name: result.get(name) for name in SUMMARY_FIELDS if name in result}
            status['findings_queue'] = result.get('findings_queue', {})
            status['tokens_by_model'] = result.get('tokens_by_model', {config['model_id']: result['consumption']})
        except LocalWriteError as error:
            status['status'] = 'failed'
            status['reason'] = 'local_write_failed_after_6_attempts'
            status['delivery_summary'] = getattr(error, 'delivery_summary',
                                                 {'write_retries': getattr(error, 'write_retries', 0)})
            if not aggregate and hasattr(error, 'consumption'):
                for name in totals:
                    totals[name] += error.consumption[name]
            failures[status['reason']] = failures.get(status['reason'], 0) + 1
        except Exception:
            status["status"] = "failed"
            status["reason"] = "case_execution_failed"
            failures[status["reason"]] = failures.get(status["reason"], 0) + 1
        statuses.append(status)
        logger.write({"event": "batch_item", **status}, sanitizer)
        save_summary()
    if len(statuses) < len(plan) and aggregate:
        stop_reason = stop_reason or aggregate.exhausted()
    if aggregate and aggregate.exhausted():
        stop_reason = stop_reason or aggregate.exhausted()
    summary = save_summary()
    retries_before_final = tracker.write_retries
    logger.write({"event": "batch_final", **summary}, sanitizer)
    if tracker.write_retries != retries_before_final:
        save_summary()
    return statuses
