"""Fase 3: validacion local, higiene y señal con dobles, sin HTTP."""
import contextlib
import copy
import datetime as dt
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from ejecutor import hygiene
from ejecutor.cli import build_parser, main
from ejecutor.kubeclient import FakeExecutor, KubectlRunner
from ejecutor.plan import PlanEntry
from ejecutor.runner import SIGNAL_METRICS_BY_SERVICE
from ejecutor.runtime import build_campaign
from ejecutor.signal_check import wait_for_steady_state
from ejecutor.state import CampaignState
from tests.test_runner_integration import _make_campaign, _ready_pods_json

ROOT = Path(__file__).resolve().parents[1]


class StartupValidation(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.path = self.root / "signal.json"
        self.samples = {svc: {"cpu": [10], "mem": [10]} for svc in
                        ("checkoutservice", "currencyservice", "productcatalogservice")}
        del self.samples["currencyservice"]["mem"]
        self.argv = ["run", "--confirm-real", "--plan", str(self.root / "plan.json"),
                     "--campana-dir", str(ROOT / "campana"), "--exporter-dir", str(self.root),
                     "--registro-privado", str(self.root / "truth.jsonl"),
                     "--estado-out", str(self.root / "state.json"),
                     "--output-dir", str(self.root / "cases"),
                     "--topology-file", str(self.root / "topology.txt")]
        (self.root / "plan.json").write_text(json.dumps({"cases": [
            {"order_index": 0, "case_id": "case-2001", "type": "cpu", "service": "checkoutservice"}]}))
        self.exe = FakeExecutor()

    def write_samples(self):
        self.path.write_text(json.dumps(self.samples), encoding="utf-8")
        return ["--signal-baseline", str(self.path)]

    def assert_rejected(self, extra, message):
        err = io.StringIO()
        with patch("ejecutor.runtime.kube", return_value=KubectlRunner(executor=self.exe)) as kube, \
                patch("ejecutor.runtime.HygieneChecker") as checker, contextlib.redirect_stderr(err):
            self.assertEqual(main(self.argv + extra), 1)
        self.assertIn(message, err.getvalue())
        self.assertNotIn("Traceback", err.getvalue())
        self.assertEqual(self.exe.calls, [])
        kube.assert_not_called()
        checker.assert_not_called()

    def test_missing_baseline_aborts_before_kubectl_and_hygiene(self):
        self.assert_rejected([], "--signal-baseline es obligatorio")

    def test_cli_subprocess_missing_baseline_has_zero_fake_kubectl_calls(self):
        fake = self.root / "kubectl.py"
        shutil.copyfile(ROOT / "tests" / "fake_kubectl.py", fake)
        (self.root / "cluster.json").write_text("{}")
        calls = self.root / "calls.jsonl"
        calls.write_text("")
        result = subprocess.run([sys.executable, "-B", "-m", "ejecutor"] + self.argv +
                                ["--kubectl", str(fake)], cwd=ROOT, capture_output=True,
                                text=True, timeout=30)
        self.assertEqual(result.returncode, 1)
        self.assertIn("--signal-baseline es obligatorio", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(calls.read_text().splitlines(), [])

    def test_missing_service_or_required_metric_names_exact_pair(self):
        original = copy.deepcopy(self.samples)
        for service, metric in (("checkoutservice", "cpu"), ("checkoutservice", "mem"),
                                ("currencyservice", "cpu"), ("productcatalogservice", "mem")):
            with self.subTest(service=service, metric=metric):
                self.samples = copy.deepcopy(original)
                del self.samples[service][metric]
                self.assert_rejected(self.write_samples(), f"falta {service}/{metric}")
        self.samples = copy.deepcopy(original)
        del self.samples["productcatalogservice"]
        self.assert_rejected(self.write_samples(), "falta productcatalogservice/cpu")

    def test_invalid_json_and_samples_are_clear_and_local(self):
        self.path.write_text("{", encoding="utf-8")
        self.assert_rejected(["--signal-baseline", str(self.path)], "JSON valido")
        for value in ([], [float("nan")], [None], "10"):
            with self.subTest(value=value):
                self.samples["checkoutservice"]["cpu"] = value
                self.assert_rejected(self.write_samples(), "checkoutservice/cpu invalida")

    def test_complete_baseline_without_currency_mem_continues(self):
        args = build_parser().parse_args(self.argv + self.write_samples())
        with patch("ejecutor.runtime.kube", return_value=KubectlRunner(executor=self.exe)) as kube:
            campaign = build_campaign(args)
        kube.assert_called_once()
        self.assertEqual(set(campaign.signal_bands["currencyservice"]), {"cpu"})
        campaign.prometheus_range_query_fn = Mock(return_value=[(0, 10), (15, 10), (30, 10)])
        campaign.params["signal_step_seconds"] = 0.001
        self.assertTrue(campaign._signal(PlanEntry(0, "case-2001", "cpu", "checkoutservice"))["ok"])
        self.assertEqual(self.exe.calls, [])

    def test_dry_dev_run_does_not_require_baseline(self):
        argv = [arg for arg in self.argv if arg != "--confirm-real"] + ["--dev-run"]
        with patch("ejecutor.runtime.build_campaign") as build, contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(argv), 2)
        build.assert_not_called()

    def test_confirmed_dev_pilot_still_requires_baseline(self):
        self.assert_rejected(["--dev-run"], "--signal-baseline es obligatorio")


class HygieneSeparation(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(self.tmp.cleanup)
        self.c, self.exe, self.clock, self.state, self.truth = _make_campaign(self.tmp.name)
        self.entry = PlanEntry(0, "case-2001", "cpu", "checkoutservice")
        self.ready_at = (self.clock.now() - dt.timedelta(seconds=10)).isoformat().replace("+00:00", "Z")
        self.old_at = (self.clock.now() - dt.timedelta(seconds=1000)).isoformat().replace("+00:00", "Z")
        self.pods = _ready_pods_json()
        for pod in self.pods["items"]:
            pod["status"]["conditions"][0]["lastTransitionTime"] = self.old_at
        self.c.pods_provider = lambda: copy.deepcopy(self.pods)
        self.c.hygiene.prometheus_query = lambda _: 78
        original = self.c.kubectl.rollout_status

        def rollout(service, **kwargs):
            result = original(service, **kwargs)
            pod = self.pods["items"][1]
            pod["metadata"]["name"] = "currencyservice-new-1"
            pod["status"]["conditions"][0]["lastTransitionTime"] = self.ready_at
            return result

        self.c.kubectl.rollout_status = rollout

    def test_restart_ready_persists_resume_extends_floor_and_logs(self):
        self.c._clean(self.entry)
        saved = CampaignState.load_or_new(self.state.path)
        self.assertEqual(saved.hygiene_restarts, {"currencyservice": self.ready_at})
        events = [json.loads(line) for line in Path(self.c.execution_log.private_path).read_text().splitlines()]
        event = next(e for e in events if e["fase"] == "higiene_reinicio")
        self.assertEqual((event["restarted_service"], event["ready_at"]), ("currencyservice", self.ready_at))
        self.assertEqual(sum("restart" in call for call in self.exe.calls), 1)
        self.assertEqual(sum("status" in call for call in self.exe.calls), 1)
        fresh, _, clock, _, _ = _make_campaign(str(Path(self.tmp.name) / "resume"))
        fresh.state = saved
        # Mismo reloj y snapshot: solo cambia el campo persistido.
        saved.last_restored = {"checkoutservice": {"t_restaurado": self.old_at}}
        before = clock.now()
        with_restart = fresh._wait_separation(self.entry, self.pods)
        self.assertEqual(with_restart, 410)
        self.assertEqual(fresh._separation_ref.isoformat().replace("+00:00", "Z"), self.ready_at)
        other, _, other_clock, _, _ = _make_campaign(str(Path(self.tmp.name) / "without"))
        other.state.last_restored = saved.last_restored
        without_restart = other._wait_separation(self.entry, self.pods)
        self.assertEqual(without_restart, 110)
        self.assertGreater(clock.now() - before, other_clock.now() - before)

    def test_restart_reference_reaches_next_exported_case_temporal_evidence(self):
        outcome = self.c.run_case(self.entry)
        self.assertEqual(outcome.export_result, "ok")
        doc = json.loads((Path(self.truth.path).parent / "casos" / self.entry.case_id / "limpieza.json").read_text())
        self.assertEqual(doc["a_temporal"]["t_ref"], self.ready_at)
        self.assertGreaterEqual(doc["a_temporal"]["separacion_s"], 420)
        self.assertTrue(doc["a_temporal"]["ok"])
        self.assertTrue((Path(self.c.output_dir_cases) / self.entry.case_id / "manifest.json").exists())

    def test_failed_rollout_does_not_record_ready(self):
        self.c.kubectl.rollout_status = Mock(side_effect=RuntimeError("rollout fallido"))
        with self.assertRaisesRegex(RuntimeError, "rollout fallido"):
            self.c._clean(self.entry)
        self.assertEqual(self.state.hygiene_restarts, {})

    def test_old_state_without_hygiene_field_loads_empty(self):
        Path(self.state.path).write_text("{}")
        self.assertEqual(CampaignState.load_or_new(self.state.path).hygiene_restarts, {})

    def test_restart_without_verifiable_ready_does_not_invent_timestamp(self):
        original = self.c.kubectl.rollout_status
        def rollout(service, **kwargs):
            original(service, **kwargs)
            self.pods["items"][1]["status"]["conditions"][0].pop("lastTransitionTime")
        self.c.kubectl.rollout_status = rollout
        with self.assertRaisesRegex(RuntimeError, "currencyservice Ready sin lastTransitionTime"):
            self.c._clean(self.entry)
        self.assertEqual(self.state.hygiene_restarts, {})


class SignalPolicy(unittest.TestCase):
    def check_signal(self, outlier, policy):
        services = ["currencyservice", "checkoutservice", "productcatalogservice"]
        query = Mock(side_effect=lambda svc, metric: 10000 if (svc, metric) == outlier else 10)
        elapsed = [0]
        def sleep(seconds):
            elapsed[0] += seconds
        result = wait_for_steady_state(query, services,
            {svc: {"cpu": (9, 11), "mem": (9, 11)} for svc in services}, 30,
            sleep_fn=sleep, monotonic_fn=lambda: elapsed[0], metrics_by_service=policy)
        return result, query

    def test_currency_memory_never_queried_but_cpu_checked(self):
        result, query = self.check_signal(("currencyservice", "mem"), SIGNAL_METRICS_BY_SERVICE)
        self.assertTrue(result["ok"])
        pairs = [c.args for c in query.call_args_list]
        self.assertNotIn(("currencyservice", "mem"), pairs)
        self.assertIn(("currencyservice", "cpu"), pairs)
        self.assertNotIn("mem", result["valores"]["currencyservice"])
        result, _ = self.check_signal(("currencyservice", "cpu"), SIGNAL_METRICS_BY_SERVICE)
        self.assertFalse(result["ok"])

    def test_other_services_memory_still_blocks(self):
        for svc in ("checkoutservice", "productcatalogservice"):
            with self.subTest(service=svc):
                result, _ = self.check_signal((svc, "mem"), SIGNAL_METRICS_BY_SERVICE)
                self.assertFalse(result["ok"])
                self.assertEqual(result["fuera_de_banda"], [svc + "/mem"])

    def test_generic_default_still_checks_both_metrics(self):
        result, query = self.check_signal(("currencyservice", "mem"), None)
        self.assertFalse(result["ok"])
        self.assertIn(("currencyservice", "mem"), [c.args for c in query.call_args_list])


class HygieneRegression(unittest.TestCase):
    def test_threshold_constants_and_strict_boundaries_unchanged(self):
        self.assertEqual(hygiene.CURRENCY_AGE_THRESHOLD_MINUTES, 90)
        self.assertEqual(hygiene.CURRENCY_MEMORY_THRESHOLD_MIB, 77)
        for age, expected in ((89.999, False), (90, False), (90.001, True)):
            for memory in (None, 0, 77):
                self.assertEqual(hygiene.currencyservice_needs_restart(age, memory), expected)
        for memory, expected in ((76.999, False), (77, False), (77.001, True)):
            self.assertEqual(hygiene.currencyservice_needs_restart(0, memory), expected)
