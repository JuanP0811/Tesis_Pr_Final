import json
import os
import tempfile
import unittest

from ejecutor.clock import FakeClock
from ejecutor.exporter import ExporterClient, ProcessResult
from ejecutor.hygiene import HygieneChecker
from ejecutor.kubeclient import FakeExecutor, KubectlRunner
from ejecutor.plan import PlanEntry
from ejecutor.privatelog import PrivateTruthLog
from ejecutor.runner import Campaign, HygieneNotClean, RestoreFailed
from ejecutor.state import CampaignState

INFRA_DIR = os.path.join(os.path.dirname(__file__), "..", "infra")

BASE_ENV = {
    "checkoutservice": {"SHIPPING_SERVICE_ADDR": "shippingservice:50051"},
    "productcatalogservice": {"COLLECTOR_SERVICE_ADDR": "jaeger.monitoring.svc.cluster.local:4317"},
}


def _ready_pods_json():
    def pod(name, app, restarts=0):
        return {
            "metadata": {"name": name, "labels": {"app": app, "pod-template-hash": "aaa"}},
            "status": {
                "phase": "Running",
                "conditions": [{"type": "Ready", "status": "True"}],
                "containerStatuses": [{"restartCount": restarts}],
            },
        }

    return {
        "items": [
            pod("checkoutservice-aaa-1", "checkoutservice"),
            pod("currencyservice-aaa-1", "currencyservice"),
            pod("productcatalogservice-aaa-1", "productcatalogservice"),
            pod("loadgenerator-aaa-1", "loadgenerator"),
        ]
    }


class FakeExporterRunner:
    def __init__(self, returncode=0, create_manifest=True):
        self.returncode = returncode
        self.create_manifest = create_manifest
        self.calls = []

    def __call__(self, argv, cwd):
        self.calls.append((list(argv), cwd))
        if self.create_manifest and self.returncode == 0:
            case_id = argv[argv.index("--case-id") + 1]
            out_dir = argv[argv.index("--output-dir") + 1]
            case_dir = os.path.join(out_dir, case_id)
            os.makedirs(case_dir, exist_ok=True)
            with open(os.path.join(case_dir, "manifest.json"), "w", encoding="utf-8") as fh:
                fh.write("{}")
            with open(os.path.join(case_dir, "metrics.json"), "w", encoding="utf-8") as fh:
                json.dump({"services": {svc: {"PRE": {"cpu": [10] * 3, "mem": [10] * 3}}
                                       for svc in ("checkoutservice", "currencyservice", "productcatalogservice")},
                           "log_volume": {svc: {ph: {"lines": 1, "exacto": True} for ph in ("PRE", "POST")}
                                          for svc in ("checkoutservice", "currencyservice", "productcatalogservice")}}, fh)
        return ProcessResult(self.returncode, "ok", "")


