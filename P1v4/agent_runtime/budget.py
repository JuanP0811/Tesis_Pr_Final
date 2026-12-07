"""Contador agregado, seguro entre hilos, que pertenece al caso."""

import math
import threading
import time
from dataclasses import dataclass
from typing import Callable


@dataclass(frozen=True)
class BudgetLimits:
    llm_calls: int
    tool_calls: int
    tokens: int
    seconds: float

    def __post_init__(self) -> None:
        for value in (self.llm_calls, self.tool_calls, self.tokens):
            if type(value) is not int or value < 0:
                raise ValueError("Count limits must be nonnegative integers")
        if isinstance(self.seconds, bool) or not isinstance(self.seconds, (int, float)):
            raise ValueError("Seconds must be a finite nonnegative number")
        if not math.isfinite(self.seconds) or self.seconds < 0:
            raise ValueError("Seconds must be a finite nonnegative number")


class CaseBudget:
    def __init__(self, case_id: str, limits: BudgetLimits,
                 clock: Callable[[], float] = time.monotonic, aggregate=None) -> None:
        self.case_id = case_id
        self.limits = limits
        self._clock = clock
        self._start = clock()
        self._lock = threading.RLock()
        # Serializar ejecuciones del mismo caso evita sobreasignación de tokens.
        self.run_lock = threading.RLock()
        self.llm_calls = 0
        self.tool_calls = 0
        self.tokens = 0
        self.measured_tokens = 0
        self.reserved_tokens = 0
        self.unknown_tokens_estimate = 0
        self.input_tokens = 0
        self.output_tokens = 0
        self.retries = 0
        self.empty_args_retries = 0
        self.usage_known = True
        self._client_policy = None
        self._failure: str | None = None
        self.aggregate = aggregate
        self.call_details = []

    @property
    def token_allowance(self):
        remaining = self.limits.tokens - self.tokens - self.unknown_tokens_estimate
        return min(remaining, self.aggregate.remaining_tokens) if self.aggregate else remaining

    def record_call(self, model, latency_seconds, status):
        self.call_details.append({"model": model, "latency_seconds": latency_seconds, "status": status})

    @property
    def remaining_seconds(self) -> float:
        remaining = max(0.0, self.limits.seconds - (self._clock() - self._start))
        return min(remaining, self.aggregate.remaining_seconds) if self.aggregate else remaining

    def exhausted(self) -> str | None:
        with self._lock:
            if self._failure:
                return self._failure
            if self.aggregate and self.aggregate.exhausted():
                return self.aggregate.exhausted()
            for name, used, maximum in (
                ("seconds", self._clock() - self._start, self.limits.seconds),
                ("llm_calls", self.llm_calls, self.limits.llm_calls),
                ("tool_calls", self.tool_calls, self.limits.tool_calls),
                ("tokens", self.tokens + self.unknown_tokens_estimate, self.limits.tokens),
            ):
                if used >= maximum:
                    return name
            return None

    def claim(self, kind: str) -> bool:
        with self._lock:
            if self.exhausted():
                return False
            if kind == "llm":
                self.llm_calls += 1
                if self.aggregate:
                    self.aggregate.totals["llm_calls"] += 1
            elif kind == "tool":
                self.tool_calls += 1
            else:
                raise ValueError("Operación de presupuesto no reconocida")
            return True

    def add_usage(self, input_tokens: int, output_tokens: int) -> None:
        with self._lock:
            self.input_tokens += input_tokens
            self.output_tokens += output_tokens
            self.tokens += input_tokens + output_tokens
            self.measured_tokens += input_tokens + output_tokens
            if self.aggregate:
                self.aggregate.totals["measured_tokens"] += input_tokens + output_tokens

    def claim_terminal(self):
        with self._lock:
            if self._failure or self.remaining_seconds <= 0 or self.token_allowance <= 0 or self.tool_calls >= self.limits.tool_calls:
                return False
            self.tool_calls += 1
            return True

    def reserve_tokens(self, tokens: int) -> None:
        with self._lock:
            self.tokens += tokens
            self.reserved_tokens += tokens
            if self.aggregate:
                self.aggregate.totals["reserved_tokens"] += tokens

    def release_tokens(self, tokens):
        with self._lock:
            self.tokens -= tokens
            self.reserved_tokens -= tokens
            if self.aggregate:
                self.aggregate.totals['reserved_tokens'] -= tokens

    def record_unknown(self, tokens):
        self.unknown_tokens_estimate += tokens
        self.usage_known = False
        if self.aggregate:
            self.aggregate.totals['unknown_tokens_estimate'] = self.aggregate.totals.get('unknown_tokens_estimate', 0) + tokens

    def stop(self, reason: str) -> None:
        with self._lock:
            self._failure = reason

    def bind_client_policy(self, policy: tuple | None) -> None:
        with self._lock:
            if policy is not None:
                if self._client_policy is not None and self._client_policy != policy:
                    raise ValueError("All agents of a case must use the same provider policy")
                self._client_policy = policy

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "llm_calls": self.llm_calls, "tool_calls": self.tool_calls,
                "tokens": self.tokens, "input_tokens": self.input_tokens,
                "measured_tokens": self.measured_tokens, "reserved_tokens": self.reserved_tokens,
                "output_tokens": self.output_tokens,
                "retries": self.retries, "empty_args_retries": self.empty_args_retries,
                "usage_known": self.usage_known,
                "unknown_tokens_estimate": self.unknown_tokens_estimate,
                "seconds": max(0.0, self._clock() - self._start),
                "exhausted": self.exhausted(),
            }


