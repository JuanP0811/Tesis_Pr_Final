"""P1v4 debe ser independiente de p1-0.3.2 congelada (agentes_v2_luna) y de los recursos compartidos antiguos.

Falla si algún archivo ejecutable o de configuración de P1v4 apunta a la carpeta congelada, al venv compartido
(agentes/agentesGPT/.venv-native) o al Codex compartido (Tesis/codex-0.167.2).
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]          # P1v4/agentesGPT
P1V4 = ROOT.parent
PROHIBIDO = re.compile(r"agentes_v2_luna|agentes[/\\]agentesGPT|Tesis[/\\]codex-0\.167\.2", re.IGNORECASE)
EXTENSIONES = {".py", ".sh", ".ps1", ".toml", ".cfg", ".ini", ".bat", ".cmd"}
EXCLUIR = {".venv-native", ".test-work", "__pycache__", "tools"}


def archivos_ejecutables():
    for path in P1V4.rglob("*"):
        if path.is_file() and path.suffix.lower() in EXTENSIONES and not EXCLUIR.intersection(path.parts):
            if path.resolve() != Path(__file__).resolve():
                yield path


def test_ningun_archivo_apunta_a_la_version_congelada_ni_a_recursos_compartidos():
    hallazgos = []
    for path in archivos_ejecutables():
        for numero, linea in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            if PROHIBIDO.search(linea):
                hallazgos.append(f"{path.relative_to(P1V4)}:{numero}: {linea.strip()[:120]}")
    assert not hallazgos, "Rutas fuera de P1v4:\n" + "\n".join(hallazgos)


def test_python_y_codex_propios_de_p1v4():
    assert (ROOT / ".venv-native/Scripts/python.exe").is_file()
    assert (P1V4 / "tools/codex-0.167.2/x86_64-pc-windows-msvc/bin/codex.exe").is_file()
    assert Path(sys.prefix).resolve() == (ROOT / ".venv-native").resolve(), (
        f"Los tests de P1v4 deben correr con su propio venv, no con {sys.prefix}")
