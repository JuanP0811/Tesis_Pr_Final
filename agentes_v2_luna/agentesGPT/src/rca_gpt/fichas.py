"""Método común y fichas de fuente por conjunto de datos (AUDITORIA_PRECONGELAMIENTO, C1, C2, C5 y C6).

Los prompts separan dos cosas:
- el método (cómo razonar, qué entregar, reglas de citas): igual en todos los conjuntos de datos;
- las fichas de fuente (qué contiene cada fuente y qué no): dependen del conjunto de datos y solo describen.

B1 y el correlacionador de P1 reciben todas las fichas; cada especialista, las de las herramientas que tiene.
El texto de una ficha es el mismo en todos los roles que la reciben. El conjunto de datos se detecta por el
formato del snapshot (offline.prompt_variant): None es el exportador propio del clúster.
"""

import re

from .io import ROOT

PROMPTS = ROOT / "prompts"
DATASETS = {None: "cluster", "rcaeval": "rcaeval"}
CARDS = ("metrics", "logs", "traces", "k8s", "ip")
# Ficha que describe lo que devuelve cada herramienta de observación.
TOOL_CARDS = {"query_metrics": "metrics", "query_logs": "logs", "query_traces": "traces",
              "get_k8s_state": "k8s", "resolve_ip": "ip"}
HEADER = "## Fuentes de observabilidad de este caso\nQué contiene cada fuente y qué no contiene."
B1_TEMPLATE = "b1.md"
COMMON = "common.md"


def dataset(variant):
    if variant not in DATASETS:
        raise ValueError("Variante de prompt desconocida")
    return DATASETS[variant]


def card_file(variant, name):
    return "fuentes/%s/%s.md" % (dataset(variant), name)


def read(relative):
    return (PROMPTS / relative).read_text(encoding="utf-8")


def card(variant, name):
    return read(card_file(variant, name)).strip()


def cards_block(variant, names=CARDS):
    """Encabezado y fichas en orden fijo; el mismo texto para todos los roles que reciben esas fichas."""
    names = [name for name in CARDS if name in names]
    return "\n\n".join([HEADER] + [card(variant, name) for name in names])


def cards_for_tools(tools):
    return tuple(name for name in CARDS if name in {TOOL_CARDS[t] for t in tools if t in TOOL_CARDS})


def fill(text, values):
    for key, value in values.items():
        text = text.replace("{{%s}}" % key, value)
    leftover = re.findall(r"\{\{[A-Z_]+\}\}", text)
    if leftover:
        raise ValueError("Marcadores sin resolver en el prompt: " + ", ".join(sorted(set(leftover))))
    return text


def common():
    return read(COMMON).strip()


def compose_b1(variant=None):
    return fill(read(B1_TEMPLATE), {"COMMON": common(), "FICHAS": cards_block(variant)})


def template_files():
    """Plantillas (relativas a prompts/) de las que dependen los prompts compuestos de B1 y P1."""
    return (B1_TEMPLATE, COMMON) + tuple(card_file(v, name) for v in DATASETS for name in CARDS)
