"""Composición determinista de los cinco prompts de P1 a partir de plantillas hasheables."""

import hashlib
import json

from ..fichas import PROMPTS, cards_block, cards_for_tools, common, dataset, fill, template_files
from ..io import ROOT, LEGACY_ROOT, sha256

PROMPT_DIR = ROOT / "prompts" / "p1"
SPECIALISTS = ("metrics", "logs", "traces", "k8s")
ROLES = SPECIALISTS + ("rca",)
RCA_EXTRA_TOOLS = ("read_findings",)
# Fuente que consulta cada especialista (claves de availability del snapshot).
ROLE_SOURCES = {"metrics": "metrics", "logs": "logs", "traces": "traces", "k8s": "kubernetes"}
SKIP_REASON = "source_not_collected"


def source_collected(snapshot, role):
    """¿La fuente del especialista está disponible para alguna entidad del caso? (A1, PREREGISTRO_ARREGLO_INFRA)."""
    source = ROLE_SOURCES[role]
    return any((value.get(source) or {}).get("status") == "available"
               for value in snapshot["availability"].values())


# Plantillas de P1 relativas a prompts/. El método común y las fichas de fuente por conjunto de datos están
# en fichas.py (compartido con B1): un arreglo de una ficha no toca el método ni el otro conjunto de datos.
TEMPLATE_FILES = tuple("p1/" + name for name in ("auxiliaries.md", "specialist.md", "rca.md") + tuple(
    "role-%s.md" % name for name in SPECIALISTS)) + tuple(n for n in template_files() if n != "b1.md")


def role_tools(role):
    """Herramientas MCP de un rol; el mapa de roles es el mismo que usa la campaña Gemini."""
    if role not in ROLES:
        raise ValueError("Rol P1 desconocido")
    mapping = json.loads((LEGACY_ROOT / "agent_runtime/tool_roles.json").read_text(encoding="utf-8"))
    tools = tuple(mapping["p1_" + role])
    return tools + RCA_EXTRA_TOOLS if role == "rca" else tools


def server_name(role):
    return "tesis_p1_" + role


def _read(name):
    return (PROMPT_DIR / name).read_text(encoding="utf-8")


def compose_prompt(role, variant=None):
    dataset(variant)
    tools = role_tools(role)
    auxiliaries = fill(_read("auxiliaries.md").strip(), {
        "TOOL_COUNT": str(len(tools)), "SERVER": server_name(role), "TOOLS": ", ".join(tools)})
    if role == "rca":
        return fill(_read("rca.md"), {"AUXILIARIES": auxiliaries, "COMMON": common(), "FICHAS": cards_block(variant)})
    role_text = fill(_read("role-%s.md" % role), {"FICHAS": cards_block(variant, cards_for_tools(tools))})
    return "\n\n".join((role_text.strip(), auxiliaries, common(), _read("specialist.md").strip())) + "\n"


def prompt_hashes(variant=None):
    """Hashes de plantillas y de los prompts ya compuestos, para el recibo de preparación."""
    return {"templates": {name: sha256(PROMPTS / name) for name in TEMPLATE_FILES},
            "composed": {role: hashlib.sha256(compose_prompt(role, variant).encode("utf-8")).hexdigest() for role in ROLES}}
