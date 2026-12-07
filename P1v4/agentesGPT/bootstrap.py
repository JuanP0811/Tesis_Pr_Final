"""Entrada local sin instalación editable. No carga .env ni credenciales."""

from pathlib import Path
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from rca_gpt.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