def _make_campaign(tmpdir, exporter_runner=None, kubectl_executor=None, pods_provider=None, raise_on_inject=None):
    exe = kubectl_executor or FakeExecutor()
    kubectl = KubectlRunner(executor=exe)
    clock = FakeClock()
    truth_log = PrivateTruthLog(os.path.join(tmpdir, "priv", "verdad.jsonl"))
    state = CampaignState(os.path.join(tmpdir, "estado_campana.json"))
    exporter = ExporterClient("exportador_fake_dir", runner=exporter_runner or FakeExporterRunner())
    hygiene = HygieneChecker(kubectl, prometheus_query=lambda q: 10.0, clock=clock)

    pods = pods_provider or _ready_pods_json

    def rs_provider(service):
        import datetime as _dt

        after = clock.now() + _dt.timedelta(seconds=1)
        return {
            "items": [
                {"metadata": {"creationTimestamp": after.strftime("%Y-%m-%dT%H:%M:%SZ"),
                              "labels": {"pod-template-hash": "aaa"}}, "spec": {"replicas": 1}},
            ]
        }

    def stresschaos_get_provider(name):
        return {"metadata": {"name": name, "creationTimestamp": clock.now().strftime("%Y-%m-%dT%H:%M:%SZ")}}

    campaign = Campaign(
        kubectl=kubectl,
        exporter=exporter,
        hygiene_checker=hygiene,
        clock=clock,
        truth_log=truth_log,
        state=state,
        params={
            "pre_seconds": 300,
            "post_seconds": 300,
            "fault_duration_seconds": 360,
            "export_delay_seconds": 45,
            "settle_after_ready_seconds": 120,
            "currency_pod_age_minutes": 0,
        },
        output_dir_cases=os.path.join(tmpdir, "casos"),
        topology_file=os.path.join(tmpdir, "topo.txt"),
        manifests_dir=os.path.join(tmpdir, "manifiestos"),
        stresschaos_template_cpu=os.path.join(INFRA_DIR, "smoke-cpu-checkout.yaml"),
        stresschaos_template_mem=os.path.join(INFRA_DIR, "smoke-mem-checkout.yaml"),
        pods_provider=pods,
        stresschaos_list_provider=lambda: {"items": []},
        rs_provider=rs_provider,
        stresschaos_get_provider=stresschaos_get_provider,
        base_env_values=BASE_ENV,
        networkchaos_list_provider=lambda: {"items": []},
        deployments_provider=lambda: {"items": []},
        other_chaos_list_provider=lambda: {"items": []},
        prometheus_query_fn=lambda svc, metric: 10.0,
        prometheus_range_query_fn=lambda svc, metric, start, end, step: [
            (start + i * step, 10.0) for i in range(int((end - start) / step) + 1)],
        signal_bands={svc: {"cpu": (9, 11), "mem": (9, 11)} for svc in
                      ("checkoutservice", "currencyservice", "productcatalogservice")},
        signal_baseline={svc: {"cpu": [10], "mem": [10]} for svc in
                         ("checkoutservice", "currencyservice", "productcatalogservice")},
    )
    return campaign, exe, clock, state, truth_log


class TestRunnerHappyPath(unittest.TestCase):
    def test_single_cpu_case_end_to_end(self):
        with tempfile.TemporaryDirectory(prefix="run_test_") as tmp:
            campaign, exe, clock, state, truth_log = _make_campaign(tmp)
            entry = PlanEntry(order_index=0, case_id="case-2001", type="cpu", service="checkoutservice")
            outcome = campaign.run_case(entry)

            self.assertEqual(outcome.export_result, "ok")
            self.assertEqual(outcome.restore_result, "ok")
            self.assertEqual(outcome.contamination_reasons, [])
            self.assertIn("case-2001", state.completed_case_ids)

            with open(truth_log.path, encoding="utf-8") as fh:
                lines = fh.readlines()
            self.assertEqual(len(lines), 1)
            import json

            rec = json.loads(lines[0])
            self.assertEqual(rec["case_id"], "case-2001")
            self.assertEqual(rec["type"], "cpu")
            self.assertEqual(rec["service"], "checkoutservice")

            # apply (inyeccion) seguido de delete (restauracion) del StressChaos
            verbs = [c[3] for c in exe.calls if len(c) > 3]
            self.assertIn("apply", verbs)
            self.assertIn("delete", verbs)

    def test_other_injections_grow_across_cases(self):
        with tempfile.TemporaryDirectory(prefix="run_test_") as tmp:
            exporter_runner = FakeExporterRunner()
            campaign, exe, clock, state, truth_log = _make_campaign(tmp, exporter_runner=exporter_runner)
            e1 = PlanEntry(order_index=0, case_id="case-2001", type="cpu", service="checkoutservice")
            e2 = PlanEntry(order_index=1, case_id="case-2002", type="memory", service="productcatalogservice")
            campaign.run_case(e1)
            clock.advance(1000)
            campaign.run_case(e2)

            argv1, _ = exporter_runner.calls[0]
            argv2, _ = exporter_runner.calls[1]
            self.assertNotIn("--other-injections", argv1)
            self.assertIn("--other-injections", argv2)
            idx = argv2.index("--other-injections") + 1
            self.assertEqual(len(argv2[idx].split(",")), 1)


