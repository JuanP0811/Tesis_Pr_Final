"""Contratos de las consultas rca → especialista de p1-0.4.0 (docs/PLAN_P040.md).

Protocolo: rondas mediadas por el controlador. El rca entrega SIEMPRE un diagnóstico y, opcionalmente, hasta
MAX_CONSULTAS consultas. Cada consulta contrapone dos hipótesis y declara qué se observaría bajo cada una, para que
la respuesta pueda discriminar entre ellas y no solo confirmar una (sesgo de confirmación).

El controlador valida las consultas, las ciega (baraja el orden de las hipótesis con una semilla determinista y no
envía ranking ni confianza del rca) y las agrupa por especialista: una sesión nueva por especialista y ronda. Las
respuestas se validan como los hallazgos: un elemento que cita IDs que esa sesión no recibió se descarta.

Este módulo no lanza Codex ni lee archivos de la corrida: solo esquemas y funciones puras.
"""

from copy import deepcopy
import hashlib
import re
import unicodedata

from jsonschema import Draft202012Validator

from ..case import sanitize
from .prompts import SPECIALISTS

MAX_CONSULTAS = 3          # por ronda
MAX_RONDAS = 2             # rondas de consulta; la ronda MAX_RONDAS obliga al rca a diagnosticar
TEXT_MAX = 1000
VEREDICTOS = ("apoya_1", "apoya_2", "ambas", "ninguna", "no_observable")
MAPA_VEREDICTO = {False: {"apoya_1": "apoya_a", "apoya_2": "apoya_b"}, True: {"apoya_1": "apoya_b", "apoya_2": "apoya_a"}}
LIMITS_RESPUESTA = {"observaciones": 10, "senales_faltantes": 10}


def _text(max_length=TEXT_MAX):
    return {"type": "string", "minLength": 1, "maxLength": max_length}


def consulta_schema(services, specialists=SPECIALISTS):
    """Una consulta del rca. `para` se restringe a los especialistas con fuente recolectada en el caso."""
    return {
        "type": "object", "additionalProperties": False,
        "required": ["para", "servicios", "hipotesis_a", "hipotesis_b", "si_a_se_observaria",
                     "si_b_se_observaria", "pregunta"],
        "properties": {
            "para": {"type": "string", "enum": list(specialists)},
            "servicios": {"type": "array", "minItems": 1, "maxItems": 2, "uniqueItems": True,
                          "items": {"type": "string", "enum": list(services)}},
            "hipotesis_a": _text(), "hipotesis_b": _text(),
            "si_a_se_observaria": _text(), "si_b_se_observaria": _text(),
            "pregunta": _text(),
        },
    }


def rca_round_schema(base_schema, services, specialists=SPECIALISTS):
    """Esquema del rca en p1-0.4.0: el de p1-0.3.2 más `consultas` (al final, tras el diagnóstico)."""
    schema = deepcopy(base_schema)
    schema["title"] = "P1 rca diagnostic submission v0.4 (con consultas)"
    schema["required"] = [*schema["required"], "consultas"]
    schema["properties"]["consultas"] = {"type": "array", "maxItems": MAX_CONSULTAS,
                                         "items": consulta_schema(services, specialists)}
    return schema


def split_consultas(output):
    """Separa las consultas del diagnóstico. El resto pasa intacto al finalizador de p1-0.3.2."""
    if not isinstance(output, dict) or not isinstance(output.get("consultas"), list):
        raise ValueError("Salida del rca sin la lista consultas")
    return {k: v for k, v in output.items() if k != "consultas"}, deepcopy(output["consultas"])


