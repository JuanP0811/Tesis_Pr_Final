import ast
from contextlib import redirect_stderr, redirect_stdout
import io
from pathlib import Path
import runpy
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

from b0_diagnose import DiagnoseError
from b0_diagnose.cli import main
from b0_diagnose.freeze import (canonical_json, create_freeze, file_sha256,
                                read_json, verify_freeze, write_new)
from tests.fixtures import case, save_case


class FilesystemTests(unittest.TestCase):
    def setUp(self):
        parent = Path(__file__).resolve().parent / "_tmp"
        self.work = Path(tempfile.mkdtemp(dir=parent))
        self.addCleanup(shutil.rmtree, self.work)

    def invoke(self, args):
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            code = main([str(arg) for arg in args])
        return code, stdout.getvalue(), stderr.getvalue()

    def synthetic_run(self):
        run = self.work / "run"
        save_case(run, "a-diagnosed", case(signals=["mem"]))
        save_case(run, "b-broken", case(signals=["cpu"]))
        save_case(run, "c-tie", case(services=("z-source", "a-symptom"), signals=["cpu"]))
        (run / "k8s" / "b-broken.json").write_text("{invalid", encoding="utf-8")
        write_new(run / "summary.json", {"cases": 3})
        write_new(run / "predictions_aggregate.json", {"cases": ["a-diagnosed", "b-broken", "c-tie"]})
        return run

    def diagnose_args(self, run, out):
        return ["diagnose", "--pilot-dir", run / "pilot" / "a-diagnosed",
                "--k8s-json", run / "k8s" / "a-diagnosed.json", "--prediction-json",
                run / "predictions" / "a-diagnosed.prediction.json",
                "--case-id", "a-diagnosed", "--out", out]

    def test_cli_create_only_and_canonical_determinism(self):
        run = self.synthetic_run()
        out = self.work / "one.json"
        self.assertEqual(self.invoke(self.diagnose_args(run, out))[0], 0)
        first = out.read_bytes()
        self.assertEqual(first, canonical_json(read_json(out)).encode("utf-8"))
        self.assertTrue(first.endswith(b"\n"))
        self.assertIn("Causa raíz".encode("utf-8"), first)
        self.assertEqual(self.invoke(self.diagnose_args(run, out))[0], 2)
        self.assertEqual(first, out.read_bytes())
        second = self.work / "two.json"
        self.assertEqual(self.invoke(self.diagnose_args(run, second))[0], 0)
        self.assertEqual(first, second.read_bytes())
        self.assertNotIn(str(self.work), first.decode("utf-8"))
        hashes = read_json(out)["inputs_sha256"]
        self.assertEqual(hashes["k8s"], file_sha256(run / "k8s" / "a-diagnosed.json"))

    def test_cli_missing_parent(self):
        run = self.synthetic_run()
        self.assertEqual(self.invoke(self.diagnose_args(run, self.work / "missing" / "out.json"))[0], 2)
        self.assertFalse((self.work / "missing").exists())

    def test_module_entrypoint(self):
        run = self.synthetic_run()
        args = self.diagnose_args(run, self.work / "entrypoint.json")
        with patch.object(sys, "argv", ["b0_diagnose", *map(str, args)]):
            with self.assertRaises(SystemExit) as exit_context:
                runpy.run_module("b0_diagnose", run_name="__main__")
        self.assertEqual(exit_context.exception.code, 0)

    def test_batch_three_cases_continues_and_orders(self):
        run = self.synthetic_run()
        out = self.work / "batch"
        code, _, _ = self.invoke(["batch", "--run-dir", run, "--out-dir", out])
        self.assertEqual(code, 0)
        aggregate = read_json(out / "diagnoses_aggregate.json")
        self.assertEqual(aggregate["counts"], {"diagnosed": 1, "localized_only": 0, "abstained": 1})
        self.assertEqual([d["case_id"] for d in aggregate["diagnoses"]], ["a-diagnosed", "c-tie"])
        self.assertEqual(aggregate["failed_cases"], [{"case_id": "b-broken", "error_code": "INPUT_INVALID"}])
        self.assertIsNone(aggregate["freeze"])
        self.assertEqual(sorted(p.name for p in (out / "diagnoses").iterdir()),
                         ["a-diagnosed.diagnosis.json", "c-tie.diagnosis.json"])
        self.assertEqual(self.invoke(["batch", "--run-dir", run, "--out-dir", out])[0], 2)
        repeat = self.work / "repeat"
        self.assertEqual(self.invoke(["batch", "--run-dir", run, "--out-dir", repeat])[0], 0)
        self.assertEqual((out / "diagnoses_aggregate.json").read_bytes(),
                         (repeat / "diagnoses_aggregate.json").read_bytes())

    def test_batch_missing_parent(self):
        run = self.synthetic_run()
        parent = self.work / "missing"
        self.assertEqual(self.invoke(["batch", "--run-dir", run, "--out-dir", parent / "out"])[0], 2)
        self.assertFalse(parent.exists())

    def test_forbidden_content_never_reaches_aggregate_or_freeze(self):
        run = self.synthetic_run()
        (run / "predictions" / "Chaos-case.prediction.json").write_text("{invalid", encoding="utf-8")
        out = self.work / "batch"
        code, stdout, stderr = self.invoke(["batch", "--run-dir", run, "--out-dir", out])
        self.assertEqual(code, 2)
        self.assertFalse(out.exists())
        self.assertNotIn("Chaos", stdout + stderr)
        with self.assertRaisesRegex(DiagnoseError, "INPUT_INCONSISTENT"):
            write_new(self.work / "out.json", {"path": "ground-file.json"})
        self.assertFalse((self.work / "out.json").exists())

    def test_batch_freeze_mismatch_no_output(self):
        run = self.synthetic_run()
        local = self.work / "localization.json"
        write_new(local, {"synthetic": 1})
        frozen = self.work / "FREEZE.json"
        create_freeze(frozen, local, run)
        (run / "summary.json").write_text("{}\n", encoding="utf-8")
        out = self.work / "batch"
        code, stdout, _ = self.invoke(["batch", "--run-dir", run, "--out-dir", out,
                                      "--freeze", frozen, "--localization-freeze", local])
        self.assertEqual(code, 2)
        self.assertEqual(__import__("json").loads(stdout)["status"], "MISMATCH")
        self.assertFalse(out.exists())

    def test_batch_freeze_requires_localization_argument(self):
        run = self.synthetic_run()
        out = self.work / "batch"
        code, _, stderr = self.invoke(["batch", "--run-dir", run, "--out-dir", out,
                                      "--freeze", self.work / "absent.json"])
        self.assertEqual(code, 2)
        self.assertIn("LOCALIZATION_FREEZE_REQUIRED", stderr)
        self.assertFalse(out.exists())

    def test_batch_with_valid_freeze(self):
        run = self.synthetic_run()
        local = self.work / "localization.json"
        write_new(local, {"synthetic": 1})
        frozen = self.work / "FREEZE.json"
        create_freeze(frozen, local, run)
        out = self.work / "batch"
        self.assertEqual(self.invoke(["batch", "--run-dir", run, "--out-dir", out,
                                      "--freeze", frozen, "--localization-freeze", local])[0], 0)
        self.assertEqual(read_json(out / "diagnoses_aggregate.json")["freeze"],
                         {"status": "OK", "sha256": file_sha256(frozen)})

    def test_freeze_cli_create_verify_and_create_only(self):
        run = self.synthetic_run()
        local = self.work / "localization.json"
        write_new(local, {"synthetic": 1})
        frozen = self.work / "FREEZE.json"
        args = ["freeze", "create", "--out", frozen, "--localization-freeze", local, "--run-dir", run]
        self.assertEqual(self.invoke(args)[0], 0)
        self.assertEqual(self.invoke(args)[0], 2)
        code, stdout, _ = self.invoke(["freeze", "verify", "--freeze", frozen,
                                      "--localization-freeze", local, "--run-dir", run])
        self.assertEqual(code, 0)
        self.assertEqual(stdout, canonical_json({"status": "OK"}))
        self.assertEqual(verify_freeze(frozen), {"status": "OK"})
        document = read_json(frozen)
        self.assertEqual(len(document["python_sha256"]), 7)
        self.assertEqual(document["localization_freeze"]["path"], "localization.json")
        self.assertEqual(document["run"]["path"], "run")
        self.assertNotIn(str(self.work), frozen.read_text(encoding="utf-8"))

    def test_freeze_detects_modified_python_on_copy(self):
        # Se copian únicamente las siete fuentes; nunca se modifica el paquete activo.
        source = Path(__file__).resolve().parents[1] / "b0_diagnose"
        copied = self.work / "package-copy"
        copied.mkdir()
        for path in source.glob("*.py"):
            (copied / path.name).write_bytes(path.read_bytes())
        local = self.work / "localization.json"
        write_new(local, {"synthetic": 1})
        frozen = self.work / "FREEZE.json"
        with patch("b0_diagnose.freeze._package_dir", return_value=copied):
            create_freeze(frozen, local)
            self.assertEqual(verify_freeze(frozen), {"status": "OK"})
            with (copied / "rules.py").open("a", encoding="utf-8") as stream:
                stream.write("\n# synthetic mutation\n")
            result = verify_freeze(frozen)
            self.assertEqual(result["status"], "MISMATCH")
            self.assertIn("python_sha256.rules.py", result["differences"])

    def test_freeze_detects_localization_change(self):
        local = self.work / "localization.json"
        write_new(local, {"synthetic": 1})
        frozen = self.work / "FREEZE.json"
        create_freeze(frozen, local)
        local.write_text('{"synthetic": 2}\n', encoding="utf-8")
        code, stdout, _ = self.invoke(["freeze", "verify", "--freeze", frozen])
        self.assertEqual(code, 2)
        self.assertIn("localization_freeze.sha256", stdout)

    def test_freeze_detects_aggregate_and_relative_path_changes(self):
        run = self.synthetic_run()
        local = self.work / "localization.json"
        write_new(local, {"synthetic": 1})
        frozen = self.work / "FREEZE.json"
        create_freeze(frozen, local, run)
        other = self.work / "other.json"
        other.write_bytes(local.read_bytes())
        result = verify_freeze(frozen, other, run)
        self.assertIn("localization_freeze.path", result["differences"])
        (run / "predictions_aggregate.json").write_text("{}", encoding="utf-8")
        result = verify_freeze(frozen, local, run)
        self.assertIn("run.sha256.predictions_aggregate.json", result["differences"])

    def test_freeze_invalid_missing_and_no_parent(self):
        missing = self.work / "missing.json"
        self.assertEqual(verify_freeze(missing)["status"], "MISMATCH")
        invalid = self.work / "invalid.json"
        invalid.write_text("[]", encoding="utf-8")
        self.assertEqual(verify_freeze(invalid)["status"], "MISMATCH")
        self.assertEqual(self.invoke(["freeze", "create", "--out", self.work / "absent" / "out.json",
                                      "--localization-freeze", invalid])[0], 2)
        self.assertFalse((self.work / "absent").exists())

    def test_json_nan_rejected_without_output(self):
        run = self.synthetic_run()
        prediction = run / "predictions" / "a-diagnosed.prediction.json"
        prediction.write_text('{"value": NaN}', encoding="utf-8")
        out = self.work / "out.json"
        self.assertEqual(self.invoke(self.diagnose_args(run, out))[0], 2)
        self.assertFalse(out.exists())
        with self.assertRaises(ValueError):
            write_new(out, {"value": float("inf")})
        self.assertFalse(out.exists())


