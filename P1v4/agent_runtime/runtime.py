"""Bucle acotado; finales de emergencia locales y evidencia aislada por ejecución."""

import queue
import threading
import time
import uuid
from dataclasses import asdict, dataclass, replace, field
from typing import Callable, Any

from .audit import JsonlLogger, canonical, prompt_hash
from .budget import CaseBudget
from .diagnosis import DiagnosisPolicy, diagnosis_schema, ValidationError, parse_json, validate_diagnosis, _validate, structure_issues
from .findings import findings_schema, validate_findings
from .provider import ProviderError
from .llm import LLMClient, LLMRequest, LLMResponse, Message, TokenUsage, ToolCall, ToolSpec
from .tools import ToolBackend, ToolResult
from .submission import (settings, prompt, prompt_hashes, strip_thought, text_submission,
                         empty_arguments, validation_feedback, skeleton)


def _bounded_call(operation: Callable[[], Any], seconds: float,
                  events=None, on_event=None) -> tuple[str, Any]:
    """El hilo daemon no puede escribir logs ni modificar contadores del caso."""
    results: queue.Queue = queue.Queue(maxsize=1)

    def worker() -> None:
        try:
            results.put(("ok", operation()))
        except Exception as error:
            # Nunca propagar texto de excepciones del proveedor/herramienta.
            if isinstance(error, ProviderError) and error.reason == "token_allowance_insufficient":
                results.put((error.reason, dict(tokens_reserved=0, http_status=error.http_status,
                                               error_class=error.error_class)))
                return
            results.put(("error", dict(tokens_reserved=error.tokens_reserved,
                                       http_status=error.http_status, error_class=error.error_class)
                         if isinstance(error, ProviderError) else None))

    if seconds <= 0:
        return "timeout", None
    threading.Thread(target=worker, daemon=True).start()
    deadline = time.monotonic() + seconds
    while True:
        if events is not None:
            while not events.empty():
                on_event(events.get_nowait())
        try:
            result = results.get(timeout=max(0, min(0.01, deadline - time.monotonic())))
            if events is not None:
                while not events.empty():
                    on_event(events.get_nowait())
            return result
        except queue.Empty:
            if time.monotonic() >= deadline:
                return "timeout", None


@dataclass(frozen=True)
class RunResult:
    run_id: str
    diagnosis: dict
    forced: bool
    reason: str
    budget: dict
    evidence_records: tuple = ()
    observed_ids: tuple = ()
    submission_channel: str | None = None
    empty_args_retries: int = 0
    submission_attempts: list = field(default_factory=list)
    ignored_fields: list = field(default_factory=list)
    write_retries: int = 0
    tokens_investigation: int = 0
    tokens_delivery: int = 0
    tool_usage: dict = field(default_factory=dict)
    timeout_floor_applications: int = 0
    timeout_cap_applications: int = 0
    llm_errors: list = field(default_factory=list)
    http_status: int | None = None
    error_class: str | None = None


