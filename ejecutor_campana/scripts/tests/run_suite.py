"""Suite scripts/ y regresion previa del verificador; temporales solo en scripts/."""
import io
import os
from pathlib import Path
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
sys.dont_write_bytecode = True
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
temporary = HERE / "artifacts/tmp"
temporary.mkdir(parents=True, exist_ok=True)
tempfile.tempdir = str(temporary)

if __name__ == "__main__":
    suite = unittest.defaultTestLoader.discover(str(HERE), pattern="test*.py")
    suite.addTests(unittest.defaultTestLoader.loadTestsFromName(
        "tests.test_fase2.Phase2.test_verifier_recalculates_and_detects_forgery"))
    output = io.StringIO()
    result = unittest.TextTestRunner(stream=output, verbosity=2).run(suite)
    text = output.getvalue()
    (HERE / "artifacts/suite_results.txt").write_text(text, encoding="utf-8")
    print(text)
    raise SystemExit(not result.wasSuccessful())