class SourceInspectionTests(unittest.TestCase):
    def test_a8_imports_and_io_sites(self):
        package = Path(__file__).resolve().parents[1] / "b0_diagnose"
        observed_reads, observed_writes = [], []
        for path in sorted(package.glob("*.py")):
            source = path.read_text(encoding="utf-8")
            tree = ast.parse(source)
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    names = [alias.name.split(".")[0] for alias in node.names]
                elif isinstance(node, ast.ImportFrom) and node.level == 0:
                    names = [(node.module or "").split(".")[0]]
                else:
                    names = []
                for name in names:
                    self.assertNotIn(name, {"socket", "urllib", "http", "subprocess"})
                    self.assertIn(name, sys.stdlib_module_names)
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                    if node.func.attr in {"read_bytes", "read_text"}:
                        observed_reads.append((path.name, node.func.attr))
                    if node.func.attr in {"open", "write_text", "write_bytes", "mkdir", "unlink", "rmdir"}:
                        observed_writes.append((path.name, node.func.attr))
                        if node.func.attr == "open":
                            self.assertEqual(node.args[0].value, "x")
            for excluded in [".env", "core/", "convert/", "combine/", "rca_k8s/", "drive/"]:
                self.assertNotIn(excluded, source)
        # Inventario cerrado de sitios de E/S para hacer visibles ampliaciones futuras.
        self.assertEqual(observed_reads, [("cli.py", "read_bytes"),
                                         ("freeze.py", "read_bytes"), ("freeze.py", "read_bytes")])
        self.assertEqual(observed_writes, [("cli.py", "mkdir"), ("cli.py", "mkdir"), ("freeze.py", "open")])

    def test_runtime_read_and_write_allowlist(self):
        # Instrumenta las lecturas del diagnóstico y comprueba sus cuatro entradas exactas.
        parent = Path(__file__).resolve().parent / "_tmp"
        work = Path(tempfile.mkdtemp(dir=parent))
        self.addCleanup(shutil.rmtree, work)
        run = work / "run"
        save_case(run, "synthetic", case(signals=["cpu"]))
        from b0_diagnose.cli import _case
        reads = []
        original = Path.read_bytes

        def observed(path):
            reads.append(path.resolve())
            return original(path)

        with patch.object(Path, "read_bytes", observed):
            result = _case("synthetic", run / "pilot" / "synthetic",
                           run / "k8s" / "synthetic.json", run / "predictions" / "synthetic.prediction.json")
        self.assertEqual(result["status"], "diagnosed")
        expected = [run / "pilot" / "synthetic" / "ranking_decision_v2.json",
                    run / "pilot" / "synthetic" / "heuristic_findings_v2.json",
                    run / "k8s" / "synthetic.json", run / "predictions" / "synthetic.prediction.json"]
        self.assertEqual(reads, [p.resolve() for p in expected])
