"""Adaptador chat completions; transporte, reloj y esperas sustituibles en pruebas."""

import json
import math
import os
import random
import time
import threading
from copy import deepcopy
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Callable

from .llm import LLMClient, LLMRequest, LLMResponse, Message, TokenUsage, ToolCall


class ProviderError(RuntimeError):
    def __init__(self, message="Provider request failed", tokens_reserved=None, reason=None,
                 http_status=None, error_class="provider"):
        super().__init__(message)
        self.tokens_reserved = tokens_reserved
        self.reason = reason
        self.http_status = http_status
        self.error_class = error_class


def http_error_class(status):
    if status in (401, 403):
        return "auth"
    if status == 404:
        return "not_found"
    if status == 429:
        return "rate_limit"
    if 500 <= status <= 599:
        return "server"
    if 400 <= status <= 499:
        return "bad_request"
    return "http"


class ApproxTokenCounter:
    """APROXIMADO: ceil(caracteres JSON / ratio), no un tokenizador real."""

    def __init__(self, characters_per_token: float = 3) -> None:
        if (isinstance(characters_per_token, bool)
                or not math.isfinite(characters_per_token) or characters_per_token <= 0):
            raise ValueError("Invalid characters per token")
        self.characters_per_token = characters_per_token

    def __call__(self, payload: dict) -> int:
        return math.ceil(len(json.dumps(payload, ensure_ascii=False)) / self.characters_per_token)


def request_payload(model, request):
    messages = []
    for message in request.messages:
        item = {"role": message.role, "content": message.content}
        if message.tool_call_id is not None:
            item["tool_call_id"] = message.tool_call_id
        if message.tool_calls:
            item["tool_calls"] = [{"id": c.id, "type": "function", "function": {
                "name": c.name, "arguments": c.arguments}, **deepcopy(c.preserved_fields)}
                for c in message.tool_calls]
        messages.append(item)
    return {"model": model, "messages": messages, "tools": [
        {"type": "function", "function": {"name": t.name, "description": t.description,
         "parameters": t.parameters}} for t in request.tools], **request.parameters}


