"""Control estatico de neutralidad del codigo y documentacion publica."""

from pathlib import Path
import re
import unittest

from rca_exporter.constants import DEFAULT_CANDIDATES

ROOT = Path(__file__).resolve().parents[1]
# Las piezas evitan que la propia lista introduzca las etiquetas que detecta.
FORBIDDEN = tuple("".join(parts).casefold() for parts in (
    ("OO", "M"), ("Crash", "Loop"), ("Image", "Pull", "BackOff"), ("Err", "Image", "Pull"),
    ("CPU", "Stress"), ("Memory", "Stress"), ("memory", "_leak"), ("memory", " leak"),
    ("cpu", "_hog"), ("pod", "-kill"), ("network", "-delay"), ("network", "-loss"),
))
SERVICES = r"\b(?:" + "|".join(re.escape(s) for s in DEFAULT_CANDIDATES) + r")\b"
SCENARIO = r"(?:escenario|scenario)\b"
ASSOCIATION = re.compile(
    rf"(?:{SERVICES}[^.]{{0,200}}{SCENARIO}|{SCENARIO}[^.]{{0,200}}{SERVICES}"
    rf"|(?:servicio\s+afectado|causa\s+ra[ií]z)\s*[:=]\s*[`\"']?{SERVICES})", re.IGNORECASE)


def violations(text):
    lowered = text.casefold()
    return ["termino restringido" for term in FORBIDDEN if term in lowered] + [
        "asociacion servicio/escenario" for _ in ASSOCIATION.finditer(text)]


def scanned_paths():
    # Solo arboles de codigo: no se recorren salidas ni fixtures de datos.
    for folder in ("rca_exporter", "tests"):
        yield from (p for p in (ROOT / folder).rglob("*.py") if "fixtures" not in p.parts)
    for name in ("README.md", "DECISIONES.md", "REPORTE_PRUEBAS.md"):
        yield ROOT / name


class AnonymityTest(unittest.TestCase):
    def test_code_tests_and_public_docs_are_neutral(self):
        findings = []
        for path in scanned_paths():
            findings.extend(f"{path.relative_to(ROOT)}: {reason}"
                            for reason in violations(path.read_text(encoding="utf-8")))
        self.assertEqual(findings, [], "\n".join(findings))

    def test_detector_rejects_constructed_terms_case_insensitively(self):
        for term in FORBIDDEN:
            with self.subTest(term_index=FORBIDDEN.index(term)):
                self.assertTrue(violations("prefix " + term.upper() + " suffix"))

    def test_detector_rejects_service_scenario_associations_in_both_orders(self):
        service = DEFAULT_CANDIDATES[0]
        marker = "escen" + "ario-0042"
        for text in (marker + " -> " + service, service + " -> " + marker, marker + "\n" + service,
                     "servicio " + "afectado: " + service):
            self.assertTrue(violations(text))

    def test_topology_and_generic_telemetry_are_allowed(self):
        self.assertEqual(violations("frontend -> cartservice:80; restart_count; last_terminated"), [])
