"""Hallazgos de especialistas, pool sellado y lectura paginada para el correlacionador.

El pool se arma en el controlador: los registros originales salen de la auditoría MCP de cada
especialista (nunca de texto del modelo) y los hallazgos del modelo se validan contra lo que ese
especialista realmente recibió. Un especialista sin entrega válida queda marcado como forzado.
"""

from copy import deepcopy
from jsonschema import Draft202012Validator

from ..case import sanitize
from ..io import canonical, parse_json, read_json, scoped_file, sha256, write_new
from .prepare import audit_path, load_prepared_p1, specialized_findings_schema
from .prompts import SPECIALISTS

SECTIONS = ("observations", "suspects", "missing_signals")
FINDING_ORIGIN = "specialist_model_output_untrusted"
CONTROLLER_ORIGIN = "controller_note"
POOL_FILE = "private/p1/pool/pool.json"
SEAL_FILE = "private/p1/pool/pool-seal.json"
LIMITS = {"observations": 20, "suspects": 10, "missing_signals": 20}
CALL_ORIGINS = ("calls_to", "calls_from")


def read_audit(root, role, case_id):
    """Eventos de auditoría de un rol; devuelve [] si la sesión nunca arrancó."""
    path = audit_path(root, role)
    if not path.exists():
        return []
    events = []
    for sequence, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        event = parse_json(line)
        if event["sequence"] != sequence or event["case_id"] != case_id or event["role"] != role:
            raise ValueError("Auditoría inconsistente")
        events.append(event)
    return events


def delivered_records(events):
    """Registros entregados, en orden de primera entrega; los duplicados idénticos se fusionan."""
    records = {}
    for event in events:
        if event["status"] != "delivered":
            continue
        response = event["response"]
        returned = {r["evidence_id"]: r for r in response.get("records", [])}
        if set(response["citable_ids"]) != set(returned):
            raise ValueError("Auditoría de citas inconsistente")
        for eid, record in returned.items():
            if eid in records and canonical(records[eid]) != canonical(record):
                raise ValueError("Colisión de evidencia en auditoría")
            records.setdefault(eid, record)
    return records


def validate_findings(findings, services, observed):
    """Esquema estricto con enumeración de servicios, citas observadas y saneamiento (entrega completa)."""
    validator = Draft202012Validator(specialized_findings_schema(services))
    errors = sorted(validator.iter_errors(findings), key=lambda e: list(e.path))
    if errors:
        raise ValueError("Hallazgos fuera de esquema: " + errors[0].message[:200])
    for item in findings["observations"] + findings["suspects"]:
        unobserved = set(item["evidence_ids"]) - set(observed)
        if unobserved:
            raise ValueError("Hallazgos citan IDs no recibidos por el especialista: " + ", ".join(sorted(unobserved)[:5]))
    if sanitize(findings) != findings:
        raise ValueError("Hallazgos requieren saneamiento")
    return findings


def filter_findings(findings, services, observed):
    """A2 (PREREGISTRO_ARREGLO_INFRA): descarta solo los elementos inválidos y conserva el resto.

    Un elemento es inválido si sale del esquema, cita IDs que el especialista no recibió o requiere saneamiento.
    La entrega completa solo se rechaza (ValueError) si no es un objeto con las tres secciones o si tiene un error
    de esquema fuera de un elemento. Devuelve (hallazgos_validos, {sección: [motivos]}).
    """
    if not isinstance(findings, dict) or set(findings) != set(SECTIONS) or not all(
            isinstance(findings[section], list) for section in SECTIONS):
        raise ValueError("Entrega sin las secciones observations, suspects y missing_signals")
    findings = deepcopy(findings)
    dropped = {}

    def drop(section, index, reason):
        dropped.setdefault(section, {}).setdefault(index, reason[:200])

    for section in ("observations", "suspects"):
        for index, item in enumerate(findings[section]):
            if isinstance(item, dict) and isinstance(item.get("evidence_ids"), list):
                unobserved = sorted({e for e in item["evidence_ids"] if isinstance(e, str)} - set(observed))
                if unobserved:
                    drop(section, index, "cita IDs no recibidos: " + ", ".join(unobserved[:5]))
    for section in SECTIONS:
        for index, item in enumerate(findings[section]):
            try:
                if sanitize(item) != item:
                    drop(section, index, "requiere saneamiento")
            except ValueError as error:
                drop(section, index, str(error))
    validator = Draft202012Validator(specialized_findings_schema(services))
    for error in validator.iter_errors(findings):
        path = list(error.path)
        if len(path) >= 2 and path[0] in SECTIONS and isinstance(path[1], int):
            drop(path[0], path[1], "fuera de esquema: " + error.message)
        else:
            raise ValueError("Hallazgos fuera de esquema: " + error.message[:200])
    for section, indexes in dropped.items():
        findings[section] = [item for i, item in enumerate(findings[section]) if i not in indexes]
    validate_findings(findings, services, observed)
    return findings, {section: [indexes[i] for i in sorted(indexes)] for section, indexes in sorted(dropped.items())}


