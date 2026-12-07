"""Tope serial del lote: cargos medidos y reservas separados, sin estimar costes."""

import math
import time


class BatchBudget:
    def __init__(self, limits, totals=None, clock=time.monotonic):
        required = {"max_total_tokens", "max_total_llm_calls", "max_total_seconds"}
        if set(limits) != required:
            raise ValueError("http requiere max_total_tokens, max_total_llm_calls y max_total_seconds")
        for key, value in limits.items():
            if (type(value) not in (int, float) or not math.isfinite(value) or value < 0
                    or (key != "max_total_seconds" and type(value) is not int)):
                raise ValueError("Topes globales inválidos")
        self.limits = dict(limits)
        self.totals = dict(totals or dict(measured_tokens=0, reserved_tokens=0,
                                        llm_calls=0, retries=0, seconds=0.0))
        self.clock, self.started = clock, None

    @property
    def seconds(self):
        return self.totals["seconds"] + (self.clock() - self.started if self.started is not None else 0)

    @property
    def remaining_tokens(self):
        return max(0, self.limits["max_total_tokens"] - self.totals["measured_tokens"] - self.totals["reserved_tokens"] - self.totals.get('unknown_tokens_estimate', 0))

    @property
    def remaining_seconds(self):
        return max(0, self.limits["max_total_seconds"] - self.seconds)

    def exhausted(self):
        for key, remaining in (("max_total_tokens", self.remaining_tokens),
                               ("max_total_llm_calls", self.limits["max_total_llm_calls"] - self.totals["llm_calls"]),
                               ("max_total_seconds", self.remaining_seconds)):
            if remaining <= 0:
                return key
        return None

    def begin(self):
        self.started = self.clock()

    def end(self):
        self.totals["seconds"] = self.seconds
        self.started = None

    def snapshot(self):
        return {**self.totals, "seconds": self.seconds}
