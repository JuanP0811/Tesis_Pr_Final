"""Regresiones fase2: exclusivamente dobles/reloj virtual y archivos temporales."""
import copy
import datetime as dt
import json
from pathlib import Path
import tempfile
import unittest

from ejecutor.cleanliness import temporal_check
from ejecutor.exporter import ExporterClient
from ejecutor.hygiene import foreign_annotations
from ejecutor.kubeclient import ForbiddenKubectlCommand
from ejecutor.plan import PlanEntry
from ejecutor.runner import HygieneNotClean, SignalNotSteady
from ejecutor.signal_check import band_from_baseline, in_band, wait_for_steady_state
from ejecutor.state import CampaignState
from ejecutor.tinject import parse_rfc3339, t_inject_from_networkchaos
from scripts.verificar_limpieza import main as verify_main, verify
from tests.test_runner_integration import _make_campaign, _ready_pods_json, FakeExporterRunner, INFRA_DIR


class Phase2(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.c, self.exe, self.clock, self.state, self.truth = _make_campaign(self.tmp.name)
        self.entry = PlanEntry(0, "case-2001", "cpu", "checkoutservice")

    def iso(self, offset=0):
        return (self.clock.now() + dt.timedelta(seconds=offset)).isoformat().replace("+00:00", "Z")

    def ready(self):
        pods = _ready_pods_json()
        for pod in pods["items"]:
            pod["status"]["conditions"][0]["lastTransitionTime"] = "2020-01-01T00:00:00Z"
        return pods

    def test_cpu_then_every_fault_waits_from_restore(self):
        for kind, service, var in (("cpu", "checkoutservice", None), ("memory", "productcatalogservice", None),
                ("oom", "currencyservice", None), ("crashloop", "checkoutservice", "SHIPPING_SERVICE_ADDR"),
                ("delay", "checkoutservice", None), ("loss", "checkoutservice", None)):
            with self.subTest(kind=kind):
                self.c.params["same_service_cooldown_buffer_seconds"] = 0
                self.c.pods_provider = self.ready
                first = self.c.run_case(PlanEntry(0, f"case-{len(self.state.completed_case_ids) + 2100}", "cpu", "checkoutservice"))
                before = self.clock.now()
                waited = self.c._wait_separation(PlanEntry(1, "case-9999", kind, service, var))
                self.assertGreaterEqual(waited, 420)
                self.assertGreaterEqual((self.clock.now() - parse_rfc3339(first.t_restaurado)).total_seconds(), 420)
                self.assertGreaterEqual((self.clock.now() - before).total_seconds(), 420)

    def test_all_services_and_history_influence_floor(self):
        self.state.last_restored = {"a": {"case_id": "old", "t_restaurado": self.iso(-50)},
                                    "b": {"case_id": "new", "t_restaurado": self.iso(-5)}}
        self.assertEqual(self.c._wait_separation(self.entry, self.ready()), 415)

    def test_boundary_and_one_second_short(self):
        reference = self.clock.now()
        interval = [(self.iso(-10), self.iso())]
        self.assertTrue(temporal_check(self.iso(420), interval, 300, 120, reference)["ok"])
        result = temporal_check(self.iso(419), interval, 300, 120, reference)
        self.assertFalse(result["ok"])
        self.assertEqual(result["otros"][0]["solape_s"], 1)

    def test_unknown_completed_case_blocks_injection(self):
        self.state.completed_case_ids = ["case-old1"]
        with self.assertRaisesRegex(RuntimeError, "falta t_restaurado"):
            self.c.run_case(self.entry)
        self.assertEqual(self.exe.calls, [])

    def test_unknown_injection_blocks_even_if_not_completed(self):
        self.state.other_injection_times.append(self.iso(-1))
        with self.assertRaisesRegex(RuntimeError, "falta t_restaurado"):
            self.c.run_case(self.entry)

    def test_resume_recovers_old_state_from_truth(self):
        self.c.pods_provider = self.ready
        first = self.c.run_case(self.entry)
        state_path = Path(self.state.path)
        saved = json.loads(state_path.read_text())
        for key in ("last_restored", "case_history", "last_t_inject_by_service"):
            saved.pop(key)
        state_path.write_text(json.dumps(saved))
        self.c.state = CampaignState.load_or_new(str(state_path))
        self.assertEqual(self.c._wait_separation(PlanEntry(1, "case-2002", "oom", "currencyservice"), self.ready()), 420)
        self.assertEqual(self.c.state.last_restored["checkoutservice"]["t_restaurado"], first.t_restaurado)
        self.assertEqual(self.c._last_t_inject_by_service["checkoutservice"], first.t_inject)

    def test_cut_after_restore_before_truth_preserves_floor(self):
        self.c.pods_provider = self.ready
        self.c.run_case(self.entry)
        Path(self.truth.path).write_text("")
        self.c.state = CampaignState.load_or_new(self.state.path)
        self.assertEqual(self.c._wait_separation(PlanEntry(1, "case-2002", "memory", "productcatalogservice"), self.ready()), 420)

    def test_oom_same_service_uses_latest_ready(self):
        def pods():
            result = self.ready()
            for i, pod in enumerate(result["items"]):
                if pod["metadata"]["labels"]["app"] == "currencyservice":
                    twin = copy.deepcopy(pod)
                    twin["metadata"]["name"] += "-twin"
                    twin["status"]["conditions"][0]["lastTransitionTime"] = self.iso(-2)
                    result["items"].append(twin)
                    break
            return result
        self.c.pods_provider = pods
        first = self.c.run_case(PlanEntry(0, "case-2001", "oom", "currencyservice"))
        self.assertEqual(first.t_restaurado, self.iso(-2))
        self.assertGreaterEqual(self.c._wait_separation(PlanEntry(1, "case-2002", "oom", "currencyservice")), 418)

    def test_signal_timeout_stops_plan_dudoso_without_inject(self):
        self.c.params["signal_wait_max_seconds"] = 30
        self.c.prometheus_range_query_fn = lambda svc, metric, start, end, step: [
            (start + i * step, 1000) for i in range(21)]
        with self.assertRaises(SignalNotSteady):
            self.c.run_plan([self.entry, PlanEntry(1, "case-2002", "memory", "productcatalogservice")])
        records = self.truth.records()
        self.assertEqual(records[-1]["estado"], "dudoso")
        self.assertEqual(self.state.completed_case_ids, [])
        self.assertEqual(self.exe.calls, [])

    def test_missing_signal_is_not_silently_clean(self):
        self.c.prometheus_range_query_fn = None
        with self.assertRaises(SignalNotSteady):
            self.c.run_case(self.entry)

    def test_foreign_annotation_and_network_residual_block(self):
        self.c.params["hygiene_wait_seconds"] = 0
        self.c.networkchaos_list_provider = lambda: {"items": [{"metadata": {"name": "inj-old"}}]}
        with self.assertRaises(HygieneNotClean):
            self.c._clean(self.entry)
        self.c.networkchaos_list_provider = lambda: {"items": []}
        deployment = {"metadata": {"name": "checkoutservice"}, "spec": {"template": {"metadata": {
            "annotations": {"execution.local/attempt": "1", "execution.local/case": "case-old1"}}}}}
        self.c.deployments_provider = lambda: {"items": [deployment]}
        with self.assertRaises(HygieneNotClean):
            self.c._clean(self.entry)
        deployment["spec"]["template"]["metadata"]["annotations"]["execution.local/case"] = self.entry.case_id
        self.assertEqual(foreign_annotations({"items": [deployment]}, self.entry.case_id), [])
        self.assertEqual(self.exe.calls, [])

    def test_other_chaos_resource_blocks_injection(self):
        self.c.params["hygiene_wait_seconds"] = 0
        self.c.other_chaos_list_provider = lambda: {"items": [{"metadata": {"name": "podchaos-residual"}}]}
        outcome = self.c.run_case(self.entry)
        self.assertTrue(outcome.excluded)
        self.assertEqual(self.exe.calls, [])

    def test_network_inject_restore_and_timestamp_both_types(self):
        for kind in ("delay", "loss"):
            self.c.networkchaos_template_delay = str(Path(INFRA_DIR) / "smoke-delay-checkout.yaml")
            self.c.networkchaos_template_loss = str(Path(INFRA_DIR) / "smoke-loss-checkout.yaml")
            self.c.networkchaos_get_provider = lambda name: {"metadata": {"creationTimestamp": self.iso()}}
            outcome = self.c.run_case(PlanEntry(0, "case-" + ("2001" if kind == "delay" else "2002"), kind, "checkoutservice"))
            self.assertEqual(outcome.t_inject_source, "networkchaos_creationTimestamp")
            self.assertEqual(outcome.restore_result, "ok")
            self.assertTrue(any("networkchaos" in call and "delete" in call for call in self.exe.calls))
        with self.assertRaises(ValueError):
            t_inject_from_networkchaos({})

    def test_network_allowlist(self):
        for call in (lambda: self.c.kubectl.apply_networkchaos("x.yaml", "other"),
                     lambda: self.c.kubectl.delete_networkchaos("other")):
            with self.assertRaises(ForbiddenKubectlCommand):
                call()
        self.assertEqual(self.exe.calls, [])

    def test_network_target_restart_suspicious_and_retried(self):
        for kind in ("delay", "loss"):
            with self.subTest(kind=kind):
                c, exe, _, _, _ = _make_campaign(self.tmp.name + "/" + kind)
                pods = _ready_pods_json()
                c.pods_provider = lambda: copy.deepcopy(pods)
                c.networkchaos_template_delay = str(Path(INFRA_DIR) / "smoke-delay-checkout.yaml")
                c.networkchaos_template_loss = str(Path(INFRA_DIR) / "smoke-loss-checkout.yaml")
                c.networkchaos_get_provider = lambda name: {"metadata": {"creationTimestamp": c.clock.now().isoformat().replace("+00:00", "Z")}}
                original = c.kubectl.executor
                def restarting(argv):
                    result = original(argv)
                    if "apply" in argv:
                        pods["items"][0]["status"]["containerStatuses"][0]["restartCount"] += 1
                    return result
                c.kubectl.executor = restarting
                outcome = c.run_case(PlanEntry(0, "case-2001", kind, "checkoutservice"))
                if kind == "loss":
                    self.assertFalse(outcome.excluded)
                    self.assertEqual(outcome.contamination_reasons, [])
                    self.assertEqual(sum("apply" in call for call in exe.calls), 1)
                    self.assertTrue(c.truth_log.records()[-1]["reinicio_inducido_por_falla"])
                else:
                    self.assertTrue(outcome.excluded)
                    self.assertTrue(outcome.contamination_reasons)
                    self.assertEqual(sum("apply" in call for call in exe.calls), 3)

    def test_export_code4_three_attempts_excludes_and_next_runs(self):
        runner = FakeExporterRunner(returncode=4)
        self.c.exporter = ExporterClient("fake", runner=runner)
        outcome = self.c.run_case(self.entry)
        self.assertTrue(outcome.excluded)
        self.assertEqual(len(runner.calls), 3)
        self.assertIn("--overwrite", runner.calls[1][0])
        self.assertEqual(self.truth.records()[-1]["estado"], "excluido")
        self.c.exporter = ExporterClient("fake", runner=FakeExporterRunner())
        self.assertEqual(self.c.run_case(PlanEntry(1, "case-2002", "memory", "productcatalogservice")).export_result, "ok")

    def test_hygiene_exclusion_allows_next_case(self):
        self.c.params["hygiene_wait_seconds"] = 0
        self.c.networkchaos_list_provider = lambda: {"items": [{"metadata": {"name": "inj-other"}}]}
        self.assertTrue(self.c.run_case(self.entry).excluded)
        self.c.networkchaos_list_provider = lambda: {"items": []}
        self.assertEqual(self.c.run_case(PlanEntry(1, "case-2002", "cpu", "checkoutservice")).export_result, "ok")

    def test_intervals_contract_unknown_and_clean_flag(self):
        argv = self.c.exporter.build_argv(case_id="case-2001", t_inject=self.iso(), pre_seconds=300,
            post_seconds=300, topology_file="x", other_injections=[], output_dir="x",
            other_intervals=[("a", None), ("b", "c")], require_clean_window=True)
        self.assertEqual(argv[argv.index("--other-intervals") + 1], "a/,b/c")
        self.assertIn("--require-clean-window", argv)

    def test_private_cleanliness_and_export_intervals(self):
        self.c.params["require_clean_window"] = True
        first = self.c.run_case(self.entry)
        second = self.c.run_case(PlanEntry(1, "case-2002", "memory", "productcatalogservice"))
        path = Path(self.truth.path).parent / "casos" / second.case_id / "limpieza.json"
        doc = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(doc["estado"], "limpio")
        self.assertEqual(doc["criterio_version"], "v2-intervalos")
        self.assertEqual(doc["a_temporal"]["otros"][0]["t_restaurado"], first.t_restaurado)
        self.assertFalse((Path(self.c.output_dir_cases) / second.case_id / "limpieza.json").exists())
        argv = self.c.exporter.runner.calls[1][0]
        self.assertEqual(argv[argv.index("--other-intervals") + 1], f"{first.t_inject}/{first.t_restaurado}")

    def test_missing_cluster_provider_never_marks_clean(self):
        self.c.deployments_provider = None
        self.c.run_case(self.entry)
        doc = json.loads((Path(self.truth.path).parent / "casos" / self.entry.case_id / "limpieza.json").read_text())
        self.assertEqual(doc["estado"], "no_comprobado")

    def test_verifier_recalculates_and_detects_forgery(self):
        self.c.run_case(self.entry)
        case_dir = Path(self.c.output_dir_cases) / self.entry.case_id
        metrics = {"services": {svc: {"PRE": {"cpu": [10, 10, 10], "mem": [10, 10, 10]}}
                                for svc in self.c.baselines}}
        (case_dir / "metrics.json").write_text(json.dumps(metrics))
        baseline = Path(self.tmp.name) / "baseline.json"
        baseline.write_text(json.dumps({svc: {"cpu": [10], "mem": [10]} for svc in self.c.baselines}))
        private = Path(self.truth.path).parent / "casos"
        report = verify(self.c.output_dir_cases, self.truth.path, self.state.path, baseline, private)
        self.assertTrue(report["ok"], report)
        self.assertEqual(verify_main([self.c.output_dir_cases, "--truth-log", self.truth.path, "--state", self.state.path,
                                     "--baseline", str(baseline), "--private-dir", str(private)]), 0)
        metrics["services"]["checkoutservice"]["PRE"]["cpu"] = [1000]
        (case_dir / "metrics.json").write_text(json.dumps(metrics))
        report = verify(self.c.output_dir_cases, self.truth.path, self.state.path, baseline, private)
        self.assertFalse(report["ok"])
        self.assertIn("discrepancia c_senal", report["casos"][0]["errores"])
        code = verify_main([self.c.output_dir_cases, "--truth-log", self.truth.path, "--state", self.state.path,
                            "--baseline", str(baseline), "--private-dir", str(private)])
        self.assertEqual(code, 1)
        self.assertTrue((Path(self.truth.path).parent / "informe_limpieza_v2.md").exists())


class SignalFunctions(unittest.TestCase):
    def test_percentiles_and_inclusive_band(self):
        low, high = band_from_baseline([0, 100])
        self.assertAlmostEqual(low, .45)
        self.assertAlmostEqual(high, 109.45)
        self.assertTrue(in_band(low, (low, high)))
        self.assertFalse(in_band(float("nan"), (low, high)))
        with self.assertRaises(ValueError):
            band_from_baseline([])

    def poll(self, samples, max_seconds):
        from ejecutor.clock import FakeClock
        clock = FakeClock()
        def query(service, metric):
            index = min(int((clock.now() - start).total_seconds() / 15), len(samples) - 1)
            return samples[index]
        start = clock.now()
        return wait_for_steady_state(query, ["svc"], {"svc": {"cpu": (9, 11), "mem": (9, 11)}},
                                     max_seconds, sleep_fn=clock.sleep,
                                     monotonic_fn=lambda: clock.now().timestamp())

    def test_three_inside_succeed(self):
        result = self.poll([10, 10, 10], 60)
        self.assertTrue(result["ok"])
        self.assertEqual(result["elapsed_s"], 30)

    def test_two_outside_then_recovery(self):
        result = self.poll([100, 100, 10, 10, 10], 60)
        self.assertTrue(result["ok"])
        self.assertEqual(result["elapsed_s"], 60)

    def test_three_outside_at_timeout_fail(self):
        result = self.poll([100, 100, 100], 30)
        self.assertFalse(result["ok"])
        self.assertEqual(result["fuera_de_banda"], ["svc/cpu", "svc/mem"])

    def test_consecutive_resets_after_outlier(self):
        result = self.poll([10, 10, 100, 10, 10, 10], 60)
        self.assertFalse(result["ok"])
