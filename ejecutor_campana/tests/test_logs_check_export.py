"""Exports sinteticos y reintentos con restauracion simulada."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from ejecutor.logs_check import logs_check_from_export
from ejecutor.plan import PlanEntry
from ejecutor.runner import HygieneNotClean
from tests.test_runner_integration import _make_campaign

ROOT = Path(__file__).resolve().parents[1]


class LogsCheckTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "metrics.json"
        self.path.with_name("manifest.json").write_text(json.dumps({"parameters": {
            "candidates_effective": ["a", "b"]}}), encoding="utf-8")

    def check(self, pre, post):
        self.path.write_text(json.dumps({"log_volume": {
            svc: {"PRE": {"lines": pre}, "POST": {"lines": post}}
            for svc in ("a", "b")}}), encoding="utf-8")
        return logs_check_from_export(self.path)

    def test_normal(self):
        self.assertTrue(self.check(1, 2)["ok"])

    def test_empty_pre(self):
        self.assertEqual(self.check(0, 2)["motivos"], ["logs_vacios_pre"])

    def test_empty_post(self):
        self.assertEqual(self.check(2, 0)["motivos"], ["logs_vacios_post"])

    def test_invalid_or_missing_counts_fail_closed(self):
        self.assertEqual(logs_check_from_export(self.path)["motivos"], ["logs_sin_datos"])
        self.check(1, 2)
        self.path.write_text('{"log_volume":{"a":{}}}', encoding="utf-8")
        self.assertFalse(logs_check_from_export(self.path)["ok"])

    def test_retry_restores_waits_then_succeeds(self):
        self.run_campaign(False)

    def test_exhaustion_excludes_and_stops(self):
        self.run_campaign(True)

    def run_campaign(self, always_empty):
        c, _, clock, state, _ = _make_campaign(self.tmp.name)
        original = c.exporter.export_case
        calls = 0
        def export(**kwargs):
            nonlocal calls
            result = original(**kwargs)
            calls += 1
            if always_empty or calls == 1:
                path = Path(c.output_dir_cases) / kwargs["case_id"] / "metrics.json"
                doc = json.loads(path.read_text(encoding="utf-8"))
                for phases in doc["log_volume"].values():
                    phases["PRE"]["lines"] = 0
                path.write_text(json.dumps(doc), encoding="utf-8")
            return result
        c.exporter.export_case = export
        c._restore = Mock(wraps=c._restore)
        clock.sleep = Mock(wraps=clock.sleep)
        entry = PlanEntry(0, "case-9001", "cpu", "checkoutservice")
        if always_empty:
            with self.assertRaises(HygieneNotClean) as ctx:
                c.run_plan([entry, PlanEntry(1, "case-9002", "cpu", "checkoutservice")])
            self.assertEqual(ctx.exception.problems, ["c_logs_export: logs_vacios_pre"])
            self.assertIn(entry.case_id, state.excluded_case_ids)
            self.assertNotIn("case-9002", state.completed_case_ids)
        else:
            self.assertFalse(c.run_case(entry).excluded)
            self.assertIn(entry.case_id, state.completed_case_ids)
        self.assertEqual(calls, 3 if always_empty else 2)
        self.assertEqual(c._restore.call_count, calls)
        clock.sleep.assert_any_call(420)
