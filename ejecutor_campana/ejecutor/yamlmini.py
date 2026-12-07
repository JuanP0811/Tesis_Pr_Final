"""Lector YAML minimo (subconjunto) para los Deployments fijos de este proyecto.

No es un parser YAML general. Soporta lo que aparece en
`kubectl get deployment -o yaml`: mapas anidados por indentacion, listas con
'- ' (incluyendo '- clave: valor' como primer par de un mapa-elemento),
escalares con o sin comillas, y bloques '|' (se omiten por completo: no se
necesita su contenido en este proyecto, p.ej. la anotacion
last-applied-configuration).

Se eligio esto en vez de una dependencia externa (PyYAML) porque la tarea
exige "Biblioteca estandar de Python (3.x del sistema). Sin red."
"""
from __future__ import annotations

from typing import Any


def _parse_scalar(raw: str) -> Any:
    raw = raw.strip()
    if raw == "" or raw == "null" or raw == "~":
        return None
    if raw == "true":
        return True
    if raw == "false":
        return False
    if len(raw) >= 2 and raw[0] == '"' and raw[-1] == '"':
        return raw[1:-1]
    if len(raw) >= 2 and raw[0] == "'" and raw[-1] == "'":
        return raw[1:-1]
    return raw


class _Lines:
    """Lista de (indent, content) con un cursor, saltando bloques '|'."""

    def __init__(self, text: str):
        items: list[tuple[int, str]] = []
        skip_until_indent_leq: int | None = None
        for raw_line in text.splitlines():
            if raw_line.strip() == "" or raw_line.strip().startswith("#"):
                continue
            indent = len(raw_line) - len(raw_line.lstrip(" "))
            content = raw_line.strip()

            if skip_until_indent_leq is not None:
                if indent > skip_until_indent_leq:
                    continue
                skip_until_indent_leq = None

            items.append((indent, content))
            if content.endswith("|") or content.endswith("|-") or content.endswith("|+"):
                skip_until_indent_leq = indent

        self.items = items
        self.pos = 0

    def peek(self):
        if self.pos >= len(self.items):
            return None
        return self.items[self.pos]

    def advance(self):
        self.pos += 1


def _parse_map(lines: _Lines, indent: int) -> dict:
    result: dict = {}
    while True:
        top = lines.peek()
        if top is None:
            break
        cur_indent, content = top
        if cur_indent != indent or content.startswith("- "):
            break
        if ":" not in content:
            lines.advance()
            continue
        key, _, rest = content.partition(":")
        key = key.strip()
        rest = rest.strip()
        lines.advance()
        if rest == "":
            nxt = lines.peek()
            if nxt is not None and (nxt[0] > indent or (nxt[0] == indent and nxt[1].startswith("- "))):
                result[key] = _parse_block(lines, nxt[0])
            else:
                result[key] = None
        elif rest in ("|", "|-", "|+"):
            result[key] = None
        else:
            result[key] = _parse_scalar(rest)
    return result


def _parse_list(lines: _Lines, indent: int) -> list:
    result: list = []
    while True:
        top = lines.peek()
        if top is None:
            break
        cur_indent, content = top
        if cur_indent != indent or not content.startswith("- "):
            break
        item_text = content[2:]
        item_indent = indent + 2  # posicion logica del contenido tras '- '
        lines.advance()

        if ":" in item_text and not (item_text.startswith('"') or item_text.startswith("'")):
            key, _, rest = item_text.partition(":")
            key = key.strip()
            rest = rest.strip()
            sub_map: dict = {}
            if rest == "":
                nxt = lines.peek()
                if nxt is not None and (
                    nxt[0] > item_indent or (nxt[0] == item_indent and nxt[1].startswith("- "))
                ):
                    sub_map[key] = _parse_block(lines, nxt[0])
                else:
                    sub_map[key] = None
            else:
                sub_map[key] = _parse_scalar(rest)
            # claves adicionales del mismo elemento de lista, indentadas
            # exactamente a item_indent
            rest_of_map = _parse_map(lines, item_indent)
            sub_map.update(rest_of_map)
            result.append(sub_map)
        elif item_text.startswith("- "):
            # lista anidada directamente bajo un '-' (raro en estos ficheros)
            result.append(_parse_list(lines, item_indent))
        else:
            result.append(_parse_scalar(item_text))
    return result


def _parse_block(lines: _Lines, indent: int) -> Any:
    top = lines.peek()
    if top is None:
        return None
    cur_indent, content = top
    if cur_indent < indent:
        return None
    if content.startswith("- "):
        return _parse_list(lines, cur_indent)
    return _parse_map(lines, cur_indent)


def load_yaml(text: str) -> Any:
    lines = _Lines(text)
    first = lines.peek()
    if first is None:
        return None
    return _parse_block(lines, first[0])
