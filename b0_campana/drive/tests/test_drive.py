"""Synthetic integration tests: all temporary files stay below tests/_tmp."""

import ast
from datetime import datetime, timezone
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from b0_drive import __version__
from b0_drive import freeze
from b0_drive.cli import main
from b0_drive.runner import run, _stderr_tail

DRIVE = Path(__file__).resolve().parents[1]
T = 1800000000


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat().replace("+00:00", "Z")


def synthetic(root, case="case-dev0001", campaign=False):
    directory = root / case
    directory.mkdir()
    pre, post = (300, 300) if campaign else (120, 240)
    times = list(range(T - pre, T + post, 15))
    services = {}
    entries = []
    for index, service in enumerate(("frontend", "backend", "database")):
        series = {}
        for metric, baseline in (("cpu_usage_cores", 0.1), ("memory_working_set_bytes", 1000000)):
            points = [[t, baseline * (1 + index + (8 if t >= T and index == 0 else 0))]
                      for t in times]
            series[metric] = [{"labels": {"pod": service + "-pod"}, "points": points}]
        series["container_ready"] = [{"points": [[t, 1] for t in times]}]
        services[service] = {"series": series, "over_time": {
            "restarts_increase": {"PRE": [{"value": 0}], "POST": [{"value": 0}]}}}
        entries.extend({"service": service, "ts_ns": str(t * 10**9),
                        "line": "request completed", "container": "server"} for t in times)
    metrics = {"window": {"start": iso(T - pre), "t_inject": iso(T), "end": iso(T + post),
                          "pre_seconds": pre, "post_seconds": post}, "services": services}
    (directory / "metrics.json").write_text(json.dumps(metrics), encoding="utf-8")
    (directory / "logs.jsonl").write_text("".join(json.dumps(e) + "\n" for e in entries), encoding="utf-8")
    (directory / "k8s_state.json").write_text('{"events_grouped": []}', encoding="utf-8")
    return directory


