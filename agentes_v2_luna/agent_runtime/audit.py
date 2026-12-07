"""Registro JSONL con serialización canónica, hash y saneamiento previo a disco."""

import hashlib
import json
import threading
from collections import Counter
from dataclasses import fields, is_dataclass
from pathlib import Path
from typing import Callable
from .persistence import WriteTracker


def canonical(value: object) -> str:
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"),
                      allow_nan=False, default=lambda obj: audit_view(obj) if is_dataclass(obj) else str(obj))


def audit_view(value):
    """Proyección pública: nunca serializar ni hashear los valores opacos."""
    from .llm import ToolCall
    if is_dataclass(value):
        result = {f.name: audit_view(getattr(value, f.name)) for f in fields(value)
                  if not (isinstance(value, ToolCall)
                          and f.name in {"preserved_fields", "preserve_field_names"})}
        if isinstance(value, ToolCall) and value.preserve_field_names:
            result["preserved_field_metadata"] = {
                name: {"present": name in value.preserved_fields,
                       "size_chars": opaque_size(value.preserved_fields[name])
                       if name in value.preserved_fields else 0}
                for name in value.preserve_field_names}
        return result
    if isinstance(value, dict):
        return {key: audit_view(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [audit_view(item) for item in value]
    return value


def opaque_size(value):
    """Cadenas: caracteres sin comillas; otros JSON: representación compacta UTF-8."""
    return len(value) if isinstance(value, str) else len(json.dumps(
        value, ensure_ascii=False, separators=(",", ":"), allow_nan=False))


def prompt_hash(value: object) -> str:
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


def clean(value, sanitize):
    """Redacción recursiva compartida por auditoría, resultados y paquetes."""
    if is_dataclass(value):
        value = audit_view(value)
    if isinstance(value, str):
        return sanitize(value)
    if isinstance(value, dict):
        return {sanitize(str(key)): clean(item, sanitize) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [clean(item, sanitize) for item in value]
    if value is None or isinstance(value, (int, float, bool)):
        return value
    return sanitize(str(value))


class JsonlLogger:
    def __init__(self, path: str | Path, tracker=None) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()
        self.tracker = tracker if tracker is not None else WriteTracker()
        self._event_cursor = 0
        self.counts = Counter()

    @property
    def write_retries(self):
        return self.tracker.write_retries

    def write(self, event: dict, sanitize: Callable[[str], str]) -> None:
        # Sanear valores ANTES de serializar: también cubre claves con escapes JSON.
        with self._lock:
            def append():
                pending = self.tracker.events[self._event_cursor:]
                lines = [canonical(clean(item, sanitize)) for item in [*pending, event]]
                with self.path.open("a", encoding="utf-8") as stream:
                    stream.write('\n'.join(lines) + '\n')
                self._event_cursor = len(self.tracker.events)
            self.tracker.run(append, self.path)
            self.counts[event['event']] += 1