class TestRunnerRestoreGuarantees(unittest.TestCase):
    def test_restore_runs_in_finally_on_exception_during_export(self):
        with tempfile.TemporaryDirectory(prefix="run_test_") as tmp:
            class ExplodingExporter:
                def export_case(self, **kwargs):
                    raise RuntimeError("fallo simulado durante exportacion")

            campaign, exe, clock, state, truth_log = _make_campaign(tmp)
            campaign.exporter = ExplodingExporter()
            entry = PlanEntry(order_index=0, case_id="case-2001", type="memory", service="checkoutservice")

            with self.assertRaises(RuntimeError):
                campaign.run_case(entry)

            verbs = [c[3] for c in exe.calls if len(c) > 3]
            self.assertIn("delete", verbs)  # restauracion SI se ejecuto pese a la excepcion

    def test_restore_runs_on_keyboard_interrupt(self):
        with tempfile.TemporaryDirectory(prefix="run_test_") as tmp:
            campaign, exe, clock, state, truth_log = _make_campaign(tmp)

            original_sleep = clock.sleep

            def sleep_then_interrupt(seconds):
                if seconds == campaign.params["post_seconds"] + campaign.params["export_delay_seconds"]:
                    raise KeyboardInterrupt()
                return original_sleep(seconds)

            clock.sleep = sleep_then_interrupt
            entry = PlanEntry(order_index=0, case_id="case-2001", type="cpu", service="checkoutservice")

            with self.assertRaises(KeyboardInterrupt):
                campaign.run_case(entry)

            verbs = [c[3] for c in exe.calls if len(c) > 3]
            self.assertIn("apply", verbs)
            self.assertIn("delete", verbs)

    def test_restore_failure_raises_and_prints_manual_commands(self):
        with tempfile.TemporaryDirectory(prefix="run_test_") as tmp:
            campaign, exe, clock, state, truth_log = _make_campaign(tmp)

            def failing_delete(name):
                raise RuntimeError("kubectl no responde")

            campaign.kubectl.delete_stresschaos = failing_delete
            entry = PlanEntry(order_index=0, case_id="case-2001", type="cpu", service="checkoutservice")

            with self.assertRaises(RestoreFailed) as ctx:
                campaign.run_case(entry)
            self.assertTrue(ctx.exception.manual_commands)
            self.assertIn("inj-case-2001", ctx.exception.manual_commands[0])


class TestRunnerExportFailure(unittest.TestCase):
    def test_export_fallido_marks_case_without_retry(self):
        with tempfile.TemporaryDirectory(prefix="run_test_") as tmp:
            exporter_runner = FakeExporterRunner(returncode=3, create_manifest=False)
            campaign, exe, clock, state, truth_log = _make_campaign(tmp, exporter_runner=exporter_runner)
            entry = PlanEntry(order_index=0, case_id="case-2001", type="cpu", service="checkoutservice")

            outcome = campaign.run_case(entry)
            self.assertEqual(outcome.export_result, "export_fallido")
            self.assertEqual(outcome.restore_result, "ok")
            self.assertEqual(len(exporter_runner.calls), 1)  # nunca se repite automaticamente