class Agent:
    def __init__(self, client: LLMClient, backend: ToolBackend, budget: CaseBudget,
                 logger: JsonlLogger, agent_id: str = "agent",
                 parameters: dict | None = None,
                 diagnosis_policy: DiagnosisPolicy | None = None,
                 findings_limits: dict | None = None,
                 submission_options: dict | None = None,
                 prompts_dir: str | None = None) -> None:
        self.client, self.backend, self.budget, self.logger = client, backend, budget, logger
        self.agent_id = agent_id
        self.parameters = dict(parameters or {})
        self.diagnosis_policy = diagnosis_policy
        self.findings_limits = findings_limits
        self.options = settings(submission_options)
        self.prompts_dir = prompts_dir
        budget.bind_client_policy(client.case_policy)

    def run(self, messages: list[Message]) -> RunResult:
        with self.budget.run_lock:
            return self._run(list(messages))

    def _run(self, messages: list[Message]) -> RunResult:
        def selected_prompt(name, **values):
            return prompt(name, prompts_dir=self.prompts_dir, **values)
        run_id = uuid.uuid4().hex
        if hasattr(self.backend, 'begin_run'):
            self.backend.begin_run()
        evidence_ids: set[str] = set()
        records = {}
        channel = None
        retry_attempt = 0
        retry_count = 0
        failed_submissions = 0
        no_progress = 0
        warned = False
        attempts, ignored_fields, tool_usage = [], [], {}
        identical_calls = {}
        measured_start = self.budget.snapshot()['measured_tokens']
        writes_start = self.logger.write_retries
        delivery_start = None
        timeout_floor_applications = 0
        timeout_cap_applications = 0
        llm_errors = []
        # El primer mensaje de usuario pertenece siempre al agente y a su vista.
        terminal = "submit_findings" if self.findings_limits is not None else "submit_diagnosis"
        schema = (findings_schema(self.diagnosis_policy, self.findings_limits)
                  if self.findings_limits is not None else diagnosis_schema(self.diagnosis_policy))
        example = skeleton(schema, structural=True)
        # Detectar configuraciones incapaces de alojar el ejemplo antes de ejecutar el LLM.
        validation_feedback(None, schema, '{}', self.options['validation_error_max_chars'])
        messages.insert(next((i for i, m in enumerate(messages) if m.role != "system"), len(messages)),
                        Message("user", selected_prompt("task", max_tool_calls=self.budget.limits.tool_calls, skeleton=example)))
        def validate(value, ignored=None):
            options = dict(ignore_unknown_fields=self.options['ignore_unknown_fields'], ignored_fields=ignored)
            if self.findings_limits is not None:
                return validate_findings(value, evidence_ids, self.diagnosis_policy, self.findings_limits, **options)
            return validate_diagnosis(value, evidence_ids, self.diagnosis_policy, **options)

        def history_message(message):
            if not self.options["strip_thought_from_history"]:
                return message
            return replace(message, content=strip_thought(message.content),
                           reasoning=strip_thought(message.reasoning) if message.reasoning else None)
        specs = self.backend.specifications + (ToolSpec(
            terminal, "Submit validated final output", schema),)
        reserve_output = self.options['delivery_reserve_output_tokens']
        delivery_only = False
        delivery_requests = 0

        def reserved_attempts():
            return max(1, self.options['delivery_attempts_reserved'] - delivery_requests)

        def estimate(history, tools):
            return self.client.estimate_input_tokens(LLMRequest(
                tuple(history), tools, self.parameters, self.budget.token_allowance,
                self.budget.remaining_seconds))

        def final_cost(history):
            return estimate([*history, Message('user', selected_prompt('nudge', skeleton=example))], (specs[-1],)) + reserve_output

        def delivery_cost(history):
            # Cada corrección vuelve a pagar el historial, la salida anterior y
            # el feedback. Proyectar mensajes, no multiplicar solo la salida.
            projected = list(history)
            total = 0
            for _ in range(reserved_attempts()):
                total += final_cost(projected)
                projected.extend((
                    Message('user', selected_prompt('nudge', skeleton=example)),
                    Message('assistant', tool_calls=(ToolCall('reserved-delivery', terminal, 'x' * (3 * reserve_output)),)),
                    Message('tool', 'x' * self.options['validation_error_max_chars'], tool_call_id='reserved-delivery')))
            return total

        def remaining_calls():
            remaining = self.budget.limits.llm_calls - self.budget.llm_calls
            parent = getattr(self.budget, 'parent', self.budget)
            remaining = min(remaining, parent.limits.llm_calls - parent.llm_calls)
            if parent.aggregate:
                cap = parent.aggregate.limits.get('max_total_llm_calls')
                if cap is not None:
                    remaining = min(remaining, cap - parent.aggregate.totals['llm_calls'])
            return remaining

        def warn(projected=0):
            nonlocal warned
            fraction = self.options['budget_warning_fraction']
            if not warned and any(maximum > 0 and remaining / maximum < fraction
                    for remaining, maximum in (
                        (self.budget.limits.tool_calls - self.budget.tool_calls - projected, self.budget.limits.tool_calls),
                        (self.budget.token_allowance, self.budget.limits.tokens))):
                warning = Message('user', selected_prompt('budget_warning', skeleton=example))
                index = len(messages) - 1 if messages and messages[-1].role == 'assistant' and messages[-1].tool_calls else len(messages)
                messages.insert(index, warning)
                log('message', message=warning, prompt_name='budget_warning')
                warned = True

        def log(event: str, **fields: Any) -> None:
            self.logger.write({"event": event, "case_id": self.budget.case_id,
                               "run_id": run_id, "agent_id": self.agent_id,
                               "model": self.client.model, **fields}, self.client.sanitize)

        def finish(reason: str, diagnosis: dict | None = None) -> RunResult:
            forced = diagnosis is None
            if forced:
                diagnosis = ({"observations": [], "suspects": [], "missing_signals": [reason]}
                             if self.findings_limits is not None else
                             {"ranking": [], "missing_signals": [reason], "confidence": 0.0})
            validate(diagnosis)
            final_message = Message("assistant", canonical(diagnosis))
            messages.append(final_message)
            snapshot = self.budget.snapshot()
            measured = snapshot['measured_tokens'] - measured_start
            investigation = measured if delivery_start is None else delivery_start
            summary = dict(submission_attempts=attempts, ignored_fields=sorted(set(ignored_fields)),
                           write_retries=self.logger.write_retries - writes_start,
                           tokens_investigation=investigation, tokens_delivery=measured - investigation,
                           tool_usage=tool_usage, timeout_floor_applications=timeout_floor_applications,
                            timeout_cap_applications=timeout_cap_applications,
                            llm_errors=llm_errors, http_status=None, error_class=None)
            if llm_errors:
                summary.update(llm_errors[-1])
            log("final", message=final_message, diagnosis=diagnosis, forced=forced,
                reason=reason, budget=snapshot, evidence_ids=sorted(evidence_ids),
                submission_channel=channel, empty_args_retries=retry_count,
                submission_options=self.options, **summary)
            summary['write_retries'] = self.logger.write_retries - writes_start
            return RunResult(run_id, diagnosis, forced, reason, snapshot,
                             tuple(records.values()), tuple(sorted(evidence_ids)), channel, retry_count, **summary)

        def record_attempt(raw, via, valid, code=None, validation_reason=None, ignored=None):
            try:
                extras, missing = structure_issues(parse_json(raw), schema)
            except ValidationError:
                extras, missing = [], []
            item = dict(channel=via, valid=valid, unknown_fields=extras, missing_fields=missing)
            item['ignored_fields'] = list(ignored or [])
            if code:
                item['error_code'] = code
            if validation_reason:
                item['validation_reason'] = validation_reason
            attempts.append(item)
            log('submission_attempt', **item)

        log("run_start", messages=messages, parameters=self.parameters,
            provider_policy=self.client.case_policy,
            submission_options=self.options, prompt_hashes=prompt_hashes(self.prompts_dir),
            limits=asdict(self.budget.limits), prompt_hash=prompt_hash([messages, specs]), tools=specs)
        while True:
            active_specs = specs
            allowance = self.budget.token_allowance
            if reserve_output and not self.budget.exhausted():
                warn()
                cost = delivery_cost(messages)
                current_input = estimate(messages, specs)
                if (delivery_only or remaining_calls() <= reserved_attempts()
                        or self.budget.limits.tool_calls - self.budget.tool_calls <= reserved_attempts()
                        or allowance < current_input + cost + 2 * reserve_output):
                    delivery_only = True
                    single_cost = final_cost(messages)
                    if allowance < single_cost:
                        self.budget.stop('token_allowance_insufficient')
                        log('delivery_unavailable', reason='token_allowance_insufficient', estimated_tokens=single_cost,
                            token_allowance=allowance)
                        return finish('token_allowance_insufficient')
                    active_specs = (specs[-1],)
                    messages.append(Message('user', selected_prompt('nudge', skeleton=example)))
                    log('message', message=messages[-1], prompt_name='nudge')
                    if delivery_start is None:
                        delivery_start = self.budget.snapshot()['measured_tokens'] - measured_start
                    allowance = single_cost
                    delivery_requests += 1
                else:
                    # La salida de investigación reaparecerá como entrada al entregar.
                    allowance = current_input + (allowance - current_input - cost) // (reserved_attempts() + 1)
            reason = self.budget.exhausted()
            if reason or not self.budget.claim("llm"):
                return finish(reason or self.budget.exhausted() or "budget")
            if retry_attempt:
                retry_count += 1
                self.budget.empty_args_retries += 1
                log("empty_args_retry", attempt=retry_attempt, empty_args_retries=retry_count)
            if not reserve_output:
                allowance = self.budget.token_allowance
            fraction = self.options["budget_warning_fraction"]
            if not warned and not retry_attempt and any(
                    maximum > 0 and remaining / maximum < fraction
                    for remaining, maximum in (
                        (self.budget.limits.tool_calls - self.budget.tool_calls, self.budget.limits.tool_calls),
                        (allowance, self.budget.limits.tokens))):
                messages.append(Message("user", selected_prompt("budget_warning", skeleton=example)))
                log("message", message=messages[-1], prompt_name="budget_warning")
                warned = True
            parameters = dict(self.parameters)
            if retry_attempt and "seed" in parameters and "seed" in getattr(self.client, "allowed_parameters", {"seed"}):
                parameters["seed"] += retry_attempt
            remaining_seconds = self.budget.remaining_seconds
            timeout_seconds = remaining_seconds
            floor = self.options['request_timeout_floor_seconds']
            cap = self.options['request_timeout_cap_seconds']
            # Piso y tope solo ajustan una petición autorizada con saldo positivo.
            # Las comprobaciones de agotamiento antes y después siguen mandando.
            if remaining_seconds > 0:
                timeout_seconds = min(cap, max(remaining_seconds, floor))
            if 0 < remaining_seconds < floor:
                timeout_floor_applications += 1
                log('timeout_floor_applied', remaining_seconds=remaining_seconds,
                    request_timeout_floor_seconds=floor, timeout_seconds=timeout_seconds)
            if remaining_seconds > cap:
                timeout_cap_applications += 1
                log('timeout_cap_applied', remaining_seconds=remaining_seconds,
                    request_timeout_cap_seconds=cap, timeout_seconds=timeout_seconds)
            request = LLMRequest(tuple(messages), active_specs, parameters, allowance,
                                 timeout_seconds)
            log("llm_request", request=request, prompt_hash=prompt_hash([messages, specs]))
            started = time.monotonic()
            events = queue.Queue()
            reserved = 0
            measured_before_request = self.budget.snapshot()['measured_tokens'] - measured_start

            def provider_event(event):
                nonlocal reserved
                if event["event"] == "llm_retry":
                    self.budget.retries += 1
                    if self.budget.aggregate:
                        self.budget.aggregate.totals["retries"] += 1
                elif event["event"] == "llm_failed_attempt":
                    reserved += event["tokens_reserved"]
                    self.budget.record_unknown(event["tokens_reserved"])
                log(**event)

            self.budget.reserve_tokens(allowance)
            log('token_reservation', tokens_reserved=allowance)
            try:
                status, response = _bounded_call(
                    lambda: self.client.complete_with_events(request, events.put),
                    request.timeout_seconds, events, provider_event)
            finally:
                self.budget.release_tokens(allowance)
                log('token_release', tokens_released=allowance)
            elapsed = time.monotonic() - started
            error_metadata = (dict(http_status=response['http_status'], error_class=response['error_class'])
                              if status != 'ok' and isinstance(response, dict) else
                              dict(http_status=None, error_class='timeout' if status == 'timeout' else status))
            if status == "token_allowance_insufficient":
                llm_errors.append(error_metadata)
                self.budget.record_call(None, elapsed, status)
                self.budget.stop(status)
                log("llm_error", status=status, latency_seconds=elapsed,
                    tokens_reserved=0, usage_known=self.budget.usage_known, **error_metadata)
                return finish(status)
            if status == "ok" and not (
                isinstance(response, LLMResponse) and isinstance(response.usage, TokenUsage)
                and isinstance(response.model, str) and isinstance(response.message, Message)
                and response.message.role == "assistant"
                and isinstance(response.message.content, str)
                and (response.message.reasoning is None or isinstance(response.message.reasoning, str))
                and isinstance(response.message.tool_calls, tuple)
                and all(isinstance(call, ToolCall) and isinstance(call.id, str)
                        and isinstance(call.name, str) and isinstance(call.arguments, str)
                        for call in response.message.tool_calls)
            ):
                status = "invalid_response"
            if status != "ok":
                if status == 'invalid_response':
                    error_metadata = dict(http_status=None, error_class='invalid_response')
                llm_errors.append(error_metadata)
                self.budget.record_call(None, elapsed, status)
                # Uso no informado: reservar conservadoramente TODO el saldo.
                reservation = (response['tokens_reserved'] if status == "error" and isinstance(response, dict)
                               and type(response.get('tokens_reserved')) is int else max(0, allowance - reserved))
                self.budget.record_unknown(reservation)
                self.budget.stop("llm_" + status)
                log("llm_error", status=status, latency_seconds=elapsed,
                    tokens_reserved=0, unknown_tokens_estimate=reservation, usage_known=False, **error_metadata)
                return finish("llm_" + status)
            if response.usage_known:
                self.budget.add_usage(response.usage.input_tokens, response.usage.output_tokens)
            else:
                self.budget.record_unknown(response.usage.total)
            if not response.usage_known:
                self.budget.usage_known = False
            log("llm_response", response=response, latency_seconds=elapsed,
                usage_known=response.usage_known)
            self.budget.record_call(response.model, elapsed, "ok")
            for emitted in response.message.tool_calls:
                tool_usage[emitted.name] = tool_usage.get(emitted.name, 0) + 1
            textual = text_submission(response.message, terminal) if self.options['accept_text_submission'] else None
            if delivery_start is None and (textual is not None or any(c.name == terminal for c in response.message.tool_calls)):
                delivery_start = measured_before_request
            def deny_batch(reason):
                for call in response.message.tool_calls:
                    message = Message("tool", canonical({"error": reason}), tool_call_id=call.id)
                    messages.append(message)
                    log("tool_result", call_id=call.id, message=message, latency_seconds=0)
                    if call.name == terminal:
                        record_attempt(call.arguments, 'tool_call', False, reason)
                if textual is not None and not any(c.name == terminal for c in response.message.tool_calls):
                    record_attempt(textual, 'text_json', False, reason)

            if response.usage.total + reserved > allowance:
                self.budget.stop("token_contract_exceeded")
                messages.append(history_message(response.message))
                deny_batch("token_contract_exceeded")
                return finish("token_contract_exceeded")
            reason = self.budget.exhausted()
            if reserve_output and reason in ('llm_calls', 'subbudget_llm_calls', 'max_total_llm_calls'):
                reason = None  # Aceptar entrega de la última respuesta permitida.
            if reason:
                messages.append(history_message(response.message))
                deny_batch(reason)
                return finish(reason)
            calls = response.message.tool_calls
            valid_terminal = False
            for call in calls:
                if call.name == terminal:
                    try:
                        validate(parse_json(call.arguments))
                        valid_terminal = True
                    except ValidationError:
                        pass
            text_raw = (text_submission(response.message, terminal)
                        if self.options["accept_text_submission"] and not valid_terminal else None)
            if (not valid_terminal and text_raw is None
                    and any(c.name == terminal and empty_arguments(c.arguments) for c in calls)
                    and retry_attempt < self.options["empty_args_retries"]):
                retry_attempt += 1
                for call in calls:
                    if call.name == terminal:
                        record_attempt(call.arguments, 'tool_call', False, 'empty_arguments')
                if any(call.preserved_fields for call in calls):
                    # Una firma puede vincularse incluso a una entrega vacía.
                    # Reintentar con el historial real sin perderla; mantener el
                    # comportamiento legado cuando no hay campos conservados.
                    messages.append(history_message(response.message))
                    for call in calls:
                        feedback = Message('tool', canonical({'error': 'empty_arguments_retry'}),
                                           tool_call_id=call.id)
                        messages.append(feedback)
                        log('tool_result', call_id=call.id, message=feedback, latency_seconds=0)
                continue
            retry_attempt = 0
            response_channel = "tool_call"
            text_superseded_ids = set()
            if text_raw is not None:
                response_channel = "text_json"
                identifier = "text-submission-" + str(self.budget.llm_calls)
                while identifier in {c.id for c in calls}:
                    identifier += "-text"
                text_superseded_ids = {c.id for c in calls if c.name == terminal and c.preserved_fields}
                calls = tuple(c for c in calls if c.name != terminal or c.preserved_fields) + (
                    ToolCall(identifier, terminal, text_raw),)
            history = history_message(replace(response.message, tool_calls=calls))
            messages.append(history)
            if not calls:
                no_progress += 1
                if no_progress >= self.options["max_consecutive_no_progress"]:
                    return finish("no_progress")
                messages.append(Message("user", selected_prompt("nudge", skeleton=example)))
                log("message", message=messages[-1], prompt_name="nudge")
                continue
            call_ids: set[str] = set()
            accepted = None
            stopped = None
            useful = False
            if reserve_output:
                warn(sum(c.name != terminal for c in calls))
            for call in calls:
                execution_backend = self.backend
                if call.id in text_superseded_ids:
                    # Mantener la llamada firmada original sin ejecutarla: la
                    # entrega se valida por la vía textual sintética existente.
                    call_ids.add(call.id)
                    message = Message('tool', canonical({'error': 'superseded_by_text_submission'}),
                                      tool_call_id=call.id)
                    messages.append(message)
                    log('tool_result', call_id=call.id, message=message, latency_seconds=0, executed=False)
                    continue
                if stopped == "submission_failed":
                    message = Message("tool", canonical({"error": stopped}), tool_call_id=call.id)
                    messages.append(message)
                    log("tool_result", call_id=call.id, message=message, latency_seconds=0)
                    if call.name == terminal:
                        record_attempt(call.arguments, response_channel, False, stopped)
                    continue
                # Dedupe antes de reservar herramientas o comprobar la reserva
                # de entrega: la referencia corta no ejecuta el backend.
                duplicate_key = None
                if (self.options['dedupe_identical_calls'] and call.name != terminal
                        and call.name in {spec.name for spec in self.backend.specifications}
                        and call.id and call.id not in call_ids):
                    try:
                        duplicate_key = (call.name, canonical(parse_json(call.arguments)))
                    except ValidationError:
                        duplicate_key = (call.name, 'raw:' + call.arguments)
                    if duplicate_key in identical_calls:
                        ids = identical_calls[duplicate_key]
                        message = Message('tool', canonical({'note': 'llamada ya realizada; mismos ids de evidencia: '
                            + (', '.join(ids) if ids else '(ninguno)'), 'evidence_ids': ids,
                            'executed': False}), tool_call_id=call.id)
                        messages.append(message)
                        call_ids.add(call.id)
                        log('tool_deduplicated', call_id=call.id, tool_name=call.name, evidence_ids=ids, executed=False)
                        log('tool_result', call_id=call.id, message=message, latency_seconds=0, executed=False)
                        useful = True  # Referencia válida a información ya observada.
                        continue
                if reserve_output and call.name != terminal:
                    # Incluye resultados pendientes (con ID) y el máximo de la
                    # herramienta siguiente antes de autorizar su ejecución.
                    pending = [Message('tool', canonical({'error': 'not_executed_budget'}), tool_call_id=c.id)
                               for c in calls if c.id not in call_ids]
                    maximum = getattr(self.backend, 'max_result_chars', getattr(self.backend, 'maximum', 6000))
                    projected = delivery_cost([*messages, *pending,
                        Message('tool', '\\' * maximum, tool_call_id=call.id)])
                    # El máximo configurado es un techo, no el tamaño obligatorio
                    # de cada resultado. Reducirlo antes de ejecutar permite
                    # investigar conservando TODOS los intentos de entrega.
                    if projected > self.budget.token_allowance and hasattr(self.backend, 'with_result_limit'):
                        low, high = 1600, maximum - 1
                        fitting = None
                        while low <= high:
                            middle = (low + high) // 2
                            cost = delivery_cost([*messages, *pending,
                                Message('tool', '\\' * middle, tool_call_id=call.id)])
                            if cost <= self.budget.token_allowance:
                                fitting = (middle, cost)
                                low = middle + 1
                            else:
                                high = middle - 1
                        if fitting is not None:
                            maximum, projected = fitting
                            execution_backend = self.backend.with_result_limit(maximum)
                    parent = getattr(self.budget, 'parent', self.budget)
                    fits = (not delivery_only and remaining_calls() >= reserved_attempts()
                            and self.budget.tool_calls + 1 + reserved_attempts() <= self.budget.limits.tool_calls
                            and parent.tool_calls + 1 + reserved_attempts() <= parent.limits.tool_calls
                            and projected <= self.budget.token_allowance)
                    if not fits:
                        delivery_only = True
                        message = Message('tool', canonical({'error': 'not_executed_budget',
                                          'executed': False}), tool_call_id=call.id)
                        messages.append(message)
                        call_ids.add(call.id)
                        log('tool_not_executed', call_id=call.id, tool_name=call.name, reason='delivery_reserve')
                        log('tool_result', call_id=call.id, message=message, latency_seconds=0, executed=False)
                        continue
                    if execution_backend is not self.backend:
                        log('tool_result_limit', call_id=call.id, tool_name=call.name,
                            max_result_chars=maximum, estimated_delivery_tokens=projected,
                            delivery_attempts_reserved=reserved_attempts())
                claimed = (self.budget.claim_terminal() if reserve_output and call.name == terminal
                           else self.budget.claim('tool'))
                if not claimed:
                    stopped = stopped or self.budget.exhausted() or "budget"
                    message = Message("tool", canonical({"error": stopped}), tool_call_id=call.id)
                    messages.append(message)
                    log("tool_result", call_id=call.id, message=message, latency_seconds=0)
                    if call.name == terminal:
                        record_attempt(call.arguments, response_channel, False, stopped)
                    continue
                started = time.monotonic()
                log("tool_call", call=call)
                diagnosis = None
                call_useful = False
                returned_ids = []
                removed = []
                try:
                    if not call.id or call.id in call_ids:
                        raise ValidationError("invalid_tool_call_id")
                    call_ids.add(call.id)
                    if call.name == terminal and empty_arguments(call.arguments):
                        raise ValidationError("argumentos vacíos o no decodificables")
                    arguments = parse_json(call.arguments)
                    if not isinstance(arguments, dict):
                        raise ValidationError("expected_object")
                    expected = next((spec for spec in active_specs if spec.name == call.name), None)
                    if expected is None:
                        raise ValidationError("tool: " + "un" + "known; allowed=" + ",".join(spec.name for spec in specs))
                    if call.name == terminal:
                        try:
                            diagnosis = validate(arguments, removed)
                        finally:
                            if removed:
                                ignored_fields.extend(removed)
                                log('ignored_fields', paths=removed)
                        channel = response_channel
                        record_attempt(call.arguments, channel, True, ignored=removed)
                        payload = {"accepted": True}
                        log("submission", submission_channel=channel, call_id=call.id)
                        if self.findings_limits is not None:
                            log("findings_support", unsupported=[
                                {"section": key, "index": i} for key in ("observations", "suspects")
                                for i, item in enumerate(diagnosis[key]) if not item["evidence_ids"]])
                    else:
                        _validate(arguments, expected.parameters)
                        if hasattr(self.backend, "validate_arguments"):
                            self.backend.validate_arguments(call.name, arguments)
                        if call.name not in {spec.name for spec in self.backend.specifications}:
                            raise ValidationError("unknown_tool")
                        timeout = self.budget.remaining_seconds
                        status, result = _bounded_call(
                            lambda: execution_backend.execute(call.name, arguments, timeout), timeout)
                        if status == "timeout":
                            self.budget.stop("tool_timeout")
                            stopped = "tool_timeout"
                            raise ValidationError("tool_timeout")
                        if status != "ok":
                            raise ValidationError("tool_execution_failed")
                        if not isinstance(result, ToolResult):
                            raise ValidationError("invalid_tool_result")
                        payload = asdict(result)
                        canonical(payload)  # Validar antes de autorizar IDs.
                        returned_ids = sorted({item.id for item in result.evidence})
                        useful = True
                        call_useful = True
                        # Solamente IDs del campo estructurado, nunca texto libre.
                        evidence_ids.update(item.id for item in result.evidence)
                        if isinstance(result.data, dict):
                            for record in result.data.get("records", []):
                                if record.get("evidence_id") in evidence_ids:
                                    records[record["evidence_id"]] = record
                except ValidationError as error:
                    payload = {"error": (validation_feedback(error, schema, call.arguments,
                                          self.options['validation_error_max_chars'], validate,
                                          ignore_unknown_fields=self.options['ignore_unknown_fields'])
                                          if call.name == terminal else str(error)[:480])}
                    if call.name == terminal:
                        # Código local sin enumeraciones, IDs ni valores del intento.
                        detail = str(error).split(': ', 1)[-1]
                        cause = detail.split(';', 1)[0].split('=', 1)[0].split(':', 1)[0]
                        record_attempt(call.arguments, response_channel, False, 'validation_error', cause, ignored=removed)
                    log("validation_error", call_id=call.id, error=payload["error"])
                except (TypeError, ValueError, AttributeError):
                    payload = {"error": "invalid_tool_request_or_result"}
                    log("validation_error", call_id=call.id, error="invalid_tool_request_or_result")
                if duplicate_key is not None:
                    identical_calls[duplicate_key] = returned_ids
                message = Message("tool", canonical(payload), tool_call_id=call.id)
                messages.append(message)
                log("tool_result", call_id=call.id, message=message,
                    latency_seconds=time.monotonic() - started)
                if diagnosis is not None:
                    accepted = accepted or diagnosis
                    failed_submissions = 0
                elif call_useful:
                    failed_submissions = 0
                elif call.name == terminal:
                    failed_submissions += 1
                    if failed_submissions >= self.options["max_consecutive_failed_submissions"]:
                        stopped = "submission_failed"
            if accepted is not None:
                return finish("submitted", accepted)
            no_progress = 0 if useful else no_progress + 1
            if failed_submissions >= self.options["max_consecutive_failed_submissions"]:
                return finish("submission_failed")
            if no_progress >= self.options["max_consecutive_no_progress"] and not delivery_only:
                return finish("no_progress")
            reason = stopped or self.budget.exhausted()
            if reason:
                return finish(reason)