class HTTPProviderClient(LLMClient):
    def __init__(self, model: str, endpoint: str,
                 count_input_tokens: Callable[[dict], int] | None = None,
                 key_env: str = "LLM_API_KEY", *, max_retries: int = 4,
                 retry_base_seconds: float = 1, retry_cap_seconds: float = 30,
                 failed_request_tokens_policy: str = "input_estimate",
                 output_limit_parameter: str = "max_tokens",
                  allowed_parameters: tuple[str, ...] = (
                     "temperature", "top_p", "seed", "parallel_tool_calls",
                      "chat_template_kwargs", "tool_choice"),
                  preserve_tool_call_fields: list[str] | tuple[str, ...] = (),
                 transport=None, sleep=time.sleep, clock=time.monotonic,
                 jitter=random.random) -> None:
        if not isinstance(model, str) or not model.strip():
            raise ProviderError("Modelo no definido")
        if not isinstance(endpoint, str):
            raise ProviderError("Invalid HTTPS endpoint")
        parsed = urllib.parse.urlsplit(endpoint)
        if (parsed.scheme != "https" or not parsed.hostname or parsed.username
                or parsed.password or parsed.query or parsed.fragment):
            raise ProviderError("Invalid HTTPS endpoint")
        if type(max_retries) is not int or max_retries < 0:
            raise ValueError("Invalid retry count")
        for value in (retry_base_seconds, retry_cap_seconds):
            if isinstance(value, bool) or not math.isfinite(value) or value < 0:
                raise ValueError("Invalid retry delay")
        if failed_request_tokens_policy not in {"zero", "input_estimate", "all"}:
            raise ValueError("Invalid failed request tokens policy")
        if output_limit_parameter not in {"max_tokens", "max_completion_tokens"}:
            raise ValueError("Invalid output limit parameter")
        if set(allowed_parameters) & {"model", "messages", "tools", "max_tokens",
                                      "max_completion_tokens", "headers", "authorization", "api_key"}:
            raise ValueError("Reserved model parameters")
        validate_preserved_fields(preserve_tool_call_fields)
        secret = os.environ.get(key_env)
        if not secret or not secret.strip():
            raise ProviderError("Provider credential unavailable")
        self.__secret = secret
        self.model, self._endpoint = model, endpoint
        self._count_input_tokens = count_input_tokens or ApproxTokenCounter()
        self.max_retries = max_retries
        self.retry_base_seconds, self.retry_cap_seconds = retry_base_seconds, retry_cap_seconds
        self.failed_request_tokens_policy = failed_request_tokens_policy
        self.output_limit_parameter = output_limit_parameter
        self.allowed_parameters = frozenset(allowed_parameters)
        self.preserve_tool_call_fields = tuple(preserve_tool_call_fields)
        self._transport, self._sleep, self._clock, self._jitter = transport, sleep, clock, jitter
        self.case_policy = (max_retries, retry_base_seconds, retry_cap_seconds,
                            failed_request_tokens_policy)
        self._events = threading.local()

    def sanitize(self, text: str) -> str:
        variants = {self.__secret, json.dumps(self.__secret)[1:-1],
                    json.dumps(self.__secret, ensure_ascii=False)[1:-1]}
        for value in sorted(variants, key=len, reverse=True):
            text = text.replace(value, "[REDACTED]")
        return text

    def complete(self, request: LLMRequest) -> LLMResponse:
        return self._safe_complete(request, getattr(self._events, "emit", lambda event: None))

    def estimate_input_tokens(self, request):
        return self._count_input_tokens(request_payload(self.model, request))

    def complete_with_events(self, request: LLMRequest, emit: Callable) -> LLMResponse:
        self._events.emit = emit
        try:
            return self.complete(request)
        finally:
            del self._events.emit

    def _safe_complete(self, request: LLMRequest, emit: Callable) -> LLMResponse:
        reserved = None
        reason = None
        http_status, error_class = None, "provider"
        try:
            return self._complete(request, emit)
        except ProviderError as error:
            reserved = error.tokens_reserved
            reason = error.reason
            http_status, error_class = error.http_status, error.error_class
        except Exception:
            pass
        # Fuera del except: no conservar texto externo en __context__.
        raise ProviderError(tokens_reserved=reserved, reason=reason,
                            http_status=http_status, error_class=error_class) from None

    def _complete(self, request: LLMRequest, emit: Callable) -> LLMResponse:
        deadline = self._clock() + request.timeout_seconds
        if set(request.parameters) - self.allowed_parameters:
            raise ProviderError("Unsupported model parameters")
        payload = request_payload(self.model, request)
        input_tokens = self._count_input_tokens(payload)
        if type(input_tokens) is not int or input_tokens < 0:
            raise ProviderError("Invalid token count")

        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, req, fp, code, msg, headers, newurl):
                return None

        remaining = request.token_allowance
        opener = None
        for attempt in range(self.max_retries + 1):
            if remaining <= input_tokens:
                raise ProviderError(tokens_reserved=0, reason="token_allowance_insufficient")
            payload[self.output_limit_parameter] = remaining - input_tokens
            http_request = urllib.request.Request(
                self._endpoint, data=json.dumps(payload).encode("utf-8"),
                headers={"Authorization": "Bearer " + self.__secret,
                         "Content-Type": "application/json"}, method="POST")
            code, retry_after, failed = None, None, False
            http_status, error_class = None, None
            try:
                if opener is None:
                    opener = self._transport or urllib.request.build_opener(NoRedirect)
                timeout = min(request.timeout_seconds, deadline - self._clock())
                if timeout <= 0:
                    raise ProviderError(tokens_reserved=0, error_class="timeout")
                with opener.open(http_request, timeout=timeout) as stream:
                    data = json.load(stream)
            except urllib.error.HTTPError as error:
                failed = True
                http_status, error_class = error.code, http_error_class(error.code)
                code = "http_429" if error.code == 429 else "http_5xx" if 500 <= error.code <= 599 else "http_error"
                retry_after = error.headers.get("Retry-After") if error.headers else None
                error.close()
            except (TimeoutError, ConnectionError, urllib.error.URLError, OSError) as error:
                failed, code = True, "transport_error"
                error_class = ("timeout" if isinstance(error, TimeoutError)
                               or isinstance(getattr(error, "reason", None), TimeoutError) else "network")
            if not failed:
                item = data["choices"][0]["message"]
                usage = data.get("usage")
                calls = tuple(ToolCall(call["id"], call["function"]["name"],
                                       call["function"]["arguments"],
                                       {name: deepcopy(call[name]) for name in self.preserve_tool_call_fields
                                        if name in call}, self.preserve_tool_call_fields)
                              for call in item.get("tool_calls", []))
                return LLMResponse(data["model"], Message("assistant", item.get("content") or "", calls,
                    reasoning=item.get("reasoning_content") or item.get("reasoning")),
                    TokenUsage(usage["prompt_tokens"], usage["completion_tokens"])
                    if usage is not None else TokenUsage(remaining, 0), usage is not None)
            # Cada intento fallido se contabiliza, también antes de un éxito.
            policy = self.failed_request_tokens_policy
            reservation = (0 if policy == "zero" else min(input_tokens, remaining)
                           if policy == "input_estimate" else remaining)
            remaining -= reservation
            emit({"event": "llm_failed_attempt", "code": code,
                  "http_status": http_status, "error_class": error_class,
                  "tokens_reserved": reservation, "usage_known": False})
            if attempt == self.max_retries or code == "http_error":
                raise ProviderError(tokens_reserved=0, http_status=http_status, error_class=error_class)
            if remaining <= input_tokens:
                raise ProviderError(tokens_reserved=0, reason="token_allowance_insufficient",
                                    http_status=http_status, error_class=error_class)
            delay = min(self.retry_cap_seconds,
                        self.retry_base_seconds * 2 ** min(attempt, 30) * (1 + self._jitter()))
            if retry_after is not None:
                try:
                    parsed_delay = float(retry_after)
                except ValueError:
                    try:
                        parsed_delay = (parsedate_to_datetime(retry_after) - datetime.now(timezone.utc)).total_seconds()
                    except (ValueError, TypeError, OverflowError):
                        parsed_delay = 0
                if math.isfinite(parsed_delay):
                    delay = max(delay, parsed_delay)
            if delay >= deadline - self._clock():
                raise ProviderError(tokens_reserved=0, http_status=http_status, error_class=error_class)
            self._sleep(delay)
            emit({"event": "llm_retry", "code": code,
                  "wait_seconds": delay, "attempt": attempt + 1})


def validate_preserved_fields(names):
    if (not isinstance(names, (list, tuple))
            or any(not isinstance(name, str) or not name.strip() for name in names)
            or len(names) != len(set(names))
            or set(names) & {"id", "type", "function"}):
        raise ValueError("preserve_tool_call_fields requiere nombres adicionales únicos")
