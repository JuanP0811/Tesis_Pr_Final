"""Runtime de agentes independiente del proveedor, sin dependencias externas."""

from .llm import FakeLLM, LLMClient, LLMRequest, LLMResponse, Message, TokenUsage, ToolCall, ToolSpec
from .budget import BudgetLimits, CaseBudget
from .runtime import Agent, RunResult
from .tools import Evidence, FixtureBackend, ToolBackend, ToolResult
from .audit import JsonlLogger
from .diagnosis import DiagnosisPolicy
from .provider import ApproxTokenCounter, HTTPProviderClient

__version__ = "0.17.2"

__all__ = [
    "Agent", "BudgetLimits", "CaseBudget", "Evidence", "FakeLLM", "FixtureBackend",
    "JsonlLogger", "LLMClient", "LLMRequest", "LLMResponse", "Message", "RunResult",
    "TokenUsage", "ToolBackend", "ToolCall", "ToolResult", "ToolSpec",
    "DiagnosisPolicy", "ApproxTokenCounter", "HTTPProviderClient",
]