def trim_findings(findings):
    """Recorta las listas que exceden su tope en lugar de descartar toda la entrega del especialista.

    Los sospechosos se recortan por su orden (el especialista los ordena por solidez). En observaciones se
    conservan primero las que comparten evidencia con algún sospechoso conservado y luego las demás en su
    orden; el resultado mantiene el orden original. Devuelve (hallazgos, {sección: elementos recortados}).
    """
    trimmed = {}
    if not isinstance(findings, dict):
        return findings, trimmed
    for section in ("suspects", "missing_signals"):
        items = findings.get(section)
        if isinstance(items, list) and len(items) > LIMITS[section]:
            trimmed[section] = len(items) - LIMITS[section]
            findings[section] = items[:LIMITS[section]]
    items = findings.get("observations")
    if isinstance(items, list) and len(items) > LIMITS["observations"]:
        backed = {eid for s in findings.get("suspects") or [] if isinstance(s, dict)
                  for eid in s.get("evidence_ids") or []}
        linked = [i for i, o in enumerate(items) if isinstance(o, dict) and backed & set(o.get("evidence_ids") or [])]
        others = [i for i in range(len(items)) if i not in set(linked)]
        keep = set((linked + others)[:LIMITS["observations"]])
        trimmed["observations"] = len(items) - LIMITS["observations"]
        findings["observations"] = [o for i, o in enumerate(items) if i in keep]
    return findings, trimmed


def call_counterparts(role, findings):
    """Contrapartes de llamada: el otro extremo de cada sospechoso calls_to/calls_from que la fuente no propuso.

    Una señal vista en una llamada no distingue entre los dos extremos; el controlador agrega el otro extremo
    como candidato a evaluar, con la misma evidencia del sospechoso que lo origina.
    """
    proposed = {s["service"] for s in findings["suspects"]}
    units, added = [], set()
    for suspect in findings["suspects"]:
        other = suspect.get("related_service")
        if suspect["signal_origin"] not in CALL_ORIGINS or other is None or other in proposed or other in added:
            continue
        added.add(other)
        units.append(("finding", {"role": role, "section": "call_counterparts", "origin": CONTROLLER_ORIGIN,
                                  "value": {"service": other, "counterpart_of": suspect["service"],
                                            "signal_origin": suspect["signal_origin"],
                                            "evidence_ids": list(suspect["evidence_ids"])}}))
    return units


