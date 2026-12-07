from __future__ import annotations

import datetime
import json
import tempfile
import unittest
from pathlib import Path

from ejecutor.kubeclient import CommandResult, FakeExecutor, ForbiddenKubectlCommand, KubectlRunner
from ejecutor.monitoring import Prometheus
from ejecutor.plan import PlanEntry
from ejecutor.runner import HygieneNotClean, JaegerNotSafe
from ejecutor.runtime import ReadOnlyExecutor, parse_utc
from tests.test_runner_integration import _make_campaign, _ready_pods_json


class TestWaitsWithFakeClock(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.campaign, self.exe, self.clock, self.state, self.truth = _make_campaign(self.tmp.name)
        self.entry = PlanEntry(0, "case-2001", "cpu", "checkoutservice")

    def test_jaeger_polls_every_15_seconds_and_records_values(self):
        values = iter([0.9, 0.8, 0.7])
        self.campaign.jaeger_ratio_provider = lambda: next(values)
        self.state.begin_case(self.entry.case_id, "higiene")
        self.assertEqual(self.campaign._guard_jaeger(self.entry), 0.7)
        self.assertEqual(self.clock.sleep_calls, [15, 15])
        records = [json.loads(line) for line in Path(self.truth.path + ".ejecucion.log").read_text().splitlines()]
        self.assertEqual([r["ratio"] for r in records], [0.9, 0.8, 0.7])
        self.assertEqual(records[-1]["waited_seconds"], 30)

    def test_jaeger_wait_is_bounded_and_does_not_inject(self):
        self.campaign.jaeger_ratio_provider = lambda: 0.99
        self.campaign.params["jaeger_wait_seconds"] = 31
        self.state.begin_case(self.entry.case_id, "higiene")
        with self.assertRaises(JaegerNotSafe):
            self.campaign._guard_jaeger(self.entry)
        self.assertEqual(self.clock.sleep_calls, [15, 15, 1])
        self.assertEqual(self.exe.calls, [])
        self.assertEqual(self.state.completed_case_ids, [])

    def test_hygiene_recovers_and_records_30_seconds(self):
        counts = iter([True, True, False])
        self.campaign.stresschaos_list_provider = lambda: {"items": [{"metadata": {"name": "inj-old"}}] if next(counts) else []}
        pods, waited = self.campaign._clean(self.entry)
        self.assertEqual(waited, 30)
        self.assertEqual(self.clock.sleep_calls, [15, 15])
        self.assertEqual(len(pods["items"]), 4)

    def test_hygiene_residual_timeout_is_bounded(self):
        self.campaign.params["hygiene_wait_seconds"] = 16
        self.campaign.stresschaos_list_provider = lambda: {"items": [{"metadata": {"name": "inj-old"}}]}
        self.state.begin_case(self.entry.case_id, "higiene")
        with self.assertRaises(HygieneNotClean):
            self.campaign._clean(self.entry)
        self.assertEqual(self.clock.sleep_calls, [15, 1])
        self.assertEqual(self.exe.calls, [])

    def test_settle_counts_from_latest_ready_transition(self):
        pods = _ready_pods_json()
        for index, pod in enumerate(pods["items"]):
            stamp = self.clock.now() - datetime.timedelta(seconds=30 if index == 3 else 100)
            pod["status"]["conditions"][0]["lastTransitionTime"] = stamp.strftime("%Y-%m-%dT%H:%M:%SZ")
        self.campaign.params["strict_ready_time"] = True
        self.assertEqual(self.campaign._settle(pods), 90)
        self.assertEqual(self.clock.sleep_calls, [90])
        self.assertEqual(self.campaign._settle(pods), 0)

    def test_missing_ready_time_fails_in_real_mode(self):
        self.campaign.params["strict_ready_time"] = True
        with self.assertRaisesRegex(RuntimeError, "lastTransitionTime"):
            self.campaign._settle(_ready_pods_json())

    def test_new_replicaset_same_second_and_delayed_visibility(self):
        stamp = self.clock.now().strftime("%Y-%m-%dT%H:%M:%SZ")
        snapshots = iter([
            {"items": [{"metadata": {"name": "old", "creationTimestamp": stamp}}]},
            {"items": [{"metadata": {"name": "new", "creationTimestamp": stamp}}]}])
        self.campaign.rs_provider = lambda svc: next(snapshots)
        after = self.clock.now() + datetime.timedelta(microseconds=123456)
        self.assertEqual(self.campaign._replicaset_time(self.entry, after, {"old"})[0], stamp)
        self.assertEqual(self.clock.sleep_calls, [1])

    def test_reused_replicaset_is_diagnosed_instead_of_old_timestamp(self):
        self.campaign.params["replicaset_wait_seconds"] = 2
        self.campaign.rs_provider = lambda svc: {"items": [{"metadata": {"name": "old", "creationTimestamp": "2020-01-01T00:00:00Z"}}]}
        with self.assertRaisesRegex(RuntimeError, "reutilizacion"):
            self.campaign._replicaset_time(self.entry, self.clock.now(), {"old"})
        self.assertEqual(self.clock.sleep_calls, [1, 1])


class TestReadOnlyAndMonitoring(unittest.TestCase):
    def test_read_only_gate_rejects_all_mutations(self):
        fake = FakeExecutor()
        k = KubectlRunner(executor=ReadOnlyExecutor(fake))
        calls = [lambda: k.delete_stresschaos("inj-test"),
                 lambda: k.apply_stresschaos("test.yaml", "inj-test"),
                 lambda: k.set_resources_memory("currencyservice", "24Mi"),
                 lambda: k.patch_deployment_strategy("currencyservice", {}),
                 lambda: k.set_env_unset("checkoutservice", "ENV"),
                 lambda: k.rollout_restart("currencyservice"),
                 lambda: k.rollout_status("currencyservice")]
        for call in calls:
            with self.assertRaises(ForbiddenKubectlCommand):
                call()
        self.assertEqual(fake.calls, [])

    def test_nonzero_kubectl_status_is_not_ignored(self):
        fake = FakeExecutor()
        fake.default_returncode = 7
        with self.assertRaisesRegex(RuntimeError, "codigo 7"):
            KubectlRunner(executor=fake).rollout_status("currencyservice")

    def test_prometheus_rejects_nan(self):
        class Http:
            def get(self, url):
                return json.dumps({"status": "success", "data": {"resultType": "vector", "result": [{"metric": {}, "value": [0, "NaN"]}]}})
        with self.assertRaisesRegex(RuntimeError, "no finita"):
            Prometheus("http://unused", Http()).currency()

    def test_jaeger_missing_limit_is_error(self):
        class Http:
            def get(self, url):
                pod = "different" if "resource_limits" in url else "jaeger-a"
                return json.dumps({"status": "success", "data": {"resultType": "vector", "result": [{"metric": {"pod": pod}, "value": [0, "100"]}]}})
        with self.assertRaisesRegex(RuntimeError, "sin limite"):
            Prometheus("http://unused", Http()).jaeger_ratio()

    def test_rfc3339_fractional_utc_and_invalid_dates(self):
        self.assertEqual(parse_utc("2026-01-01T00:00:00.125Z").microsecond, 125000)
        for value in ("2026-01-01", "2026-01-01T00:00:00+00:00", "2026-13-01T00:00:00Z"):
            with self.assertRaises(ValueError):
                parse_utc(value)
