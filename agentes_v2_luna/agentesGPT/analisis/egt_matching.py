"""Emparejamiento de evidencias citadas por B1/P1 con la Evidence Ground Truth (EGT) de los 12 casos.

Las reglas se fijaron en `docs/PREREGISTRO_EGT12.md`. Cada evidencia (de la EGT o del método) se reduce a
una clave canónica y dos evidencias emparejan si sus claves son compatibles:

- Métricas: ("metrics", nombre de serie), con `frontendservice_` ≡ `frontend_`.
- Trazas: ("traces", emisor, servicio destino, método), donde el emisor es el servicio que emite el span y
  el destino se lee de la operación (`hipstershop.PaymentService/Charge` → paymentservice, Charge). Así,
  `checkoutservice_to_paymentservice/Charge` de la EGT empareja con el span cliente de checkoutservice
  para esa operación, y `grpc.hipstershop.CurrencyService/Convert` en currencyservice con el span servidor.
  Una anotación `…/status_observed` empareja con cualquier evidencia de traza de esa misma clave: todas las
  evidencias de traza del método incluyen los conteos por código de estado de ambas ventanas.
  Las anotaciones sin método (`checkout_to_paymentservice`) aceptan cualquier método hacia ese destino.
  Agregados por servicio (`*_duration`, `statusCode`, coberturas de emparejamiento) no tienen equivalente
  en las herramientas del método y quedan sin pareja.
- Logs: misma entidad (`online-boutique` = cualquiera) y el patrón documentado de la anotación aplicado a la
  plantilla del mensaje citado. Los conteos de volumen (`log_records`) no tienen equivalente.
"""

import re

LABEL_RANK = {"Required": 3, "Supporting": 2, "Non-diagnostic": 1}
SERVICE_ALIASES = {"frontendservice": "frontend", "checkout": "checkoutservice"}
GENERIC_LOG = r"error|failed|failure|timeout|deadline|exception|unavailable|warning|warn"
LOG_PATTERNS = [            # (sufijo de la señal EGT, patrón sobre la plantilla del mensaje)
    ("failed_recommendations", r"failed to get product recommendations"),
    ("request_error", r"^request error$"),
    ("explicit_unavailable_and_no_healthy_upstream_absence", None),   # ausencia: no hay cita que la observe
    ("explicit_unavailable", r"StatusCode\.UNAVAILABLE"),
    ("no_healthy_upstream", r"no healthy upstream"),
    ("deadline_exceeded_search", r"deadline_?exceeded"),
    ("telemetry_export_failure", r"export"),
    ("keyword_patterns", GENERIC_LOG),
    ("keyword_search", GENERIC_LOG),
    ("keyword_error_matches", GENERIC_LOG),
]


def service(name):
    name = (name or "").strip().lower()
    return SERVICE_ALIASES.get(name, name)


def metric_name(name):
    entity, _, metric = name.rpartition("_")
    return service(entity) + "_" + metric


def _target(operation):
    """'hipstershop.PaymentService/Charge' → ('paymentservice', 'charge')."""
    operation = operation.strip("/")
    if "/" not in operation:
        return None, operation.lower()
    qualified, method = operation.rsplit("/", 1)
    cls = qualified.split(".")[-1]
    return cls.lower(), method.lower()


def method_trace_key(entity, operation):
    target, method = _target(operation)
    return (service(entity), target, method)


def egt_trace_key(entity, signal):
    """Clave (emisor, destino, método, es_status) de una anotación de trazas, o None si no tiene equivalente."""
    s = signal
    status = s.endswith("/status_observed")
    if status:
        s = s[: -len("/status_observed")]
    if re.search(r"(pairing_coverage|_duration$|statuscode|outbound_CLIENT_calls_aggregate|nonzero_status)", s, re.I):
        return None
    m = re.fullmatch(r"pairing_(\w+?)_(\w+?)_CLIENT_to_(\w+?)_SERVER", s)
    if m:
        return (service(m.group(2)), service(m.group(3)), m.group(1).lower(), status)
    m = re.fullmatch(r"([a-z]+?)(?:_client_only)?_to_([a-z]+?)(?:[/_]([A-Za-z]+))?", s)
    if m:
        return (service(m.group(1)), service(m.group(2)), (m.group(3) or "*").lower(), status)
    m = re.fullmatch(r"([a-z]+)(?:_paired)?//?((?:grpc\.)?[\w.]+/\w+)", s)
    if m:
        target, method = _target(m.group(2))
        return (service(m.group(1)), target, method, status)
    m = re.fullmatch(r"([a-z]+)_server_([A-Za-z]+)", s)
    if m:
        return (service(m.group(1)), service(m.group(1)), m.group(2).lower(), status)
    m = re.fullmatch(r"([a-z]+)_([A-Z][A-Za-z]+)", s)
    if m:                                           # 'checkoutservice_PlaceOrder': operación propia
        return (service(m.group(1)), service(m.group(1)), m.group(2).lower(), status)
    if "/" in s:                                    # operación completa sobre la entidad anotada
        target, method = _target(s)
        emitter = "*" if entity == "online-boutique" else service(entity)
        return (emitter, target, method, status)
    return None


def egt_log_pattern(signal):
    for suffix, pattern in LOG_PATTERNS:
        if signal.endswith(suffix):
            return pattern
    return None


def annotation_matches(annotation, evidence):
    """¿La evidencia citada (del paquete del método) corresponde a esta anotación de la EGT?"""
    source = evidence["source"]
    if source != annotation["source"]:
        return False
    name = evidence["signal"]["name"]
    entity = evidence["entity"]["name"]
    if source == "metrics":
        return metric_name(annotation["signal"]) == metric_name(name)
    if source == "traces":
        key = egt_trace_key(annotation["entity"], annotation["signal"])
        if key is None:
            return False
        emitter, target, method, _ = key
        got = method_trace_key(entity, name)
        return ((emitter == "*" or emitter == got[0]) and target == got[1]
                and (method == "*" or method == got[2]))
    if source == "logs":
        pattern = egt_log_pattern(annotation["signal"])
        if pattern is None:
            return False
        if annotation["entity"] != "online-boutique" and service(annotation["entity"]) != service(entity):
            return False
        return re.search(pattern, name, re.I) is not None
    return False


def best_label(annotations, evidence):
    """Etiqueta de mayor categoría entre las anotaciones que emparejan, o None si ninguna."""
    labels = [a["egt_label"] for a in annotations if annotation_matches(a, evidence)]
    return max(labels, key=LABEL_RANK.get) if labels else None


FAULT_SIGNALS = {      # señal compatible con el tipo de falla afirmado (para Groundedness)
    "cpu": lambda e: e["source"] == "metrics" and e["signal"]["name"].endswith("_cpu"),
    "memory": lambda e: e["source"] == "metrics" and e["signal"]["name"].endswith("_mem"),
    "oom_killed": lambda e: e["source"] == "metrics" and e["signal"]["name"].endswith("_mem"),
    "network_delay": lambda e: (e["source"] == "metrics" and "latency" in e["signal"]["name"])
                               or (e["source"] == "traces" and e["signal"].get("kind") == "duration"),
    "network_loss": lambda e: (e["source"] == "metrics" and e["signal"]["name"].endswith("_error"))
                              or (e["source"] == "traces")
                              or (e["source"] == "logs" and re.search(GENERIC_LOG, e["signal"]["name"], re.I)),
}