class AgentBudget:
    """Vista con sub-tope local; todos los cargos se hacen en el contador del caso."""

    def __init__(self, parent: CaseBudget, fraction: float):
        self.parent = parent
        self.case_id, self.run_lock = parent.case_id, parent.run_lock
        total = parent.limits
        self.limits = BudgetLimits(*(int(getattr(total, key) * fraction)
                                    for key in ("llm_calls", "tool_calls", "tokens")),
                                   total.seconds * fraction)
        self._baseline = parent.snapshot()
        self._start = parent._clock()
        self._failure = None

    def __getattr__(self, name):
        if name in {"llm_calls", "tool_calls", "tokens"}:
            return getattr(self.parent, name) - self._baseline[name]
        return getattr(self.parent, name)

    @property
    def token_allowance(self):
        unmeasured = self.parent.unknown_tokens_estimate - self._baseline['unknown_tokens_estimate']
        return min(self.limits.tokens - self.tokens - unmeasured, self.parent.token_allowance)

    @property
    def retries(self):
        return self.parent.retries

    @retries.setter
    def retries(self, value):
        self.parent.retries = value

    @property
    def empty_args_retries(self):
        return self.parent.empty_args_retries

    @empty_args_retries.setter
    def empty_args_retries(self, value):
        self.parent.empty_args_retries = value

    @property
    def usage_known(self):
        return self.parent.usage_known

    @usage_known.setter
    def usage_known(self, value):
        self.parent.usage_known = value

    @property
    def remaining_seconds(self):
        return min(self.parent.remaining_seconds,
                   max(0, self.limits.seconds - (self.parent._clock() - self._start)))

    def exhausted(self):
        reason = self.parent.exhausted() or self._failure
        if reason:
            return reason
        if self.remaining_seconds <= 0:
            return "subbudget_seconds"
        for name in ("llm_calls", "tool_calls", "tokens"):
            used = getattr(self, name)
            if name == 'tokens':
                used += self.parent.unknown_tokens_estimate - self._baseline['unknown_tokens_estimate']
            if used >= getattr(self.limits, name):
                return "subbudget_" + name
        return None

    def claim(self, kind):
        return not self.exhausted() and self.parent.claim(kind)

    def claim_terminal(self):
        return (not self._failure and self.remaining_seconds > 0
                and self.tool_calls < self.limits.tool_calls and self.parent.claim_terminal())

    def stop(self, reason):
        self._failure = reason

    def snapshot(self):
        snapshot = self.parent.snapshot()
        snapshot["subbudget"] = {"limits": self.limits.__dict__,
                                 "used": {k: getattr(self, k) for k in ("llm_calls", "tool_calls", "tokens")},
                                 "reason": self.exhausted()}
        return snapshot
