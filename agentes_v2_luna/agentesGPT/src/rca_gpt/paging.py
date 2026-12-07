"""Paginación de respuestas de herramientas (p1-0.3.2, defecto D2 de PREREGISTRO_ARREGLO_INFRA.md).

Antes, OnlineToolBackend._bound descartaba registros hasta que la respuesta cabía en max_result_chars. Eso
ocultaba información sin forma de pedir el resto. Ahora la consulta produce siempre la lista completa de
registros, con sus evidence_id calculados sin el cursor, y cada respuesta entrega una página que cabe en el
límite junto con `next_cursor`. Recorriendo los cursores se reciben todos los registros, sin duplicados.

Solo si un único registro no cabe por sí solo se aplica la reducción heredada a ese registro. Queda marcado
como truncado, igual que antes.

Sirve igual para los casos del exportador propio (OnlineToolBackend) y para RCAEval (OfflineParquetBackend).
"""

from copy import copy, deepcopy
from dataclasses import asdict

PAGED_TOOLS = ("query_metrics", "query_logs", "query_traces")
PAGE_NOTE = (" La respuesta se pagina: si page.next_cursor no es null, repite exactamente la misma consulta con "
             "cursor=next_cursor para recibir los registros siguientes. Ningún registro se descarta.")
UNLIMITED = 10 ** 12
SPLIT_MARGIN = 1500   # envoltura de página e identificador
# Con paginación, el tope de 100 plantillas ya no protege el tamaño de la respuesta y ocultaba plantillas raras
# (hasta 600 por servicio y fase en los casos del exportador propio). Se amplía; el valor por defecto sigue en 10.
MAX_GROUPS = 1000


def paged(base):
    """Subclase de un backend heredado con paginación por cursor en PAGED_TOOLS."""
    from .legacy import ToolResult, Evidence, ToolSpec, ValidationError, canonical

    class Paged(base):
        _page_cursor = 0

        @property
        def specifications(self):
            result = []
            for spec in super().specifications:
                parameters, description = deepcopy(spec.parameters), spec.description
                if spec.name in PAGED_TOOLS:
                    parameters["properties"]["cursor"] = {"type": "integer", "minimum": 0}
                    description += PAGE_NOTE
                if spec.name == "query_logs" and "max_groups" in parameters["properties"]:
                    parameters["properties"]["max_groups"]["maximum"] = MAX_GROUPS
                    description = description.replace("máximo 100", "máximo %d" % MAX_GROUPS).replace(
                        "hasta 100", "hasta %d" % MAX_GROUPS)
                result.append(ToolSpec(spec.name, description, parameters))
            return tuple(result)

        def _validate(self, name, args):
            if isinstance(args, dict) and "cursor" in args:
                if name not in PAGED_TOOLS:
                    raise ValueError("cursor no aplica a " + name)
                if type(args["cursor"]) is not int or args["cursor"] < 0:
                    raise ValueError("cursor: entero mayor o igual a 0")
            if name == "query_logs" and isinstance(args, dict) and "max_groups" in args:
                if type(args["max_groups"]) is not int or not 1 <= args["max_groups"] <= MAX_GROUPS:
                    raise ValueError("max_groups: entero entre 1 y %d" % MAX_GROUPS)
                args = {k: v for k, v in args.items() if k != "max_groups"}
            return super()._validate(name, args)

        def execute(self, name, arguments, timeout_seconds):
            arguments = dict(arguments) if isinstance(arguments, dict) else arguments
            cursor = 0
            if isinstance(arguments, dict) and "cursor" in arguments:
                self.validate_arguments(name, arguments)
                cursor = arguments.pop("cursor")
            self._page_cursor = cursor
            try:
                return super().execute(name, arguments, timeout_seconds)
            finally:
                self._page_cursor = 0

        def _split(self, record):
            """Divide un registro de logs del exportador propio (todas las plantillas en data.groups) en partes que
            caben en una página. Cada parte conserva el resto de los campos y declara qué parte es."""
            data = record.get("data")
            limit = self.max_result_chars - SPLIT_MARGIN
            if (record.get("source") != "logs" or not isinstance(data, dict) or not isinstance(data.get("groups"), list)
                    or len(data["groups"]) < 2 or len(canonical(record)) <= limit):
                return [record]
            parts, current = [], []
            for group in data["groups"]:
                trial = deepcopy(record)
                trial["data"]["groups"] = current + [group]
                if current and len(canonical(trial)) > limit:
                    parts.append(current)
                    current = []
                current.append(group)
            parts.append(current)
            result = []
            for index, groups in enumerate(parts, 1):
                part = deepcopy(record)
                part["data"]["groups"] = groups
                part["data"]["groups_part"] = {"part": index, "parts": len(parts)}
                part["caveats"] = list(part.get("caveats", [])) + [
                    "Plantillas repartidas en %d registros por tamaño; este es el %d." % (len(parts), index)]
                result.append(part)
            return result

        def _bound(self, name, args, records):
            if name not in PAGED_TOOLS:
                return super()._bound(name, args, records)
            cursor = self._page_cursor
            unlimited = copy(self)
            unlimited.max_result_chars = UNLIMITED
            records = [part for record in records for part in self._split(record)]
            records = list(base._bound(unlimited, name, args, records).data["records"])
            total = len(records)
            if cursor >= total:
                raise ValidationError("parameters: cursor fuera de rango; la consulta tiene %d registros" % total)

            def result(page, next_cursor):
                envelope = {"records": page, "truncated": any(r.get("truncated") for r in page),
                            "page": {"cursor": cursor, "returned": len(page), "total_records": total,
                                     "next_cursor": next_cursor}}
                if next_cursor is not None:
                    envelope["narrow_hint"] = "Hay más registros: repetir la consulta con cursor=%d." % next_cursor
                return ToolResult(tuple(Evidence(r["evidence_id"], None) for r in page), envelope)

            def size(value):
                return len(canonical(asdict(value)))

            page, index = [], cursor
            while index < total:
                following = index + 1 if index + 1 < total else None
                if size(result(page + [records[index]], following)) > self.max_result_chars:
                    break
                page.append(records[index])
                index += 1
            if not page:
                # Un registro que no cabe solo: reducción heredada, con margen para la envoltura de la página.
                margin = 600
                reducer = copy(self)
                reducer.max_result_chars = max(1600, self.max_result_chars - margin)
                page = list(base._bound(reducer, name, args, [deepcopy(records[cursor])]).data["records"])
                index = cursor + 1
            value = result(page, index if index < total else None)
            if size(value) > self.max_result_chars:
                raise ValueError("Página por encima de max_result_chars")
            return value

    Paged.__name__ = "Paged" + base.__name__
    return Paged
