"""Lectura restrictiva de eventos Codex; no confunde JSONL con diagnóstico final."""

import re

from .case import B1_TOOLS
from .io import parse_json


RECONNECT = re.compile(r"^Reconnecting\.\.\. \d+/\d+ \(")


def transient_reconnect(event):
    """¿Es el aviso transitorio de reconexión de Codex 0.167.2 ("Reconnecting... 2/5 (...)")?"""
    return isinstance(event.get("message"), str) and RECONNECT.match(event["message"]) is not None


class CodexEvents:
    def __init__(self, requested_model):
        self.requested_model = requested_model
        self.thread_id = None
        self.completed = False
        self.turns_started = 0
        self.usage = None
        self.model_reported = None
        self.mcp_items = set()
        self.startup_warnings = []
        self.transient_reconnects = 0

    def feed(self, line):
        event = parse_json(line)
        if not isinstance(event, dict):
            raise ValueError("Evento Codex inválido")
        kind = event.get("type")
        model = event.get("model")
        if model is not None:
            if model != self.requested_model:
                raise ValueError("Codex notificó otro modelo; no se permite sustitución")
            self.model_reported = model
        if kind == "thread.started":
            if self.thread_id is not None or not isinstance(event.get("thread_id"), str):
                raise ValueError("Más de una sesión Codex o identificador ausente")
            self.thread_id = event["thread_id"]
        elif kind == "turn.started":
            self.turns_started += 1
            if self.turns_started != 1:
                raise ValueError("Este piloto solo admite una ejecución de un agente")
        elif kind == "turn.completed":
            if self.completed:
                raise ValueError("Evento de finalización duplicado")
            usage = event.get("usage")
            if not isinstance(usage, dict):
                raise ValueError("Evento de consumo ausente")
            for field in ("input_tokens", "cached_input_tokens", "output_tokens"):
                if type(usage.get(field)) is not int or usage[field] < 0:
                    raise ValueError("Consumo de tokens inválido")
            if usage["cached_input_tokens"] > usage["input_tokens"]:
                raise ValueError("Conteo de caché inconsistente")
            self.usage = usage
            self.completed = True
        elif kind == "error" and transient_reconnect(event):
            # Aviso de reintento de Codex (p. ej. alta demanda): Codex reintenta por su cuenta. Si agota los
            # reintentos, emite turn.failed o termina con error y la sesión falla por esa vía.
            self.transient_reconnects += 1
        elif kind in ("turn.failed", "error"):
            raise ValueError("Codex notificó un error; consultar los registros privados")
        elif kind in ("item.started", "item.updated", "item.completed"):
            item = event.get("item", {})
            item_type = item.get("type")
            if (item_type == "error" and self.turns_started == 0
                    and item.get("message", "").startswith("Under-development features enabled: code_mode, skip_host_skill_discovery.")):
                # Codex 0.167.2 serializa este aviso informativo como item.error.
                # No es una llamada de herramienta. No aceptar otros errores.
                self.startup_warnings.append(item["message"])
                return
            if item_type == "error":
                raise ValueError("Codex notificó un error de arranque/ejecución: " + item.get("message", "sin detalle"))
            if item_type == "mcp_tool_call":
                if item.get("server") != "tesis_b1" or item.get("tool") not in B1_TOOLS:
                    raise ValueError("Llamada fuera de las capacidades autorizadas B1")
                if not isinstance(item.get("id"), str):
                    raise ValueError("Llamada MCP sin identificador")
                self.mcp_items.add(item["id"])
            elif item_type not in ("agent_message", "reasoning", "plan_update"):
                # Incluye shell, archivos, web, subagentes y futuras capacidades
                # desconocidas: abortar, no aceptarlas por compatibilidad implícita.
                raise ValueError("Codex utilizó una capacidad no autorizada")
        else:
            raise ValueError("Formato de evento Codex no validado para este lanzador")

    def finish(self):
        if self.thread_id is None or self.turns_started != 1 or not self.completed:
            raise ValueError("Ejecución Codex incompleta")
        return {"thread_id": self.thread_id, "model_requested": self.requested_model,
                "model_reported": self.model_reported, "usage": self.usage,
                "startup_warning_count": len(self.startup_warnings),
                "transient_reconnects": self.transient_reconnects,
                "mcp_tool_calls_observed": len(self.mcp_items)}
