"""All executions are simulated; fixture copies remain under tests/_tmp."""
import ast
import contextlib
import hashlib
import io
import json
from pathlib import Path
import shutil
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from b0_pipeline import __version__, freeze, official, profile, runner, steps
from b0_pipeline.cli import main

ROOT = steps.ROOT
TMP = Path(__file__).resolve().parent / "_tmp"


def protected_hashes():
    return {p.relative_to(ROOT).as_posix(): freeze.sha256(p)
            for directory in ("core", "rca_k8s", "convert", "combine", "drive", "diagnose", "dtf", "mm")
            for p in (ROOT / directory).rglob("*.py")}


def setUpModule():
    global BEFORE
    BEFORE = protected_hashes()


def tearDownModule():
    if BEFORE != protected_hashes():
        raise AssertionError("Protected Python sources changed")


class Fake:
    def __init__(self, fail=None, partial=None, missing=None, base_ok=True):
        self.calls = []
        self.fail, self.partial, self.missing, self.base_ok = fail, partial, missing, base_ok

    def __call__(self, args, cwd, env):
        self.calls.append((args, cwd, env))
        if "verify" in args:
            return SimpleNamespace(returncode=0 if self.base_ok else 2,
                                   stdout='{"status":"OK"}' if self.base_ok else '{}', stderr="")
        module = args[3]
        name = {"b0_drive": "drive", "b0_mm": "mm"}[module]
        work = Path(args[args.index("--work-root" if name == "drive" else "--run-dir") + 1])
        if name == "drive":
            for folder in ("convert", "jobs", "pilot", "k8s", "predictions"):
                (work / folder).mkdir()
            (work / "driver_log.jsonl").write_text("", encoding="utf-8")
            official.write_new(work / "summary.json", {"purpose": "synthetic",
                "cases": [{"case_id": c, "status": "completed"} for c in ("c", "a", "b")]})
            official.write_new(work / "predictions_aggregate.json", {})
            for case, selected, reason in (("a", "svc", None), ("b", None, "TOP_PRIORITY_TIE"),
                                           ("c", None, "NO_ELIGIBLE_CANDIDATE")):
                value = {"selected_service": selected, "abstention_reason": reason}
                official.write_new(work / "predictions" / (case + ".prediction.json"),
                                   {"case_id": case, "variants": {"b0_core": value, "b0_k8s": value}})
        else:
            out = Path(args[args.index("--out-dir") + 1])
            if out.exists() or not out.parent.is_dir():
                raise AssertionError("Invalid batch output contract")
            out.mkdir()
            (out / "diagnoses").mkdir()
            official.write_new(out / "diagnoses_aggregate.json", {"counts": {"diagnosed": 1, "localized_only": 1, "abstained": 1},
                "failed_cases": [{"case_id": "c", "error": "SIMULATED"}] if self.partial == name else []})
            if name == "mm":
                (out / "results").mkdir()
                official.write_new(out / "mm_components.json", {})
                for case in ("a", "b", "c"):
                    if case == self.missing:
                        continue
                    official.write_new(out / "results" / (case + ".result_b0.json"),
                        {"case_id": case, "method": "b0", "repetition": 1, "b0_variant": "b0_mm",
                         "diagnosis": {"ranking": []}, "evidence_records": [], "agent_runs": {},
                         "abstained": case == "b", "abstention_reason": None, "statement": "synthetic",
                         "config_hash": "synthetic", "inference_level": "service", "tie_note": None})
                    official.write_new(out / "diagnoses" / (case + ".diagnosis.json"),
                        {"case_id": case, "status": "abstained" if case == "b" else "diagnosed"})
        return SimpleNamespace(returncode=2 if self.fail == name else 0,
                               stdout="SENSITIVE_CHILD_STDOUT", stderr="SENSITIVE_CHILD_STDERR")


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp(dir=TMP))
        self.work = self.base / "work"
        self.cases = self.base / "cases"
        self.work.mkdir()
        self.cases.mkdir()

    def tearDown(self):
        shutil.rmtree(self.base)

    def run_fake(self, fake=None, **kwargs):
        return runner.run_pipeline("dev", self.cases, self.work, run_command=fake or Fake(), **kwargs)

    def test_profile(self):
        self.assertEqual(__version__, "1.1.0")
        self.assertEqual(profile.PIPELINE_PROFILE["steps"], ["drive", "mm", "official"])
        self.assertEqual(profile.PIPELINE_PROFILE["official_method"], "b0")
        self.assertEqual(profile.PIPELINE_PROFILE["outputs"], {"mm": "diagnoses_mm", "official": "official"})
        self.assertEqual(profile.profile_sha256(), hashlib.sha256(json.dumps(profile.PIPELINE_PROFILE,
            sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest())

    def test_order_exact_commands_environment_and_markers(self):
        fake = Fake()
        result = self.run_fake(fake, cases="a,b,c")
        self.assertEqual(result["status"], "COMPLETED")
        self.assertEqual([r["name"] for r in result["steps"]], ["drive", "mm", "official"])
        py = str(ROOT / ".venv/Scripts/python.exe")
        expected = [
            ([py, "-B", "-m", "b0_drive", "run", "--mode", "dev", "--cases-root", str(self.cases),
              "--work-root", str(self.work), "--cases", "a,b,c"], ROOT / "drive"),
            ([py, "-B", "-m", "b0_mm", "batch", "--run-dir", str(self.work), "--cases-dir", str(self.cases),
              "--out-dir", str(self.work / "diagnoses_mm")], ROOT / "mm")]
        self.assertEqual(len(fake.calls), 2)
        self.assertFalse((self.work / "diagnoses_k8s").exists())
        self.assertFalse((self.work / "diagnoses_dtf").exists())
        for call, wanted in zip(fake.calls, expected):
            self.assertEqual(call[:2], wanted)
            self.assertLessEqual(set(call[2]), {"PATH", "SYSTEMROOT", "PYTHONHASHSEED", "PYTHONDONTWRITEBYTECODE"})
            self.assertEqual(call[2]["PYTHONHASHSEED"], "0")
        self.assertEqual(result["steps"][0]["args"][0], "<ROOT>/.venv/Scripts/python.exe")
        self.assertIn("<CASES>", result["steps"][0]["args"])
        self.assertIn("<WORK>/diagnoses_mm", result["steps"][1]["args"])
        self.assertEqual(result["steps"][1]["args"][3], "<MODULE:mm>")
        self.assertEqual(result["b0"], {"diagnosed": 1, "localized_only": 1, "abstained": 1})
        for reference in ("metrics_only", "metrics_plus_k8s"):
            self.assertEqual(result["ablation_reference"][reference],
                             {"with_candidate": 1, "tie_abstention": 1, "no_candidates": 1})
        self.assertEqual(result["ablation_reference"]["note"], "referencia de ablación; no es una versión de B0")
        self.assertNotIn("counts", result)
        self.assertEqual(set(result["versions"]),
                         {"core", "k8s", "convert", "combine", "drive", "diagnose_lib", "mm", "pipeline"})
        self.assertTrue(all(result["versions"].values()))

    def test_subprocess_boundary(self):
        with patch("b0_pipeline.steps.subprocess.run") as call:
            steps.run_command(["synthetic"], self.base, {"PYTHONHASHSEED": "0"})
        call.assert_called_once_with(["synthetic"], cwd=self.base, env={"PYTHONHASHSEED": "0"},
                                     capture_output=True, text=True, timeout=3600)

    def test_ablation_references_are_independent_and_not_products(self):
        fake = Fake()
        def invoke(args, cwd, env):
            result = fake(args, cwd, env)
            if args[3] == "b0_drive":
                path = self.work / "predictions/a.prediction.json"
                doc = official.read_json(path)
                doc["variants"]["b0_k8s"] = {"selected_service": None,
                                               "abstention_reason": "TOP_PRIORITY_TIE"}
                path.write_bytes(official.canonical(doc))
            return result
        result = self.run_fake(invoke)
        self.assertEqual(result["ablation_reference"]["metrics_only"],
                         {"with_candidate": 1, "tie_abstention": 1, "no_candidates": 1})
        self.assertEqual(result["ablation_reference"]["metrics_plus_k8s"],
                         {"with_candidate": 0, "tie_abstention": 2, "no_candidates": 1})
        self.assertEqual(len(list((self.work / "official").glob("*/result.json"))), 3)

    def test_failure_with_failed_cases_still_stops(self):
        fake = Fake(fail="mm", partial="mm")
        result = self.run_fake(fake)
        self.assertEqual(result["status"], "FAILED")
        self.assertEqual(result["failed_step"], "mm")
        self.assertEqual(result["failed_cases"]["mm"], [{"case_id": "c", "error": "SIMULATED"}])
        self.assertEqual(len(fake.calls), 2)
        self.assertFalse((self.work / "official").exists())

    def test_official_failure_is_fail_fast_and_preserves_artifacts(self):
        with patch.object(official, "build", side_effect=ValueError("SIMULATED")):
            result = self.run_fake()
        self.assertEqual(result["status"], "FAILED")
        self.assertEqual(result["failed_step"], "official")
        self.assertEqual(result["exit_code"], 2)
        self.assertTrue((self.work / "diagnoses_mm/results/a.result_b0.json").exists())

    def test_campaign_requires_freeze_before_steps(self):
        fake = Fake()
        with self.assertRaises(ValueError):
            runner.run_pipeline("campaign", self.cases, self.work, run_command=fake)
        self.assertEqual(fake.calls, [])
        self.assertEqual(list(self.work.iterdir()), [])

    def test_invalid_freeze_before_writes(self):
        fake = Fake()
        with patch.object(freeze, "verify", return_value={"status": "MISMATCH"}):
            with self.assertRaises(ValueError):
                runner.run_pipeline("campaign", self.cases, self.work, self.base / "bad.json", fake)
        self.assertFalse(fake.calls)
        self.assertFalse(list(self.work.iterdir()))

    def test_campaign_base_argument(self):
        frozen = self.base / "freeze.json"
        official.write_new(frozen, {})
        fake = Fake()
        with patch.object(freeze, "verify", return_value={"status": "OK"}):
            result = runner.run_pipeline("campaign", self.cases, self.work, frozen, fake)
        self.assertEqual(result["status"], "COMPLETED")
        self.assertEqual(fake.calls[0][0][-2:], ["--freeze", "../FREEZE.json"])

    def test_work_invalid(self):
        for work in (self.base / "absent", self.cases):
            if work == self.cases:
                (work / "keep").write_text("keep", encoding="utf-8")
            with self.assertRaises(ValueError):
                runner.run_pipeline("dev", self.cases, work, run_command=Fake())

    def test_cases_rejected_in_campaign_cli(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as caught:
            main(["run", "--mode", "campaign", "--cases-root", str(self.cases),
                  "--work-root", str(self.work), "--cases", "a"])
        self.assertEqual(caught.exception.code, 2)
        self.assertEqual(list(self.work.iterdir()), [])

    def test_fail_fast(self):
        for name, count in (("drive", 1), ("mm", 2)):
            with self.subTest(step=name):
                work = self.base / name
                work.mkdir()
                fake = Fake(fail=name)
                result = runner.run_pipeline("dev", self.cases, work, run_command=fake)
                self.assertEqual(result["status"], "FAILED")
                self.assertEqual(result["failed_step"], name)
                self.assertEqual(result["exit_code"], 2)
                self.assertEqual(len(fake.calls), count)
                self.assertTrue((work / "summary.json").exists())
                self.assertFalse((work / "official").exists())

    def test_partial_cases_preserved(self):
        for name in ("mm",):
            with self.subTest(layer=name):
                work = self.base / name
                work.mkdir()
                result = runner.run_pipeline("dev", self.cases, work, run_command=Fake(partial=name))
                self.assertEqual(result["status"], "PARTIAL")
                self.assertIn(name, result["failed_cases"])
                self.assertTrue((work / "official/online__a__b0__r1/result.json").exists())

    def test_official_layout_hash_and_create_only(self):
        self.run_fake()
        out = self.work / "official"
        index = official.read_json(out / "index.json")
        self.assertEqual([x["case_id"] for x in index], ["a", "b", "c"])
        for item in index:
            path = out / item["execution_id"] / "result.json"
            source = official.read_json(self.work / "diagnoses_mm/results" / (item["case_id"] + ".result_b0.json"))
            source["execution_id"] = item["execution_id"]
            source["b0_variant"] = "b0"
            self.assertEqual(official.read_json(path), source)
            self.assertNotIn("b0_mm", path.read_text(encoding="utf-8"))
            self.assertEqual(item["sha256"], freeze.sha256(path))
        before = (out / "index.json").read_bytes()
        with self.assertRaises(FileExistsError):
            official.build(self.work, out)
        self.assertEqual(before, (out / "index.json").read_bytes())

    def test_missing_result(self):
        result = self.run_fake(Fake(missing="b"))
        self.assertEqual(result["status"], "PARTIAL")
        self.assertEqual(result["failed_cases"]["official"], ["b"])
        self.assertEqual(official.read_json(self.work / "official/index.json")[1]["status"], "MISSING_RESULT")

    def test_summary_deterministic_and_silent(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            self.run_fake()
        self.assertEqual(output.getvalue(), "")
        other = self.base / "other"
        other.mkdir()
        runner.run_pipeline("dev", self.cases, other, run_command=Fake())
        data = (self.work / "pipeline_summary.json").read_bytes()
        self.assertEqual(data, (other / "pipeline_summary.json").read_bytes())
        for file in ("pipeline_log.json", "pipeline_summary.json"):
            text = (self.work / file).read_text(encoding="utf-8")
            for forbidden in (str(ROOT), str(self.work), "Chaos", "ground", "truth", "timestamp", "SENSITIVE_CHILD",
                              "b0_dtf", "diagnose_k8s", "dtf", "b0_mm", "b0_core", "b0_k8s"):
                self.assertNotIn(forbidden, text)
        index = (self.work / "official/index.json").read_text(encoding="utf-8")
        for forbidden in ("b0_core", "b0_k8s", "b0_mm", "b0_dtf", "diagnose_k8s", "dtf"):
            self.assertNotIn(forbidden, index)

    def test_cli_exit_and_only_summary(self):
        for status, expected in (("COMPLETED", 0), ("PARTIAL", 2), ("FAILED", 2)):
            with patch("b0_pipeline.cli.run_pipeline", return_value={"status": status}), contextlib.redirect_stdout(io.StringIO()) as out:
                code = main(["run", "--mode", "dev", "--cases-root", str(self.cases), "--work-root", str(self.work)])
            self.assertEqual(code, expected)
            self.assertEqual(out.getvalue().encode(), official.canonical({"status": status}))

    def test_A7_source_inspection(self):
        for path in (ROOT / "pipeline/b0_pipeline").glob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    modules = [a.name.split(".")[0] for a in node.names]
                elif isinstance(node, ast.ImportFrom):
                    modules = [(node.module or "").split(".")[0]]
                else:
                    modules = []
                self.assertFalse(set(modules) & {"socket", "urllib", "http"})
                if "subprocess" in modules:
                    self.assertIn(path.stem, ("steps", "runner"))
                if isinstance(node, ast.Call):
                    self.assertFalse(any(k.arg == "shell" and isinstance(k.value, ast.Constant) and k.value.value for k in node.keywords))
            text = path.read_text(encoding="utf-8")
            for forbidden in ('".env"', "ground", "truth", "evaluator_private", "Chaos"):
                self.assertNotIn(forbidden, text)


class FreezeTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp(dir=TMP))
        self.tree = self.base / "tree"
        self.tree.mkdir()
        p = profile.PIPELINE_PROFILE
        for name, relative in p["packages"].items():
            source = ROOT / relative
            target = self.tree / relative
            target.mkdir(parents=True, exist_ok=True)
            for path in source.rglob("*.py"):
                dest = target / path.relative_to(source)
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, dest)
        # Only code is copied; ancillary inputs are synthetic, not real data.
        for relative in p["topologies"] + p["freeze_files"]:
            dest = self.tree / relative
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text("synthetic\n", encoding="utf-8")
        self.file = self.base / "freeze.json"
        self.fake = Fake()

    def tearDown(self):
        shutil.rmtree(self.base)

    def test_create_verify_and_create_only(self):
        self.assertEqual(freeze.create(self.file, self.tree, self.fake), {"status": "OK"})
        self.assertEqual(freeze.verify(self.file, self.tree, self.fake), {"status": "OK"})
        before = self.file.read_bytes()
        with self.assertRaises(FileExistsError):
            freeze.create(self.file, self.tree, self.fake)
        self.assertEqual(before, self.file.read_bytes())
        args, cwd, env = self.fake.calls[0]
        self.assertEqual(args, [str(self.tree / ".venv/Scripts/python.exe"), "-B", "-m", "b0_drive",
                                "freeze", "verify", "--freeze", "../FREEZE.json"])
        self.assertEqual(cwd, self.tree / "drive")

    def test_detect_each_protected_change(self):
        freeze.create(self.file, self.tree, self.fake)
        paths = ["pipeline/b0_pipeline/__init__.py", "diagnose/b0_diagnose/__init__.py",
                 "mm/b0_mm/__init__.py"]
        paths += profile.PIPELINE_PROFILE["topologies"] + profile.PIPELINE_PROFILE["freeze_files"]
        for relative in paths:
            with self.subTest(path=relative):
                path = self.tree / relative
                before = path.read_bytes()
                path.write_bytes(before + b"\n# changed\n")
                try:
                    result = freeze.verify(self.file, self.tree, self.fake)
                    self.assertEqual(result["status"], "MISMATCH")
                    self.assertIn("files." + relative, result["differences"])
                    self.assertNotIn("changed", str(result))
                finally:
                    path.write_bytes(before)

    def test_base_failure_no_output(self):
        with self.assertRaises(ValueError):
            freeze.create(self.file, self.tree, Fake(base_ok=False))
        self.assertFalse(self.file.exists())

    def test_profile_changes_and_added_source(self):
        freeze.create(self.file, self.tree, self.fake)
        new = self.tree / "mm/b0_mm/new.py"
        new.write_text("# synthetic\n", encoding="utf-8")
        self.assertIn("files.mm/b0_mm/new.py", freeze.verify(self.file, self.tree, self.fake)["differences"])

    def test_changed_profile_hash(self):
        freeze.create(self.file, self.tree, self.fake)
        path = self.tree / "mm/b0_mm/profile.py"
        with path.open("a", encoding="utf-8") as stream:
            stream.write('\nMM_PROFILE["synthetic_test_change"] = True\n')
        result = freeze.verify(self.file, self.tree, self.fake)
        self.assertEqual(result["status"], "MISMATCH")
        self.assertIn("profile_sha256.mm", result["differences"])

    def test_freeze_scope_excludes_retired_inputs(self):
        excluded = ["dtf/b0_dtf/__init__.py", "dtf/topology/topologia.txt",
                    "FREEZE_DIAG.json", "FREEZE_DTF.json"]
        for relative in excluded:
            path = self.tree / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("# synthetic\n", encoding="utf-8")
        freeze.create(self.file, self.tree, self.fake)
        doc = official.read_json(self.file)
        self.assertEqual(set(doc["profile_sha256"]), {"pipeline", "diagnose_lib", "mm"})
        expected = {p.relative_to(self.tree).as_posix()
                    for directory in ("pipeline/b0_pipeline", "diagnose/b0_diagnose", "mm/b0_mm")
                    for p in (self.tree / directory).rglob("*.py")}
        expected.update(["mm/topology/topologia.txt", "FREEZE.json",
                         "REGLAS_EVALUACION_B0.md", "ANEXO_EVALUACION_B0.md"])
        self.assertEqual(set(doc["files"]), expected)
        for relative in excluded:
            self.assertNotIn(relative, doc["files"])
            (self.tree / relative).write_text("# changed\n", encoding="utf-8")
        self.assertEqual(freeze.verify(self.file, self.tree, self.fake), {"status": "OK"})

    def test_existing_historical_freeze_is_not_overwritten(self):
        historical = self.tree / "FREEZE_B0.json"
        historical.write_bytes(b"historical freeze\n")
        with self.assertRaises(FileExistsError):
            freeze.create(historical, self.tree, self.fake)
        self.assertEqual(historical.read_bytes(), b"historical freeze\n")
        self.assertEqual(self.fake.calls, [])

    def test_failed_base_verification_mismatch(self):
        freeze.create(self.file, self.tree, self.fake)
        self.assertEqual(freeze.verify(self.file, self.tree, Fake(base_ok=False))["status"], "MISMATCH")
