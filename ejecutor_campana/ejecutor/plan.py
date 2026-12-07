"""Generacion del plan de campana: orden aleatorio reproducible + ids secuenciales.

El orden de ejecucion (y por tanto el `case_id`) se decide aqui, UNA vez,
con una semilla entera: misma semilla => mismo orden siempre (se usa
`random.Random(seed)`, cuya secuencia es estable entre ejecuciones de un
mismo interprete CPython para operaciones `shuffle`/`choice` con argumentos
dados; no se usa `random` global en ningun otro modulo).
"""
from __future__ import annotations

import json
import random
from dataclasses import asdict, dataclass

CPU_SERVICES = ("checkoutservice", "currencyservice", "productcatalogservice")
MEMORY_SERVICES = ("checkoutservice", "productcatalogservice")
OOM_SERVICES = ("currencyservice",)
CRASHLOOP_SERVICES = ("checkoutservice", "productcatalogservice")

CRASHLOOP_VARS = {
    "checkoutservice": (
        "SHIPPING_SERVICE_ADDR",
        "PRODUCT_CATALOG_SERVICE_ADDR",
        "CART_SERVICE_ADDR",
        "CURRENCY_SERVICE_ADDR",
        "EMAIL_SERVICE_ADDR",
        "PAYMENT_SERVICE_ADDR",
    ),
    "productcatalogservice": ("COLLECTOR_SERVICE_ADDR",),
}

DEFAULT_PLAN_SPEC = {
    "cpu": {"checkoutservice": 2, "currencyservice": 2, "productcatalogservice": 2},
    "memory": {"checkoutservice": 2, "productcatalogservice": 2},
    "oom": {"currencyservice": 3},
    "crashloop": {"checkoutservice": 3, "productcatalogservice": 1},
}


class InvalidPlanSpec(Exception):
    pass


def validate_combo(fault_type: str, service: str) -> None:
    allowed = {
        "cpu": CPU_SERVICES,
        "memory": MEMORY_SERVICES,
        "oom": OOM_SERVICES,
        "crashloop": CRASHLOOP_SERVICES,
        "delay": CPU_SERVICES,
        "loss": CPU_SERVICES,
    }
    if fault_type not in allowed:
        raise InvalidPlanSpec(f"tipo de fallo no soportado: {fault_type!r}")
    if service not in allowed[fault_type]:
        raise InvalidPlanSpec(
            f"combinacion no soportada: tipo={fault_type!r} servicio={service!r}. "
            f"Permitidos para {fault_type!r}: {allowed[fault_type]}"
        )


def validate_plan_spec(plan_spec: dict) -> None:
    for fault_type, per_service in plan_spec.items():
        for service, count in per_service.items():
            validate_combo(fault_type, service)
            if not isinstance(count, int) or count < 0:
                raise InvalidPlanSpec(f"cantidad invalida para {fault_type}/{service}: {count!r}")


@dataclass
class PlanEntry:
    order_index: int
    case_id: str
    type: str
    service: str
    var: str | None = None


def generate_plan(plan_spec: dict, seed: int, id_prefix: str = "case-", id_start: int = 2001) -> list[PlanEntry]:
    validate_plan_spec(plan_spec)
    raw: list[tuple[str, str]] = []
    for fault_type, per_service in plan_spec.items():
        for service, count in per_service.items():
            raw.extend([(fault_type, service)] * count)

    rng = random.Random(seed)
    rng.shuffle(raw)

    entries = []
    for i, (fault_type, service) in enumerate(raw):
        case_id = f"{id_prefix}{id_start + i}"
        var = None
        if fault_type == "crashloop":
            var = rng.choice(CRASHLOOP_VARS[service])
        entries.append(PlanEntry(order_index=i, case_id=case_id, type=fault_type, service=service, var=var))
    return entries


def plan_to_json(entries: list[PlanEntry], seed: int, plan_spec: dict) -> dict:
    return {
        "seed": seed,
        "plan_spec": plan_spec,
        "cases": [asdict(e) for e in entries],
    }


def write_plan(path: str, entries: list[PlanEntry], seed: int, plan_spec: dict) -> None:
    data = plan_to_json(entries, seed, plan_spec)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)


def load_plan(path: str) -> list[PlanEntry]:
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    return [PlanEntry(**c) for c in data["cases"]]
