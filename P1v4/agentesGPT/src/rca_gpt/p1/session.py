"""Sesión de herramientas de un rol P1. Un rol, un caso, una auditoría propia.

Réplica deliberada de B1ToolSession (que no se modifica) con tres diferencias: el catálogo sale del
rol, la auditoría vive en private/p1/<rol>/mcp y el correlacionador dispone además de read_findings.
"""

from copy import deepcopy
from dataclasses import asdict
import threading
import time

from ..case import sanitize
from ..io import canonical
from ..offline import make_backend
from ..tools import ToolDenied, denial_message, topology_note
from .pool import FindingsPager, load_sealed_pool
from .prepare import audit_path, load_prepared_p1, session_limits
from .prompts import role_of, ronda_of, role_tools

READ_FINDINGS_DESCRIPTION = (
    "Lee los hallazgos validados de los especialistas y los registros originales que ellos citaron. El cursor es un "
    "desplazamiento de unidades, no un número de página: sigue next_cursor hasta que sea null; no "
    "adivines cursor+1. Repetir un cursor devuelve la misma página. "
    "Orden fijo: metrics, logs, traces, k8s. Solo los registros devueltos aquí autorizan citas.")


class RoleToolSession:
    def __init__(self, prepared, role, *, clock=time.monotonic):
        base = role_of(role)   # p1-0.4.0: `role` puede ser una instancia (logs.r1); la auditoría es de la instancia
        self.role = role
        self.root, self.config, self.snapshot, self.receipt = load_prepared_p1(prepared)
        self.names = tuple(role_tools(role))
        self.backend = make_backend(self.snapshot, role="p1_" + base, max_result_chars=self.config.max_result_chars)
        if tuple(self.backend.names) != tuple(n for n in self.names if n != "read_findings"):
            raise ValueError("Cambió el catálogo del rol en el runtime de referencia")
        self.pager = None
        if base == "rca":
            units, _, _ = load_sealed_pool(self.root, self.receipt, ronda_of(role))
            self.pager = FindingsPager(units, self.config.findings_page_chars)
        self.max_calls, self.timeout = session_limits(self.config, role)
        self.clock = clock
        self.started = clock()
        self.calls = 0
        self.records = {}
        self.lock = threading.Lock()
        self._audit = audit_path(self.root, role).open("x", encoding="utf-8", newline="\n")
        self.closed = False

    @property
    def specifications(self):
        specs = [deepcopy(asdict(spec)) for spec in self.backend.specifications]
        if self.pager is not None:
            specs.append({"name": "read_findings", "description": READ_FINDINGS_DESCRIPTION, "parameters": {
                "type": "object", "additionalProperties": False, "required": [],
                "properties": {"cursor": {"type": "integer", "minimum": 0, "maximum": self.pager.size}}}})
        return tuple(specs)

    def close(self):
        if not self.closed:
            self._audit.close()
            self.closed = True

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def _execute(self, name, arguments, remaining):
        if name == "list_services":
            return {"services": deepcopy(self.snapshot["services"]),
                    "availability": deepcopy(self.snapshot["availability"]), "citable_ids": []}
        if name == "get_topology":
            return {"topology": deepcopy(self.snapshot["topology"]), "citable_ids": [],
                    "note": topology_note(self.snapshot)}
        if name == "read_findings":
            response = self.pager.read(arguments)
            if sanitize(response) != response:
                raise ValueError("Respuesta requiere saneamiento")
            return response
        result = self.backend.execute(name, arguments, min(self.config.tool_timeout_seconds, remaining))
        response = deepcopy(result.data)
        returned = {r["evidence_id"]: r for r in response["records"]}
        if set(returned) != {e.id for e in result.evidence}:
            raise ValueError("Registro de evidencia inconsistente")
        response["citable_ids"] = sorted(returned)
        if sanitize(response) != response:
            raise ValueError("Respuesta requiere saneamiento")
        return response

    def call(self, name, arguments):
        with self.lock:
            if self.closed:
                raise ToolDenied("Sesión cerrada")
            self.calls += 1
            event = {"sequence": self.calls, "role": self.role, "case_id": self.snapshot["case_id"],
                     "tool": name, "arguments": deepcopy(arguments), "status": "denied"}
            try:
                if self.calls > self.max_calls:
                    raise ToolDenied("Presupuesto de herramientas agotado")
                remaining = self.timeout - (self.clock() - self.started)
                if remaining <= 0:
                    raise ToolDenied("Tiempo del caso agotado")
                if name not in self.names:
                    raise ToolDenied("Herramienta fuera de las capacidades del rol")
                if name == "read_findings":
                    try:
                        self.pager.validate(arguments)
                    except ValueError as error:
                        from ..legacy import ValidationError
                        raise ValidationError("parameters: " + str(error)) from None
                else:
                    self.backend.validate_arguments(name, arguments)
                response = self._execute(name, arguments, remaining)
                # read_findings es lectura local ya registrada en el pager: no se descarta a posteriori.
                if (name != "read_findings"
                        and self.clock() - self.started >= self.timeout
                        and response.get("citable_ids")):
                    raise ToolDenied("Tiempo del caso agotado")
                returned = {r["evidence_id"]: r for r in response.get("records", [])}
                for eid, record in returned.items():
                    if eid in self.records and self.records[eid] != record:
                        raise ValueError("Colisión de evidence_id")
                self.records.update(deepcopy(returned))
                event.update(status="delivered", response=deepcopy(response))
            except (ValueError, TimeoutError, TypeError, KeyError) as error:
                message = denial_message(error)
                event["reason"] = message
                self._audit.write(canonical(event) + "\n")
                self._audit.flush()
                raise ToolDenied(message) from None
            self._audit.write(canonical(event) + "\n")
            self._audit.flush()
            return response
