import io
import unittest
from contextlib import redirect_stdout

from ejecutor.cli import main


class TestCliConfirmRealGate(unittest.TestCase):
    def test_run_without_confirm_real_exits_2_and_prints_commands(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = main(
                [
                    "run",
                    "--plan",
                    "plan.json",
                    "--registro-privado",
                    "x.jsonl",
                    "--output-dir",
                    "out",
                    "--topology-file",
                    "topo.txt",
                    "--estado-out",
                    "estado.json",
                ]
            )
        self.assertEqual(code, 2)
        self.assertIn("dry-run", buf.getvalue())
        self.assertIn("--confirm-real", buf.getvalue())

    def test_restore_without_confirm_real_exits_2(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = main(["restore"])
        self.assertEqual(code, 2)
        self.assertIn("--confirm-real", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
