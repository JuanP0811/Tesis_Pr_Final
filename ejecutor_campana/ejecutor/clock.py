"""Reloj inyectable: en produccion usa UTC real y time.sleep; en pruebas se
controla manualmente (sin esperas reales de horas)."""
from __future__ import annotations

import datetime
import time


class RealClock:
    def now(self) -> datetime.datetime:
        return datetime.datetime.now(datetime.timezone.utc)

    def sleep(self, seconds: float) -> None:
        if seconds > 0:
            time.sleep(seconds)


class FakeClock:
    def __init__(self, start: datetime.datetime | None = None):
        self._now = start or datetime.datetime(2030, 1, 1, tzinfo=datetime.timezone.utc)
        self.slept_total = 0.0
        self.sleep_calls: list[float] = []

    def now(self) -> datetime.datetime:
        return self._now

    def sleep(self, seconds: float) -> None:
        self.sleep_calls.append(seconds)
        self.slept_total += max(0.0, seconds)
        self._now = self._now + datetime.timedelta(seconds=max(0.0, seconds))

    def advance(self, seconds: float) -> None:
        self._now = self._now + datetime.timedelta(seconds=seconds)
