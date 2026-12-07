"""Capacidades de B1 fijadas por el controlador y registro privado de entregas."""

from copy import deepcopy
from dataclasses import asdict
import threading
import time

from .case import B1_TOOLS, load_prepared, sanitize
from .io import canonical, scoped_file
from .offline import make_backend


class ToolDenied(ValueError):
    pass


def topology_note(snapshot):
    from .offline import TOPOLOGY_NOTE, is_offline_snapshot
    return TOPOLOGY_NOTE if is_offline_snapshot(snapshot) else "Topología declarada; no acredita actividad medida."


def denial_message(error):
    """Motivo visible para el agente: el de la denegación o el de validación de parámetros (texto propio del
    controlador, saneado). Cualquier otro error interno sigue siendo genérico: no se devuelven trazas ni rutas."""
    from .legacy import ValidationError
    if isinstance(error, ToolDenied):
        return str(error)
    if isinstance(error, ValidationError):
        try:
            return sanitize(str(error))[:480]
        except ValueError:
            pass
    return "Consulta inválida o no disponible"


class B1ToolSession:
    """Una sesión, un caso y un rol. No acepta rutas, casos ni roles del modelo.

    Solo registra IDs citables presentes en la respuesta devuelta. El registro
    acredita entrega al transporte, no lectura cognitiva del modelo.
    """

    def __init__(self, prepared, *, clock=time.monotonic):
        self.root, self.config, self.snapshot, self.receipt = load_prepared(prepared)
        self.backend = make_backend(self.snapshot, role="b1", max_result_chars=self.config.max_result_chars)
        if tuple(self.backend.names) != B1_TOOLS:
            raise ValueError("Cambió la lista B1 del runtime de referencia")
        self.clock = clock
        self.started = clock()
        self.calls = 0
        self.records = {}
        self.lock = threading.Lock()
        self._audit = scoped_file(self.root, "private/mcp/tool-audit.jsonl").open("x", encoding="utf-8", newline="\n")
        self.closed = False

    @property
    def specifications(self):
        return tuple(deepcopy(asdict(spec)) for spec in self.backend.specifications)

    def close(self):
        if not self.closed:
            self._audit.close()
            self.closed = True

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def call(self, name, arguments):
        with self.lock:
            if self.closed:
                raise ToolDenied("Sesión cerrada")
            self.calls += 1
            event = {"sequence": self.calls, "role": "b1", "case_id": self.snapshot["case_id"],
                     "tool": name, "arguments": deepcopy(arguments), "status": "denied"}
            try:
                if self.calls > self.config.max_tool_calls:
                    raise ToolDenied("Presupuesto de herramientas agotado")
                remaining = self.config.case_timeout_seconds - (self.clock() - self.started)
                if remaining <= 0:
                    raise ToolDenied("Tiempo del caso agotado")
                if name not in B1_TOOLS:
                    raise ToolDenied("Herramienta fuera de las capacidades B1")
                self.backend.validate_arguments(name, arguments)
                if name == "list_services":
                    response = {"services": deepcopy(self.snapshot["services"]),
                                "availability": deepcopy(self.snapshot["availability"]), "citable_ids": []}
                elif name == "get_topology":
                    response = {"topology": deepcopy(self.snapshot["topology"]), "citable_ids": [],
                                "note": topology_note(self.snapshot)}
                else:
                    result = self.backend.execute(name, arguments,
                                                  min(self.config.tool_timeout_seconds, remaining))
                    response = deepcopy(result.data)
                    returned = {r["evidence_id"]: r for r in response["records"]}
                    if set(returned) != {e.id for e in result.evidence}:
                        raise ValueError("Registro de evidencia inconsistente")
                    response["citable_ids"] = sorted(returned)
                    # Fallar si un futuro adaptador reintroduce metadatos privados.
                    if sanitize(response) != response:
                        raise ValueError("Respuesta requiere saneamiento")
                    for eid, record in returned.items():
                        if eid in self.records and self.records[eid] != record:
                            raise ValueError("Colisión de evidence_id")
                    if self.clock() - self.started >= self.config.case_timeout_seconds:
                        raise ToolDenied("Tiempo del caso agotado")
                    self.records.update(deepcopy(returned))
                event.update(status="delivered", response=deepcopy(response))
            except (ValueError, TimeoutError, TypeError, KeyError) as error:
                # No devolver trazas, rutas privadas ni mensajes internos del backend.
                message = denial_message(error)
                event["reason"] = message
                self._audit.write(canonical(event) + "\n")
                self._audit.flush()
                raise ToolDenied(message) from None
            self._audit.write(canonical(event) + "\n")
            self._audit.flush()
            return response