def _norm(text):
    text = unicodedata.normalize("NFKD", str(text)).encode("ascii", "ignore").decode("ascii").lower()
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def validar_consultas(consultas, services, disponibles):
    """Filtra consultas inválidas una por una (como A2 con los hallazgos). Devuelve (aceptadas, rechazadas).

    Motivos de rechazo: fuera de esquema, destino sin fuente recolectada o forzado, hipótesis indistinguibles,
    predicciones idénticas (la pregunta no discrimina), saneamiento, duplicado o exceso sobre el tope.
    """
    if not isinstance(consultas, list):
        raise ValueError("consultas debe ser una lista")
    validator = Draft202012Validator(consulta_schema(services))
    aceptadas, rechazadas, vistas = [], [], set()
    for indice, consulta in enumerate(consultas):
        motivo = None
        errors = sorted(validator.iter_errors(consulta), key=lambda e: list(e.path))
        if errors:
            motivo = "fuera de esquema: " + errors[0].message[:160]
        elif consulta["para"] not in disponibles:
            motivo = "el especialista %s no está disponible en este caso" % consulta["para"]
        elif _norm(consulta["hipotesis_a"]) == _norm(consulta["hipotesis_b"]):
            motivo = "las dos hipótesis son iguales"
        elif _norm(consulta["si_a_se_observaria"]) == _norm(consulta["si_b_se_observaria"]):
            motivo = "las predicciones de A y B son iguales: la pregunta no discrimina"
        else:
            try:
                if sanitize(consulta) != consulta:
                    motivo = "requiere saneamiento"
            except ValueError as error:
                motivo = str(error)[:160]
        if motivo is None:
            clave = (consulta["para"], _norm(consulta["pregunta"]))
            if clave in vistas:
                motivo = "duplicada"
            elif len(aceptadas) >= MAX_CONSULTAS:
                motivo = "excede el tope de %d consultas por ronda" % MAX_CONSULTAS
            else:
                vistas.add(clave)
                aceptadas.append(deepcopy(consulta))
                continue
        rechazadas.append({"indice": indice, "motivo": motivo})
    return aceptadas, rechazadas


def invertida(case_id, ronda, pregunta_id):
    """Orden de presentación determinista y registrable: True si el especialista ve B como hipótesis 1."""
    return hashlib.sha256(("%s|%d|%s" % (case_id, ronda, pregunta_id)).encode("utf-8")).digest()[0] % 2 == 1


def cegar(consulta, *, case_id, ronda, pregunta_id):
    """Versión que ve el especialista: sin A/B (ni su orden de preferencia), sin ranking ni confianza del rca."""
    swap = invertida(case_id, ronda, pregunta_id)
    h = [(consulta["hipotesis_a"], consulta["si_a_se_observaria"]), (consulta["hipotesis_b"], consulta["si_b_se_observaria"])]
    if swap:
        h.reverse()
    return {"pregunta_id": pregunta_id, "servicios": list(consulta["servicios"]),
            "hipotesis_1": h[0][0], "si_1_se_observaria": h[0][1],
            "hipotesis_2": h[1][0], "si_2_se_observaria": h[1][1],
            "pregunta": consulta["pregunta"]}, swap


def agrupar(aceptadas, *, case_id, ronda):
    """Asigna IDs (r<ronda>q<n>), ciega y agrupa por especialista en orden fijo. Devuelve (por_rol, registro)."""
    por_rol, registro = {}, []
    for n, consulta in enumerate(aceptadas, 1):
        pid = "r%dq%d" % (ronda, n)
        cegada, swap = cegar(consulta, case_id=case_id, ronda=ronda, pregunta_id=pid)
        por_rol.setdefault(consulta["para"], []).append(cegada)
        registro.append({"pregunta_id": pid, "para": consulta["para"], "invertida": swap,
                         "original": deepcopy(consulta), "presentada": cegada})
    return {rol: por_rol[rol] for rol in SPECIALISTS if rol in por_rol}, registro


