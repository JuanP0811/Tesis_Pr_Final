"""Interfaz de herramientas y backend de fixtures sintéticos en memoria."""

from abc import ABC, abstractmethod
from copy import deepcopy
from dataclasses import dataclass
from typing import Any, Mapping

from .llm import ToolSpec


@dataclass(frozen=True)
class Evidence:
    id: str
    data: Any

    def __post_init__(self) -> None:
        if not isinstance(self.id, str) or not self.id.strip():
            raise ValueError("Evidence needs a nonempty id")


@dataclass(frozen=True)
class ToolResult:
    evidence: tuple[Evidence, ...] = ()
    data: Any = None


class ToolBackend(ABC):
    @property
    @abstractmethod
    def specifications(self) -> tuple[ToolSpec, ...]:
        pass

    @abstractmethod
    def execute(self, name: str, arguments: dict, timeout_seconds: float) -> ToolResult:
        """Devolver evidencia explícita y respetar timeout_seconds."""


class FixtureBackend(ToolBackend):
    def __init__(self, fixtures: Mapping[str, ToolResult]) -> None:
        self._fixtures = deepcopy(dict(fixtures))
        self.calls: list[tuple[str, dict]] = []

    @property
    def specifications(self) -> tuple[ToolSpec, ...]:
        return (ToolSpec("read_fixture", "Read synthetic evidence by fixture id", {
            "type": "object", "additionalProperties": False,
            "required": ["fixture_id"],
            "properties": {"fixture_id": {"type": "string"}},
        }),)

    def execute(self, name: str, arguments: dict, timeout_seconds: float) -> ToolResult:
        if timeout_seconds <= 0:
            raise TimeoutError("Tool deadline reached")
        if name != "read_fixture" or set(arguments) != {"fixture_id"}:
            raise ValueError("Invalid fixture request")
        fixture_id = arguments["fixture_id"]
        if not isinstance(fixture_id, str) or fixture_id not in self._fixtures:
            raise ValueError("Identificador de fixture no reconocido")
        self.calls.append((name, deepcopy(arguments)))
        return deepcopy(self._fixtures[fixture_id])
