"""Entrada local de P1 sin instalación editable. No carga .env ni credenciales."""

from pathlib import Path
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from rca_gpt.p1.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