def build_pool(prepared, outcomes):
    """Congela el pool. `outcomes[rol]` = {"status": "completed"|"failed", "findings": obj|None, "reason": str|None}.

    Devuelve el resumen del pool. Falla si ya existe un pool o si falta un rol: el pool se sella una vez.
    """
    root, config, snapshot, receipt = load_prepared_p1(prepared)
    if set(outcomes) != set(SPECIALISTS):
        raise ValueError("Faltan resultados de especialistas")
    if scoped_file(root, POOL_FILE).exists():
        raise ValueError("El pool ya fue sellado")
    # Variante B (decisión 7, 2026-11-15): el correlacionador recibe los hallazgos de los especialistas y,
    # de los registros originales, solo los que algún hallazgo validado cita. El resto queda en la auditoría.
    units, roles, seen = [], {}, {}
    validated, delivered_by_role, reasons, trims, discards, skipped = {}, {}, {}, {}, {}, {}
    for role in SPECIALISTS:
        events = read_audit(root, role, snapshot["case_id"])
        records = delivered_records(events)
        outcome = outcomes[role]
        findings, reason, trimmed, dropped = None, None, {}, {}
        if outcome.get("status") == "completed":
            try:
                candidate, trimmed = trim_findings(deepcopy(outcome.get("findings")))
                findings, dropped = filter_findings(candidate, snapshot["services"], records)
            except (ValueError, TypeError, KeyError) as error:
                reason = "findings_invalid: " + str(error)[:200]
        else:
            reason = str(outcome.get("reason") or "session_failed")[:200]
        validated[role], delivered_by_role[role], reasons[role] = findings, (events, records), reason
        trims[role] = trimmed if findings is not None else {}
        discards[role] = dropped if findings is not None else {}
        skipped[role] = outcome.get("status") == "skipped"
    cited = {eid for findings in validated.values() if findings
             for item in findings["observations"] + findings["suspects"] for eid in item["evidence_ids"]}
    for role in SPECIALISTS:
        events, records = delivered_by_role[role]
        findings, reason = validated[role], reasons[role]
        forced = findings is None and not skipped[role]
        if findings is None:
            findings = {section: [] for section in SECTIONS}
        for section in SECTIONS:
            for item in findings[section]:
                units.append(("finding", {"role": role, "section": section, "value": item, "origin": FINDING_ORIGIN}))
        if skipped[role]:
            units.append(("finding", {"role": role, "section": "missing_signals", "origin": CONTROLLER_ORIGIN,
                "value": "La fuente de %s no se recolectó en este conjunto de datos para ninguna entidad; el "
                         "especialista no se lanzó. Su ausencia no es evidencia de normalidad." % role}))
        elif forced:
            units.append(("finding", {"role": role, "section": "missing_signals", "origin": CONTROLLER_ORIGIN,
                "value": "El especialista de %s no completó una entrega válida; su fuente no debe tratarse como normal." % role}))
        else:
            units.extend(call_counterparts(role, findings))
        if discards[role]:
            detail = ", ".join("%d de %s" % (len(v), k) for k, v in sorted(discards[role].items()))
            units.append(("finding", {"role": role, "section": "missing_signals", "origin": CONTROLLER_ORIGIN,
                "value": "El controlador descartó elementos inválidos de la entrega de %s (%s): citaban IDs no "
                         "recibidos o salían del esquema. El resto de la entrega se conserva; lo descartado no debe "
                         "tratarse como normal." % (role, detail)}))
        if trims[role]:
            detail = ", ".join("%d de %s" % (n, s) for s, n in sorted(trims[role].items()))
            units.append(("finding", {"role": role, "section": "missing_signals", "origin": CONTROLLER_ORIGIN,
                "value": "El controlador recortó elementos que excedían el tope de la entrega de %s (%s); "
                         "lo recortado no se entrega y no debe tratarse como normal." % (role, detail)}))
        retained = 0
        for eid, record in records.items():
            if eid in seen and canonical(seen[eid]) != canonical(record):
                raise ValueError("Colisión de evidencia entre especialistas")
            if eid in seen or eid not in cited:
                seen.setdefault(eid, record)
                continue
            seen[eid] = record
            units.append(("record", record))
            retained += 1
        roles[role] = {"forced": forced, "skipped": skipped[role], "discarded": discards[role],
                       "reason": reason, "tool_calls": len(events),
                       "delivered_records": len(records), "pool_records": retained,
                       "finding_units": sum(len(findings[s]) for s in SECTIONS), "trimmed": trims[role]}
    pool = {"units": [[kind, value] for kind, value in units], "roles": roles}
    write_new(scoped_file(root, POOL_FILE), pool)
    seal = {"run_identity_sha256": receipt["identity_sha256"], "pool_sha256": sha256(root / POOL_FILE),
            "units": len(units), "forced_roles": [r for r in SPECIALISTS if roles[r]["forced"]],
            "skipped_roles": [r for r in SPECIALISTS if roles[r]["skipped"]]}
    write_new(scoped_file(root, SEAL_FILE), seal)
    return {"units": len(units), "roles": roles, "forced_roles": seal["forced_roles"],
            "skipped_roles": seal["skipped_roles"]}