class DriverTests(unittest.TestCase):
    def setUp(self):
        temporary = DRIVE / "tests/_tmp"
        temporary.mkdir(exist_ok=True)
        self.base = Path(tempfile.mkdtemp(dir=temporary))
        self.addCleanup(shutil.rmtree, self.base)
        self.cases = self.base / "cases"
        self.cases.mkdir()
        self.work = self.base / "work"
        self.work.mkdir()

    def load(self, relative):
        return json.loads((self.work / relative).read_bytes())

    def test_real_dev_e2e_and_resume(self):
        synthetic(self.cases)
        process = subprocess.run([sys.executable, "-B", "-m", "b0_drive", "run", "--mode", "dev",
                                  "--cases-root", str(self.cases), "--work-root", str(self.work),
                                  "--cases", "case-dev0001"], cwd=DRIVE,
                                 capture_output=True, text=True, timeout=1800)
        self.assertEqual(process.returncode, 0, process.stderr)
        result = json.loads(process.stdout)
        self.assertEqual(result["counts"]["completed"], 1, result)
        prediction = self.load("predictions/case-dev0001.prediction.json")
        self.assertTrue({"b0_core", "b0_k8s"} <= prediction["variants"].keys())
        report = self.load("pilot/case-dev0001/run_report_v2.json")
        self.assertEqual(report["purpose"], "development_integration_not_reserved_evaluation")
        self.assertEqual(report["frozen_contract_view"]["purpose"], "development_integration")
        self.assertEqual(self.load("convert/permits/case-dev0001.permit.json")["purpose"], "development_integration")
        before = (self.work / "predictions/case-dev0001.prediction.json").read_bytes()
        result = run("dev", self.cases, self.work, cases=["case-dev0001"], resume=True)
        self.assertEqual(result["counts"]["skipped_resume"], 1)
        self.assertEqual(before, (self.work / "predictions/case-dev0001.prediction.json").read_bytes())
        events = [json.loads(line) for line in (self.work / "driver_log.jsonl").read_text().splitlines()]
        self.assertEqual([e["step"] for e in events], ["convert", "pilot", "k8s", "combine", "aggregate", "resume"])

    def test_real_campaign_private_seam_and_public_rejection(self):
        synthetic(self.cases, "case-2001", campaign=True)
        frozen = self.base / "FREEZE.json"
        freeze.create(frozen)
        args = ["run", "--mode", "campaign", "--cases-root", str(self.cases),
                "--work-root", str(self.work), "--freeze", str(frozen), "--cases", "case-2001"]
        self.assertEqual(main(args), 2)
        self.assertEqual(list(self.work.iterdir()), [])
        result = run("campaign", self.cases, self.work, frozen, ["case-2001"],
                     _campaign_expected=("case-2001",))
        self.assertEqual(result["counts"]["completed"], 1, result)
        for path in (self.work / "pilot/case-2001").glob("*.json"):
            self.assertNotIn(b"development_integration", path.read_bytes())
        self.assertEqual(self.load("pilot/case-2001/run_report_v2.json")["purpose"], "campaign_evaluation")
        self.assertEqual(self.load("convert/permits/case-2001.permit.json")["campaign_scope"], ["case-2001"])

    def test_failed_step_continues_no_retry_and_preserves_partial(self):
        bad = synthetic(self.cases)
        (bad / "k8s_state.json").write_text("{", encoding="utf-8")
        synthetic(self.cases, "case-dev0002")
        result = run("dev", self.cases, self.work, cases=["case-dev0001", "case-dev0002"])
        self.assertEqual(result["counts"]["failed"], 1, result)
        self.assertEqual(result["counts"]["completed"], 1, result)
        self.assertEqual(result["cases"][0]["failed_step"], "k8s")
        self.assertTrue(result["cases"][0]["needs_manual_cleanup"])
        marker = self.work / "pilot/case-dev0001/COMPLETED"
        before = marker.read_bytes()
        events = [json.loads(line) for line in (self.work / "driver_log.jsonl").read_text().splitlines()]
        self.assertEqual(sum(e["case_id"] == "case-dev0001" and e["step"] == "k8s" for e in events), 1)
        failed = next(e for e in events if e["status"] == "failed")
        self.assertEqual(failed["exit_code"], 2)
        self.assertTrue(failed["stderr_tail"])
        result = run("dev", self.cases, self.work, cases=["case-dev0001", "case-dev0002"], resume=True)
        self.assertEqual(result["cases"][0]["status"], "needs_manual_cleanup")
        self.assertEqual(result["cases"][1]["status"], "skipped_resume")
        self.assertEqual(marker.read_bytes(), before)

    def test_corrupt_metrics_continues_and_summary_deterministic(self):
        bad = synthetic(self.cases)
        (bad / "metrics.json").write_text("{", encoding="utf-8")
        synthetic(self.cases, "case-dev0002")
        cases = ["case-dev0001", "case-dev0002"]
        first = run("dev", self.cases, self.work, cases=cases)
        self.assertEqual(first["cases"][0]["status"], "failed")
        self.assertEqual(first["cases"][0]["failed_step"], "convert")
        self.assertEqual(first["counts"]["completed"], 1)
        other = self.base / "other"
        other.mkdir()
        second = run("dev", self.cases, other, cases=cases)
        self.assertEqual(first, second)
        self.assertEqual((self.work / "summary.json").read_bytes(), (other / "summary.json").read_bytes())
        text = (self.work / "summary.json").read_text()
        self.assertNotIn(str(self.base), text)
        self.assertNotIn("seconds", text)
        self.assertNotIn("timestamp", text)
        aggregate = self.load("predictions_aggregate.json")
        self.assertEqual(aggregate["missing_cases"], ["case-dev0001"])
        resumed = run("dev", self.cases, self.work, cases=cases, resume=True)
        self.assertEqual(resumed["cases"][0]["status"], "needs_manual_cleanup")
        self.assertEqual(resumed["cases"][0]["failed_step"], "convert")
        events = [json.loads(line) for line in (self.work / "driver_log.jsonl").read_text().splitlines()]
        self.assertEqual(sum(e["case_id"] == "case-dev0001" and e["step"] == "convert" for e in events), 1)

    def test_campaign_freeze_preflight_no_writes(self):
        args = ["run", "--mode", "campaign", "--cases-root", str(self.cases), "--work-root", str(self.work)]
        self.assertEqual(main(args), 2)
        self.assertEqual(list(self.work.iterdir()), [])
        frozen = self.base / "FREEZE.json"
        freeze.create(frozen)
        data = json.loads(frozen.read_bytes())
        data["python"] = "changed"
        frozen.write_bytes(freeze.canonical(data))
        self.assertEqual(main(["freeze", "verify", "--freeze", str(frozen)]), 2)
        self.assertEqual(main(args + ["--freeze", str(frozen)]), 2)
        self.assertEqual(list(self.work.iterdir()), [])

    def test_freeze_create_only_deterministic_cli(self):
        first, second = self.base / "one.json", self.base / "two.json"
        for path in (first, second):
            result = subprocess.run([sys.executable, "-B", "-m", "b0_drive", "freeze", "create", "--out", str(path)],
                                    cwd=DRIVE, capture_output=True, text=True, timeout=1800)
            self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(first.read_bytes(), second.read_bytes())
        self.assertEqual(main(["freeze", "create", "--out", str(first)]), 2)
        self.assertEqual(main(["freeze", "verify", "--freeze", str(first)]), 0)
        self.assertEqual(__version__, "1.0.0")
        data = json.loads(first.read_bytes())
        self.assertTrue(data["profiles"]["rca_k8s"])
        self.assertIn("core/requirements-lock.txt", data["files"])
        self.assertEqual(first.read_bytes(), freeze.canonical(data))

    def test_freeze_copy_changed_added_missing(self):
        root = self.base / "copy"
        root.mkdir()
        # Copy only the freeze allowlist; never enumerate case data.
        for relative in freeze.snapshot()["files"]:
            destination = root / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(freeze.ROOT / relative, destination)
        frozen = self.base / "copy-freeze.json"
        freeze.create(frozen, root=root)
        changed = root / "drive/b0_drive/__init__.py"
        changed.write_bytes(changed.read_bytes() + b"\n# synthetic modification\n")
        (root / "drive/b0_drive/added.py").write_text("# synthetic\n", encoding="utf-8")
        (root / "drive/b0_drive/__main__.py").unlink()
        result = freeze.verify(frozen, root=root)
        self.assertEqual(result["status"], "MISMATCH")
        self.assertEqual(set(result["differences"]), {
            "files.drive/b0_drive/__init__.py", "files.drive/b0_drive/added.py", "files.drive/b0_drive/__main__.py"})

    def test_stderr_redaction_and_source_prohibitions(self):
        lines = ["PRIVATE DATA /absolute/path " + str(n) for n in range(25)]
        tail = _stderr_tail("\n".join(lines))
        self.assertEqual(len(tail), 20)
        self.assertNotIn("PRIVATE", json.dumps(tail))
        for path in (DRIVE / "b0_drive").glob("*.py"):
            source = path.read_text(encoding="utf-8")
            tree = ast.parse(source)
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    names = [a.name for a in node.names]
                elif isinstance(node, ast.ImportFrom):
                    names = [node.module or ""]
                else:
                    names = []
                self.assertFalse({n.split(".")[0] for n in names} & {"socket", "urllib", "http"})
                if isinstance(node, ast.Call):
                    for keyword in node.keywords:
                        if keyword.arg == "shell":
                            self.assertIsInstance(keyword.value, ast.Constant)
                            self.assertIs(keyword.value.value, False)
                if isinstance(node, ast.Constant) and isinstance(node.value, str):
                    self.assertNotIn("guard=False", node.value)
                    self.assertNotIn("disable_guard", node.value)
                    self.assertNotIn(".env", node.value)
            if path.name == "runner.py":
                self.assertNotIn('"metrics.json"', source)
                self.assertNotIn('"logs.jsonl"', source)
                self.assertNotIn('"k8s_state.json"', source)
                self.assertIn("timeout=1800", source)
                self.assertIn('"--integration-pilot"', source)

    def test_nonempty_and_foreign_resume_rejected_without_changes(self):
        sentinel = self.work / "sentinel"
        sentinel.write_bytes(b"preserve")
        for resume in (False, True):
            with self.assertRaises(ValueError):
                run("dev", self.cases, self.work, cases=["case-dev0001"], resume=resume)
            self.assertEqual(list(self.work.iterdir()), [sentinel])
            self.assertEqual(sentinel.read_bytes(), b"preserve")

    def test_write_sites_are_explicit_and_confined(self):
        # Every direct write site must be rooted in work or the explicit freeze output.
        # Downstream destinations are separately explicit in the step argument lists.
        sites = []
        for path in (DRIVE / "b0_drive").glob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                    continue
                method = node.func.attr
                if method in {"write_bytes", "write_text", "mkdir", "unlink", "rename", "replace", "rmdir"}:
                    sites.append((path.name, method, ast.unparse(node.func.value)))
                if method == "open" and node.args and isinstance(node.args[0], ast.Constant):
                    if any(letter in str(node.args[0].value) for letter in "wax+"):
                        sites.append((path.name, "open", ast.unparse(node.func.value)))
        self.assertCountEqual(sites, [
            ("freeze.py", "open", "Path(out)"),
            ("runner.py", "open", "work / 'driver_log.jsonl'"),
            ("runner.py", "open", "work / 'driver_log.jsonl'"),
            ("runner.py", "open", "work / 'driver_log.jsonl'"),
            ("runner.py", "mkdir", "work / name"),
            ("runner.py", "write_bytes", "work / 'summary.json'"),
        ])


if __name__ == "__main__":
    unittest.main()
