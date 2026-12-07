"""Salida de consola saneada: nunca debe mencionar tipo ni servicio inyectado.

`sanitize_check(text)` lanza si detecta alguno de los terminos prohibidos.
Se usa en pruebas para barrer TODA la salida simulada de una campana.
"""
from __future__ import annotations

import sys

from ejecutor.baseline import TARGET_SERVICES

FAULT_TYPES = ("cpu", "memory", "oom", "crashloop")

# Variables de entorno cuyo NOMBRE delataria el servicio/receta si apareciera
# en pantalla (p.ej. "SHIPPING_SERVICE_ADDR" solo tiene sentido para
# checkoutservice). Se prohiben tambien en consola.
SENSITIVE_VAR_NAMES = (
    "SHIPPING_SERVICE_ADDR",
    "PRODUCT_CATALOG_SERVICE_ADDR",
    "CART_SERVICE_ADDR",
    "CURRENCY_SERVICE_ADDR",
    "EMAIL_SERVICE_ADDR",
    "PAYMENT_SERVICE_ADDR",
    "COLLECTOR_SERVICE_ADDR",
)

FORBIDDEN_TERMS = tuple(TARGET_SERVICES) + FAULT_TYPES + SENSITIVE_VAR_NAMES


class LeakedSecretInConsole(Exception):
    pass


def sanitize_check(text: str) -> None:
    low = text.lower()
    for term in FORBIDDEN_TERMS:
        if term.lower() in low:
            raise LeakedSecretInConsole(f"termino prohibido en salida de consola: {term!r}")


def cprint(*args, **kwargs) -> None:
    """print() que valida antes de escribir a stdout."""
    text = " ".join(str(a) for a in args)
    sanitize_check(text)
    print(text, **kwargs)
    sys.stdout.flush()