def pool_files(ronda=0):
    """Pool y sello de una ronda. Ronda 0: los archivos de p1-0.3.2; ronda n: pool-r<n> (p1-0.4.0)."""
    if type(ronda) is not int or ronda < 0:
        raise ValueError("Ronda inválida")
    if ronda == 0:
        return POOL_FILE, SEAL_FILE
    return "private/p1/pool/pool-r%d.json" % ronda, "private/p1/pool/pool-r%d-seal.json" % ronda


def load_sealed_pool(root, receipt, ronda=0):
    pool_file, seal_file = pool_files(ronda)
    seal_path = scoped_file(root, seal_file)
    if not seal_path.exists():
        raise ValueError("El pool de hallazgos no está sellado")
    seal = read_json(seal_path)
    if seal["run_identity_sha256"] != receipt["identity_sha256"] or seal["pool_sha256"] != sha256(scoped_file(root, pool_file)):
        raise ValueError("Pool de hallazgos alterado o de otra ejecución")
    if ronda > 0 and seal.get("previous_seal_sha256") != sha256(scoped_file(root, pool_files(ronda - 1)[1])):
        raise ValueError("El pool de la ronda no continúa el pool sellado anterior")
    pool = read_json(scoped_file(root, pool_file))
    if len(pool["units"]) != seal["units"]:
        raise ValueError("Pool de hallazgos incompleto")
    return [(kind, value) for kind, value in pool["units"]], pool["roles"], seal


ANSWER_ORIGIN = "specialist_answer_untrusted"


def extend_pool(prepared, ronda, registro, answers, validar):
    """Sella el pool de la ronda `ronda`: el pool anterior intacto más las respuestas validadas y sus registros.

    registro: consultas aceptadas de la ronda (consultas.agrupar), en orden de pregunta_id.
    answers[rol] = {"status", "output", "reason", "slot"} de la sesión <rol>.r<ronda>.
    validar(salida, ids, observados, swaps) -> (respuestas, descartes): consultas.validar_respuesta ya ligada
    a los servicios del caso. Una sesión fallida o una entrega inválida deja sus preguntas sin_respuesta.
    """
    root, config, snapshot, receipt = load_prepared_p1(prepared)
    if ronda < 1:
        raise ValueError("La ronda 0 se sella con build_pool")
    pool_file, seal_file = pool_files(ronda)
    if scoped_file(root, pool_file).exists():
        raise ValueError("El pool de la ronda ya fue sellado")
    units, roles, previous = load_sealed_pool(root, receipt, ronda - 1)
    seen = {value["evidence_id"]: value for kind, value in units if kind == "record"}
    por_rol = {}
    for entry in registro:
        por_rol.setdefault(entry["para"], []).append(entry)
    if set(answers) != set(por_rol):
        raise ValueError("Faltan o sobran sesiones de respuesta para las consultas aceptadas")
    resumen = {}
    for role in SPECIALISTS:
        if role not in por_rol:
            continue
        entries, outcome = por_rol[role], answers[role]
        slot = outcome["slot"]
        ids = [e["pregunta_id"] for e in entries]
        swaps = {e["pregunta_id"]: e["invertida"] for e in entries}
        events = read_audit(root, slot, snapshot["case_id"])
        records = delivered_records(events)
        reason, descartes = None, []
        if outcome.get("status") == "completed":
            try:
                respuestas, descartes = validar(outcome.get("output"), ids, records, swaps)
            except (ValueError, TypeError, KeyError) as error:
                respuestas, reason = None, "respuesta_invalida: " + str(error)[:200]
        else:
            respuestas, reason = None, str(outcome.get("reason") or "session_failed")[:200]
        if respuestas is None:
            respuestas = [{"pregunta_id": pid, "veredicto": "sin_respuesta", "observaciones": [],
                           "razon": "La sesión del especialista no entregó una respuesta válida.",
                           "senales_faltantes": []} for pid in ids]
        cited = {eid for r in respuestas for o in r["observaciones"] for eid in o["evidence_ids"]}
        for entry, respuesta in zip(entries, respuestas):
            original = entry["original"]
            units.append(("finding", {"role": role, "section": "respuestas", "origin": ANSWER_ORIGIN, "ronda": ronda,
                                      "value": {"pregunta_id": entry["pregunta_id"],
                                                "hipotesis_a": original["hipotesis_a"],
                                                "hipotesis_b": original["hipotesis_b"],
                                                "pregunta": original["pregunta"], **{k: v for k, v in respuesta.items()
                                                if k in ("veredicto", "observaciones", "razon", "senales_faltantes")}}}))
        if reason is not None:
            units.append(("finding", {"role": role, "section": "missing_signals", "origin": CONTROLLER_ORIGIN,
                "ronda": ronda, "value": "El especialista de %s no completó una respuesta válida en la ronda %d; sus "
                                         "preguntas quedan sin_respuesta y su fuente no debe tratarse como normal." % (role, ronda)}))
        elif descartes:
            units.append(("finding", {"role": role, "section": "missing_signals", "origin": CONTROLLER_ORIGIN,
                "ronda": ronda, "value": "El controlador descartó %d elementos inválidos de la respuesta de %s en la "
                                         "ronda %d: citaban IDs no recibidos o salían del esquema. Lo descartado no "
                                         "debe tratarse como normal." % (len(descartes), role, ronda)}))
        retained = 0
        for eid, record in records.items():
            if eid in seen:
                if canonical(seen[eid]) != canonical(record):
                    raise ValueError("Colisión de evidencia entre sesiones")
                continue
            if eid not in cited:
                continue
            seen[eid] = record
            units.append(("record", record))
            retained += 1
        resumen[role] = {"slot": slot, "forced": reason is not None, "reason": reason, "tool_calls": len(events),
                         "delivered_records": len(records), "pool_records": retained, "descartes": descartes,
                         "veredictos": {r["pregunta_id"]: r["veredicto"] for r in respuestas}}
    pool = {"units": [[kind, value] for kind, value in units], "roles": roles, "ronda": ronda, "respuestas": resumen}
    write_new(scoped_file(root, pool_file), pool)
    seal = {"run_identity_sha256": receipt["identity_sha256"], "pool_sha256": sha256(scoped_file(root, pool_file)),
            "units": len(units), "ronda": ronda, "previous_seal_sha256": sha256(scoped_file(root, pool_files(ronda - 1)[1])),
            "forced_roles": previous["forced_roles"], "skipped_roles": previous.get("skipped_roles", []),
            "forced_answers": [r for r in resumen if resumen[r]["forced"]]}
    write_new(scoped_file(root, seal_file), seal)
    return {"units": len(units), "respuestas": resumen, "forced_answers": seal["forced_answers"]}


