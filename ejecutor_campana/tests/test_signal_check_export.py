"""§6j/§6k: exports locales, reloj virtual y dobles; ningun cluster real."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from ejecutor.plan import PlanEntry
from ejecutor.runner import HygieneNotClean
from ejecutor.signal_check import signal_check_from_export
from scripts.verificar_limpieza import verify
from tests.test_runner_integration import _make_campaign, _ready_pods_json, INFRA_DIR


ROOT = Path(__file__).resolve().parents[1]


class TestSignalExport(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="signal-export-", dir=ROOT)
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "metrics.json"
        self.baseline = {"svc": {"cpu": [10], "mem": [10]}}
        self.metrics = {"svc": ("cpu", "mem")}

    def check(self, cpu, mem=None):
        self.path.write_text(json.dumps({"services": {"svc": {"PRE": {
            "cpu": cpu, "mem": mem if mem is not None else [10] * 6}}}}), encoding="utf-8")
        return signal_check_from_export(str(self.path), self.baseline, self.metrics)

    def test_clean_export_and_two_outliers_pass(self):
        result = self.check([20, 20, 10, 20, 10, 10])
        self.assertTrue(result["ok"])
        self.assertEqual(result["rachas"], {"svc/cpu": 2, "svc/mem": 0})

    def test_three_at_start_fail_despite_clean_end(self):
        result = self.check([20, 20, 20, 10, 10, 10])
        self.assertFalse(result["ok"])
        self.assertEqual(result["metricas_fuera_de_banda"], ["svc/cpu"])
        self.assertEqual(result["rachas"]["svc/cpu"], 3)

    def test_mem_only_upper_limit(self):
        self.assertTrue(self.check([10] * 6, [0] * 6)["ok"])
        result = self.check([10] * 6, [20] * 3 + [10] * 3)
        self.assertEqual(result["metricas_fuera_de_banda"], ["svc/mem"])

    def test_insufficient_samples_fail_closed(self):
        result = self.check([10, 10])
        self.assertFalse(result["ok"])
        self.assertEqual(result["metricas_fuera_de_banda"], ["svc/cpu:sin_datos"])

    def test_missing_file_malformed_json_and_schema_fail_closed(self):
        for content in (None, "{", "[]", '{"services": null}', '{"services": {"svc": []}}'):
            with self.subTest(content=content):
                if content is not None:
                    self.path.write_text(content, encoding="utf-8")
                result = signal_check_from_export(str(self.path), self.baseline, self.metrics)
                self.assertFalse(result["ok"])
                self.assertEqual(result["metricas_fuera_de_banda"],
                                 ["svc/cpu:sin_datos", "svc/mem:sin_datos"])

    def test_missing_baseline_fails_closed(self):
        self.check([10] * 6)
        result = signal_check_from_export(str(self.path), {}, self.metrics)
        self.assertFalse(result["ok"])
        self.assertEqual(len(result["metricas_fuera_de_banda"]), 2)

    def test_custom_consecutive_required(self):
        self.check([20, 20, 10])
        result = signal_check_from_export(str(self.path), self.baseline, self.metrics, 2)
        self.assertFalse(result["ok"])


class TestExportRunner(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="export-runner-", dir=ROOT)
        self.addCleanup(self.tmp.cleanup)
        self.c, self.exe, self.clock, self.state, self.truth = _make_campaign(self.tmp.name)
        self.entry = PlanEntry(0, "case-2001", "cpu", "checkoutservice")
        self.clean = {"ok": True, "metricas_fuera_de_banda": [], "rachas": {"checkoutservice/cpu": 0}}
        self.dirty = {"ok": False, "metricas_fuera_de_banda": ["checkoutservice/cpu"],
                      "rachas": {"checkoutservice/cpu": 3}}

    def saved(self):
        return json.loads((Path(self.truth.path).parent / "casos" / self.entry.case_id /
                           "limpieza.json").read_text(encoding="utf-8"))

    def test_clean_export_real_check_passes(self):
        outcome = self.c.run_case(self.entry)
        self.assertFalse(outcome.excluded)
        self.assertEqual(self.saved()["estado"], "limpio")
        self.assertTrue(self.saved()["c_senal"]["ok"])
        events = [json.loads(line) for line in Path(self.c.execution_log.private_path).read_text(
            encoding="utf-8").splitlines()]
        event = next(event for event in events if event["fase"] == "senal_export")
        self.assertEqual(set(event["rachas"]), {"checkoutservice/cpu", "checkoutservice/mem",
                         "currencyservice/cpu", "productcatalogservice/cpu", "productcatalogservice/mem"})

    def test_failed_attempt_raises_after_restore_and_saves_export_signal(self):
        self.c._retry_index = 0
        with patch("ejecutor.runner.signal_check_from_export", return_value=self.dirty):
            with self.assertRaises(HygieneNotClean):
                self.c._run_attempt(self.entry)
        self.assertEqual(self.truth.records()[-1]["restore_result"], "ok")
        self.assertEqual(self.saved()["c_senal"]["metricas_fuera_de_banda"], ["checkoutservice/cpu"])
        self.assertFalse(self.saved()["c_senal"]["ok"])

    def test_retry_then_clean_exports_and_restores_twice(self):
        restore = Mock(wraps=self.c._restore)
        self.c._restore = restore
        self.clock.sleep = Mock(wraps=self.clock.sleep)
        with patch("ejecutor.runner.signal_check_from_export", side_effect=[self.dirty, self.clean]) as check:
            outcome = self.c.run_case(self.entry)
        self.assertFalse(outcome.excluded)
        self.assertFalse(outcome.retryable)
        self.assertEqual(check.call_count, 2)
        self.assertEqual(len(self.c.exporter.runner.calls), 2)
        self.assertEqual(restore.call_count, 2)
        self.clock.sleep.assert_any_call(420)
        self.assertIn("--overwrite", self.c.exporter.runner.calls[1][0])
        self.assertEqual(self.saved()["estado"], "limpio")
        self.assertIn(self.entry.case_id, self.state.completed_case_ids)

    def test_three_failures_exclude_and_stop_plan(self):
        self.c._restore = Mock(wraps=self.c._restore)
        next_entry = PlanEntry(1, "case-2002", "memory", "productcatalogservice")
        with patch("ejecutor.runner.signal_check_from_export", return_value=self.dirty) as check:
            with self.assertRaises(HygieneNotClean):
                self.c.run_plan([self.entry, next_entry])
        self.assertEqual(check.call_count, 3)
        self.assertEqual(len(self.c.exporter.runner.calls), 3)
        self.assertEqual(self.c._restore.call_count, 3)
        self.assertIn(self.entry.case_id, self.state.excluded_case_ids)
        self.assertNotIn(next_entry.case_id, self.state.completed_case_ids)
        self.assertEqual(self.truth.records()[-1]["estado"], "excluido")
        self.assertFalse(self.saved()["c_senal"]["ok"])

    def test_missing_export_metrics_retries_and_stops(self):
        original = self.c.exporter.export_case
        def without_metrics(**kwargs):
            result = original(**kwargs)
            (Path(self.c.output_dir_cases) / self.entry.case_id / "metrics.json").unlink()
            return result
        self.c.exporter.export_case = without_metrics
        with self.assertRaises(HygieneNotClean) as ctx:
            self.c.run_case(self.entry)
        self.assertIn("c_logs_export: logs_sin_datos", ctx.exception.problems)
        self.assertTrue(all(problem.endswith(":sin_datos") for problem in ctx.exception.problems
                            if problem.startswith("c_senal_export:")))
        self.assertEqual(self.truth.records()[-1]["estado"], "excluido")

    def test_failed_export_uses_live_signal_fallback(self):
        self.c.exporter.runner.returncode = 3
        with patch("ejecutor.runner.signal_check_from_export") as check:
            self.c.run_case(self.entry)
        check.assert_not_called()
        self.assertTrue(self.saved()["c_senal"]["ok"])

    def test_real_export_checks_checkout_mem_not_only_currency_override(self):
        original = self.c.exporter.export_case
        def dirty_memory(**kwargs):
            result = original(**kwargs)
            path = Path(self.c.output_dir_cases) / self.entry.case_id / "metrics.json"
            doc = json.loads(path.read_text(encoding="utf-8"))
            doc["services"]["checkoutservice"]["PRE"]["mem"] = [20] * 3 + [10] * 3
            path.write_text(json.dumps(doc), encoding="utf-8")
            return result
        self.c.exporter.export_case = dirty_memory
        with self.assertRaises(HygieneNotClean) as ctx:
            self.c.run_case(self.entry)
        self.assertEqual(ctx.exception.problems, ["c_senal_export: checkoutservice/mem"])

    def test_final_snapshot_window_detects_restart_after_pre_counter_reset(self):
        for kind in ("cpu", "loss"):
            with self.subTest(kind=kind):
                c, exe, clock, state, truth = _make_campaign(str(Path(self.tmp.name) / kind))
                calls = 0
                injected = False
                def pods():
                    nonlocal calls
                    calls += 1
                    doc = _ready_pods_json()
                    cs = doc["items"][0]["status"]["containerStatuses"][0]
                    cs["restartCount"] = 4 if calls == 1 else (1 if injected else 0)
                    cs["lastState"] = {"terminated": {"reason": "Error"}}
                    return doc
                original = c.kubectl.executor
                def inject(argv):
                    nonlocal injected
                    result = original(argv)
                    if "apply" in argv:
                        injected = True
                    return result
                c.kubectl.executor = inject
                c.pods_provider = pods
                c.networkchaos_template_loss = str(Path(INFRA_DIR) / "smoke-loss-checkout.yaml")
                c.networkchaos_get_provider = lambda name: {"metadata": {
                    "creationTimestamp": clock.now().isoformat().replace("+00:00", "Z")}}
                c._retry_index = 0
                outcome = c._run_attempt(PlanEntry(0, "case-2001", kind, "checkoutservice"))
                record = truth.records()[-1]
                self.assertEqual(record["reinicio_inducido_por_falla"], kind == "loss")
                if kind == "cpu":
                    self.assertTrue(any("(b)" in reason for reason in outcome.contamination_reasons))
                else:
                    self.assertEqual(outcome.contamination_reasons, [])

    def test_verifier_signal_only_is_dudoso_temporal_failure_not_comprobado(self):
        self.c.run_case(self.entry)
        baseline_path = Path(self.tmp.name) / "baseline.json"
        baseline_path.write_text(json.dumps(self.c.signal_baseline), encoding="utf-8")
        metrics_path = Path(self.c.output_dir_cases) / self.entry.case_id / "metrics.json"
        doc = json.loads(metrics_path.read_text(encoding="utf-8"))
        doc["services"]["checkoutservice"]["PRE"]["cpu"] = [20] * 3
        metrics_path.write_text(json.dumps(doc), encoding="utf-8")
        private = Path(self.truth.path).parent / "casos"
        def report():
            return verify(self.c.output_dir_cases, self.truth.path, None, baseline_path, private)
        result = report()
        self.assertFalse(result["ok"])
        self.assertEqual(result["casos"][0]["estado"], "dudoso")
        self.assertTrue(result["casos"][0]["a_temporal_ok"])
        self.assertIn("discrepancia c_senal", result["casos"][0]["errores"])
        self.truth.append_case({"case_id": "case-old", "t_inject": self.truth.records()[0]["t_inject"]})
        result = report()
        self.assertFalse(result["casos"][0]["a_temporal_ok"])
        self.assertEqual(result["casos"][0]["estado"], "no_comprobado")


if __name__ == "__main__":
    unittest.main()
