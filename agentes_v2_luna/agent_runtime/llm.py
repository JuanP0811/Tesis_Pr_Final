"""Contrato mínimo para clientes de modelos y doble de prueba determinista."""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Sequence


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any]


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: str  # JSON sin interpretar; la validación pertenece al runtime.
    # Solo en memoria. La serialización de auditoría usa únicamente metadatos.
    preserved_fields: dict[str, Any] = field(default_factory=dict, repr=False)
    preserve_field_names: tuple[str, ...] = field(default=(), repr=False)


@dataclass(frozen=True)
class Message:
    role: str
    content: str = ""
    tool_calls: tuple[ToolCall, ...] = ()
    tool_call_id: str | None = None
    reasoning: str | None = None


@dataclass(frozen=True)
class TokenUsage:
    input_tokens: int
    output_tokens: int

    def __post_init__(self) -> None:
        for value in (self.input_tokens, self.output_tokens):
            if type(value) is not int or value < 0:
                raise ValueError("Token usage must be nonnegative integers")

    @property
    def total(self) -> int:
        return self.input_tokens + self.output_tokens


@dataclass(frozen=True)
class LLMRequest:
    messages: tuple[Message, ...]
    tools: tuple[ToolSpec, ...]
    parameters: Mapping[str, Any]
    token_allowance: int  # Entrada + salida, no solamente generación.
    timeout_seconds: float


@dataclass(frozen=True)
class LLMResponse:
    model: str
    message: Message
    usage: TokenUsage
    usage_known: bool = True


class LLMClient(ABC):
    model: str
    case_policy = None

    def estimate_input_tokens(self, request: LLMRequest) -> int:
        from .provider import ApproxTokenCounter, request_payload
        return ApproxTokenCounter()(request_payload(self.model, request))

    def complete_with_events(self, request: LLMRequest, emit: Callable) -> LLMResponse:
        return self.complete(request)

    @abstractmethod
    def complete(self, request: LLMRequest) -> LLMResponse:
        """Respetar timeout y token_allowance; informar uso real entrada + salida."""

    def sanitize(self, text: str) -> str:
        """Eliminar secretos conocidos antes de persistir cualquier registro."""
        return text


class FakeLLM(LLMClient):
    def __init__(self, responses: Sequence[LLMResponse | Callable[[LLMRequest], LLMResponse]],
                 model: str = "fake-v0") -> None:
        self.model = model
        self._responses = iter(responses)
        self.requests: list[LLMRequest] = []

    def complete(self, request: LLMRequest) -> LLMResponse:
        self.requests.append(request)
        try:
            response = next(self._responses)
        except StopIteration:
            raise RuntimeError("FakeLLM script exhausted") from None
        return response(request) if callable(response) else response
