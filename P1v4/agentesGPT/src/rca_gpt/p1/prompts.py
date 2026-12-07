"""Composición determinista de los cinco prompts de P1 a partir de plantillas hasheables."""

import hashlib
import json
import re

from ..fichas import PROMPTS, cards_block, cards_for_tools, common, dataset, fill, template_files
from ..io import ROOT, LEGACY_ROOT, sha256

PROMPT_DIR = ROOT / "prompts" / "p1"
SPECIALISTS = ("metrics", "logs", "traces", "k8s")
ROLES = SPECIALISTS + ("rca",)
RCA_EXTRA_TOOLS = ("read_findings",)
# Fuente que consulta cada especialista (claves de availability del snapshot).
ROLE_SOURCES = {"metrics": "metrics", "logs": "logs", "traces": "traces", "k8s": "kubernetes"}
SKIP_REASON = "source_not_collected"
# p1-0.4.0: una instancia (slot) es una sesión de un rol. La ronda 0 usa el nombre del rol (idéntico a p1-0.3.2);
# las rondas de consulta usan <rol>.r<n>, con carpeta, auditoría, etapa y sondas propias.
SLOT = re.compile(r"^(%s)(?:\.r([1-9]))?$" % "|".join(ROLES))


def role_of(slot):
    """Rol de una instancia: decide herramientas, servidor MCP, fichas y aprobación nativa."""
    match = SLOT.match(slot) if isinstance(slot, str) else None
    if match is None:
        raise ValueError("Rol P1 desconocido")
    return match.group(1)


def ronda_of(slot):
    role_of(slot)
    return int(SLOT.match(slot).group(2) or 0)


def slot_name(role, ronda):
    if role not in ROLES or type(ronda) is not int or not 0 <= ronda <= 9:
        raise ValueError("Instancia P1 inválida")
    return role if ronda == 0 else "%s.r%d" % (role, ronda)


def source_collected(snapshot, role):
    """¿La fuente del especialista está disponible para alguna entidad del caso? (A1, PREREGISTRO_ARREGLO_INFRA)."""
    source = ROLE_SOURCES[role]
    return any((value.get(source) or {}).get("status") == "available"
               for value in snapshot["availability"].values())


# Plantillas de P1 relativas a prompts/. El método común y las fichas de fuente por conjunto de datos están
# en fichas.py (compartido con B1): un arreglo de una ficha no toca el método ni el otro conjunto de datos.
TEMPLATE_FILES = tuple("p1/" + name for name in ("auxiliaries.md", "specialist.md", "rca.md") + tuple(
    "role-%s.md" % name for name in SPECIALISTS)) + tuple(n for n in template_files() if n != "b1.md")
# p1-0.4.0: plantillas nuevas de las rondas de consulta. Las de p1-0.3.2 no se modifican.
ROUND_TEMPLATE_FILES = tuple("p1/" + name for name in ("rca-consultas.md", "rca-ronda.md", "specialist-answer.md"))


def role_tools(role):
    """Herramientas MCP de un rol (o de una instancia de ese rol); el mapa es el mismo de la campaña Gemini."""
    role = role_of(role)
    mapping = json.loads((LEGACY_ROOT / "agent_runtime/tool_roles.json").read_text(encoding="utf-8"))
    tools = tuple(mapping["p1_" + role])
    return tools + RCA_EXTRA_TOOLS if role == "rca" else tools


def server_name(role):
    return "tesis_p1_" + role_of(role)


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


# --------------------------------------------------------------- rondas de consulta (p1-0.4.0)

def _with_data(template, static, key, data):
    """Rellena la plantilla y después inserta datos del modelo, que nunca se interpretan como marcadores."""
    marker = "\u0000%s\u0000" % key
    return fill(template, {**static, key: marker}).replace(marker, json.dumps(data, ensure_ascii=False, indent=2))


def rca_consultas_block(restantes, max_rondas, especialistas, max_consultas):
    """Bloque que se añade al prompt del rca cuando todavía puede consultar."""
    if not especialistas:
        raise ValueError("Sin especialistas disponibles no se ofrecen consultas")
    return fill(_read("rca-consultas.md"), {"RESTANTES": str(restantes), "MAX_RONDAS": str(max_rondas),
                                            "ESPECIALISTAS": ", ".join(especialistas),
                                            "MAX_CONSULTAS": str(max_consultas)}).strip()


FINAL_ROUND_NOTE = ("## Última ronda\nYa no quedan rondas de consulta: entrega el diagnóstico definitivo con "
                    "consultas como lista vacía. Cualquier consulta que incluyas se ignora.")


def _with_context(text, context):
    return text.rstrip("\n") + "\n" + "\nContexto del caso:\n" + json.dumps(context, ensure_ascii=False)


def compose_rca_round(variant, ronda, consultas_vistas, consultas_block, context):
    """Prompt de rca.r<n>: el del rca de p1-0.3.2, el informe de la ronda y el bloque de consultas o de cierre.

    consultas_vistas: lo que el rca preguntó en la ronda anterior y qué hizo el controlador con cada consulta
    (aceptada con su pregunta_id o descartada con su motivo). No incluye su ranking provisional.
    """
    ronda_text = _with_data(_read("rca-ronda.md"), {"RONDA": str(ronda)}, "CONSULTAS", consultas_vistas).strip()
    tail = consultas_block if consultas_block else FINAL_ROUND_NOTE
    return _with_context("\n\n".join((compose_prompt("rca", variant).rstrip("\n"), ronda_text, tail)), context)


def compose_answer(role, variant, preguntas, max_llamadas, context):
    """Prompt de <especialista>.r<n>: rol, auxiliares y método común de p1-0.3.2, sin specialist.md (informe
    general) y con las preguntas cegadas. El especialista no recibe su informe de la ronda 0."""
    if role not in SPECIALISTS:
        raise ValueError("Solo los especialistas responden consultas")
    dataset(variant)
    tools = role_tools(role)
    auxiliaries = fill(_read("auxiliaries.md").strip(), {
        "TOOL_COUNT": str(len(tools)), "SERVER": server_name(role), "TOOLS": ", ".join(tools)})
    role_text = fill(_read("role-%s.md" % role), {"FICHAS": cards_block(variant, cards_for_tools(tools))})
    answer = _with_data(_read("specialist-answer.md"), {"MAX_LLAMADAS": str(max_llamadas)}, "PREGUNTAS", preguntas)
    return _with_context("\n\n".join((role_text.strip(), auxiliaries, common(), answer.strip())), context)