def respuesta_schema(services, pregunta_ids):
    """Respuesta de un especialista a sus preguntas de la ronda: exactamente una por pregunta."""
    return {
        "type": "object", "additionalProperties": False, "required": ["respuestas"],
        "properties": {"respuestas": {
            "type": "array", "minItems": len(pregunta_ids), "maxItems": len(pregunta_ids),
            "items": {
                "type": "object", "additionalProperties": False,
                "required": ["pregunta_id", "veredicto", "observaciones", "razon", "senales_faltantes"],
                "properties": {
                    "pregunta_id": {"type": "string", "enum": list(pregunta_ids)},
                    "veredicto": {"type": "string", "enum": list(VEREDICTOS)},
                    "observaciones": {"type": "array", "maxItems": LIMITS_RESPUESTA["observaciones"], "items": {
                        "type": "object", "additionalProperties": False,
                        "required": ["service", "statement", "evidence_ids"],
                        "properties": {
                            "service": {"type": "string", "enum": list(services)},
                            "statement": _text(2000),
                            "evidence_ids": {"type": "array", "minItems": 1, "uniqueItems": True,
                                             "items": {"type": "string", "minLength": 1}}}}},
                    "razon": _text(2000),
                    "senales_faltantes": {"type": "array", "maxItems": LIMITS_RESPUESTA["senales_faltantes"],
                                          "items": _text(1000)},
                }}}},
    }


def validar_respuesta(respuesta, services, pregunta_ids, observed, swaps):
    """Valida la entrega de un especialista y traduce su veredicto al marco A/B del rca.

    Descarta observaciones que citan IDs no recibidos por ESA sesión, fuera de esquema o sin sanear (A2).
    Una pregunta sin respuesta válida queda como `sin_respuesta`; la entrega completa solo se rechaza si no
    es un objeto con la lista respuestas. Devuelve (respuestas_por_pregunta, descartes).
    """
    if not isinstance(respuesta, dict) or not isinstance(respuesta.get("respuestas"), list):
        raise ValueError("Entrega sin la lista respuestas")
    item_schema = respuesta_schema(services, pregunta_ids)["properties"]["respuestas"]["items"]
    obs_schema = item_schema["properties"]["observaciones"]["items"]
    obs_validator, item_validator = Draft202012Validator(obs_schema), Draft202012Validator(item_schema)
    resultado, descartes = {}, []
    for indice, item in enumerate(respuesta["respuestas"]):
        if not isinstance(item, dict) or item.get("pregunta_id") not in pregunta_ids or item["pregunta_id"] in resultado:
            descartes.append({"indice": indice, "motivo": "pregunta_id ausente, desconocido o repetido"})
            continue
        item = deepcopy(item)
        observaciones = item.get("observaciones") if isinstance(item.get("observaciones"), list) else []
        validas = []
        for j, obs in enumerate(observaciones[:LIMITS_RESPUESTA["observaciones"]]):
            motivo = None
            if any(True for _ in obs_validator.iter_errors(obs)):
                motivo = "observación fuera de esquema"
            elif set(obs["evidence_ids"]) - set(observed):
                motivo = "cita IDs no recibidos: " + ", ".join(sorted(set(obs["evidence_ids"]) - set(observed))[:5])
            else:
                try:
                    if sanitize(obs) != obs:
                        motivo = "requiere saneamiento"
                except ValueError as error:
                    motivo = str(error)[:160]
            if motivo:
                descartes.append({"indice": indice, "observacion": j, "motivo": motivo})
            else:
                validas.append(obs)
        if len(observaciones) > LIMITS_RESPUESTA["observaciones"]:
            descartes.append({"indice": indice, "motivo": "observaciones recortadas al tope"})
        item["observaciones"] = validas
        if isinstance(item.get("senales_faltantes"), list):
            item["senales_faltantes"] = item["senales_faltantes"][:LIMITS_RESPUESTA["senales_faltantes"]]
        errors = list(item_validator.iter_errors(item))
        try:
            limpio = not errors and sanitize(item) == item
        except ValueError:
            limpio = False
        if not limpio:
            descartes.append({"indice": indice, "motivo": "respuesta fuera de esquema o sin sanear"})
            continue
        pid = item["pregunta_id"]
        item["veredicto_presentado"] = item["veredicto"]
        item["veredicto"] = MAPA_VEREDICTO[swaps[pid]].get(item["veredicto"], item["veredicto"])
        resultado[pid] = item
    for pid in pregunta_ids:
        resultado.setdefault(pid, {"pregunta_id": pid, "veredicto": "sin_respuesta", "observaciones": [],
                                   "razon": "El especialista no entregó una respuesta válida a esta pregunta.",
                                   "senales_faltantes": []})
    return [resultado[pid] for pid in pregunta_ids], descartes
