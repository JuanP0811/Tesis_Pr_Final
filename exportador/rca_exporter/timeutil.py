"""Utilidades de tiempo (todo en UTC)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional

from .constants import PHASE_POST, PHASE_PRE


def parse_utc(value: str) -> datetime:
    """Parsea ISO-8601. Exige zona horaria explicita (Z o +00:00) para evitar ambiguedad."""
    v = value.strip()
    if v.endswith("Z") or v.endswith("z"):
        v = v[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(v)
    except ValueError as exc:
        raise ValueError(f"Timestamp invalido {value!r}; use ISO-8601 UTC, ej. 2026-01-01T00:00:00Z") from exc
    if dt.tzinfo is None:
        raise ValueError(f"Timestamp sin zona horaria {value!r}; agregue 'Z' (UTC)")
    return dt.astimezone(timezone.utc)


def iso(dt: datetime) -> str:
    dt = dt.astimezone(timezone.utc)
    if dt.microsecond:
        return dt.strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def iso_from_ns(ns: int) -> str:
    sec, rem = divmod(int(ns), 1_000_000_000)
    base = datetime.fromtimestamp(sec, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
    return f"{base}.{rem:09d}Z"


def to_epoch(dt: datetime) -> float:
    return dt.timestamp()


_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def to_us(dt: datetime) -> int:
    """Microsegundos desde epoch, con aritmetica entera exacta."""
    d = dt.astimezone(timezone.utc) - _EPOCH
    return (d.days * 86400 + d.seconds) * 1_000_000 + d.microseconds


def to_ns(dt: datetime) -> int:
    return to_us(dt) * 1000


@dataclass(frozen=True)
class Window:
    t_inject: datetime
    pre_seconds: int
    post_seconds: int

    @property
    def start(self) -> datetime:
        return self.t_inject - timedelta(seconds=self.pre_seconds)

    @property
    def end(self) -> datetime:
        return self.t_inject + timedelta(seconds=self.post_seconds)

    def phase_of_epoch(self, ts: float) -> Optional[str]:
        """PRE = [start, t_inject); POST = [t_inject, end]. None si fuera."""
        s, t, e = to_epoch(self.start), to_epoch(self.t_inject), to_epoch(self.end)
        if s <= ts < t:
            return PHASE_PRE
        if t <= ts <= e:
            return PHASE_POST
        return None

    def as_dict(self) -> dict:
        return {
            "start": iso(self.start),
            "t_inject": iso(self.t_inject),
            "end": iso(self.end),
            "pre_seconds": self.pre_seconds,
            "post_seconds": self.post_seconds,
            "phase_convention": "PRE=[start, t_inject) ; POST=[t_inject, end]",
        }