class FindingsPager:
    """read_findings: cursor = desplazamiento de unidades, orden fijo.

    La página depende solo del cursor (C3, AUDITORIA_PRECONGELAMIENTO): repetir un cursor devuelve la misma
    página, igual que las herramientas de observación de B1, para que el correlacionador pueda recuperar una
    salida que perdió o que code_mode le recortó. Solo los registros originales devueltos autorizan citas. Una
    unidad nunca se trunca: un registro que no cabe en una página va solo en una envoltura mínima, y si tampoco
    cabe, se rechaza.
    """

    def __init__(self, units, maximum):
        self.units, self.maximum = units, maximum

    @property
    def size(self):
        return len(self.units)

    def validate(self, arguments):
        if set(arguments) - {"cursor"}:
            raise ValueError("Argumentos no permitidos")
        cursor = arguments.get("cursor", 0)
        if type(cursor) is not int or not 0 <= cursor <= len(self.units):
            raise ValueError("Cursor inválido")
        return cursor

    def _response(self, findings, records, next_cursor):
        return {"specialist_order": list(SPECIALISTS), "findings": findings, "records": records,
                "next_cursor": next_cursor, "citable_ids": sorted(r["evidence_id"] for r in records)}

    def read(self, arguments):
        cursor = self.validate(arguments)
        findings, records = [], []
        while cursor < len(self.units):
            kind, value = self.units[cursor]
            target = records if kind == "record" else findings
            target.append(deepcopy(value))
            if len(canonical(self._response(findings, records, cursor + 1))) > self.maximum:
                target.pop()
                if not records and not findings:
                    if kind == "record":
                        minimal = self._response([], [deepcopy(value)], cursor + 1)
                        if len(canonical(minimal)) <= self.maximum:
                            return minimal
                    raise ValueError("Unidad de hallazgos excede max_result_chars")
                return self._response(findings, records, cursor)
            cursor += 1
        return self._response(findings, records, None)