class TestRunnerContamination(unittest.TestCase):
    def test_foreign_pod_restart_marks_contaminado(self):
        with tempfile.TemporaryDirectory(prefix="run_test_") as tmp:
            call_count = {"n": 0}

            def pods_provider():
                call_count["n"] += 1
                base = _ready_pods_json()
                if call_count["n"] >= 2:
                    base["items"][1]["status"]["containerStatuses"][0]["restartCount"] = 1
                return base

            campaign, exe, clock, state, truth_log = _make_campaign(tmp, pods_provider=pods_provider)
            entry = PlanEntry(order_index=0, case_id="case-2001", type="cpu", service="checkoutservice")
            outcome = campaign.run_case(entry)
            # El primer intento queda bloqueado antes de inyectar. El segundo
            # toma un snapshot nuevo y puede completar sin nuevos reinicios.
            self.assertEqual(outcome.contamination_reasons, [])
            with open(truth_log.path, encoding="utf-8") as fh:
                self.assertIn("reintento", fh.read())


class TestRunnerHygiene(unittest.TestCase):
    def test_residual_stresschaos_blocks_injection(self):
        with tempfile.TemporaryDirectory(prefix="run_test_") as tmp:
            campaign, exe, clock, state, truth_log = _make_campaign(tmp)
            campaign.stresschaos_list_provider = lambda: {"items": [{"metadata": {"name": "inj-case-OLD"}}]}
            entry = PlanEntry(order_index=0, case_id="case-2001", type="cpu", service="checkoutservice")
            outcome = campaign.run_case(entry)
            self.assertTrue(outcome.excluded)
            # no se intento inyectar nada
            self.assertEqual(len(exe.calls), 0)


class TestRunnerResume(unittest.TestCase):
    def test_resume_skips_completed_cases(self):
        with tempfile.TemporaryDirectory(prefix="run_test_") as tmp:
            campaign, exe, clock, state, truth_log = _make_campaign(tmp)
            e1 = PlanEntry(order_index=0, case_id="case-2001", type="cpu", service="checkoutservice")
            e2 = PlanEntry(order_index=1, case_id="case-2002", type="memory", service="productcatalogservice")
            campaign.run_plan([e1], resume=False)

            # Reconstruimos el estado desde disco, como haria --resume tras reiniciar el proceso
            state2 = campaign.state.__class__.load_or_new(campaign.state.path)
            campaign.state = state2
            outcomes = campaign.run_plan([e1, e2], resume=True)
            self.assertEqual(len(outcomes), 1)
            self.assertEqual(outcomes[0].case_id, "case-2002")


class TestNoLeakInConsoleAndCaseFolder(unittest.TestCase):
    def test_console_output_has_no_type_or_service(self):
        import io
        from contextlib import redirect_stdout

        from ejecutor.baseline import TARGET_SERVICES
        from ejecutor.console import FAULT_TYPES

        with tempfile.TemporaryDirectory(prefix="run_test_") as tmp:
            campaign, exe, clock, state, truth_log = _make_campaign(tmp)
            entry = PlanEntry(order_index=0, case_id="case-2001", type="crashloop", service="checkoutservice", var="SHIPPING_SERVICE_ADDR")

            buf = io.StringIO()
            with redirect_stdout(buf):
                campaign.run_case(entry)
            output = buf.getvalue().lower()
            for svc in TARGET_SERVICES:
                self.assertNotIn(svc.lower(), output)
            for ft in FAULT_TYPES:
                self.assertNotIn(ft, output)

    def test_case_output_folder_has_no_type_or_service_in_filenames(self):
        with tempfile.TemporaryDirectory(prefix="run_test_") as tmp:
            campaign, exe, clock, state, truth_log = _make_campaign(tmp)
            entry = PlanEntry(order_index=0, case_id="case-2001", type="oom", service="currencyservice")
            campaign.run_case(entry)

            casos_dir = campaign.output_dir_cases
            found_any = False
            for root, dirs, files in os.walk(casos_dir):
                for f in files:
                    found_any = True
                    full = os.path.join(root, f).lower()
                    self.assertNotIn("currencyservice", full)
                    self.assertNotIn("oom", full)
            self.assertTrue(found_any)


if __name__ == "__main__":
    unittest.main()
