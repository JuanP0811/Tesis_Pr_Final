"""Memoria unilateral y calentamiento PRE: dobles y reloj virtual, sin cluster."""
import copy
import datetime as dt
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from ejecutor.clock import FakeClock
from ejecutor.plan import PlanEntry
from ejecutor.runtime import parse_utc
from ejecutor.signal_check import in_band, wait_for_steady_state
from tests.test_runner_integration import _make_campaign, _ready_pods_json


TARGETS = ("checkoutservice", "currencyservice", "productcatalogservice")
MIB = 1024 ** 2


class MemoryPolicy(unittest.TestCase):
    def poll(self, service, metric, value):
        clock = FakeClock()
        return wait_for_steady_state(
            lambda svc, met: value, [service],
            {service: {metric: (16 * MIB, 21 * MIB)}}, 30,
            metrics_by_service={service: (metric,)}, sleep_fn=clock.sleep,
            monotonic_fn=lambda: clock.now().timestamp())

    def test_case2010_low_memory_succeeds_for_all_services(self):
        for service in (*TARGETS, "other-service"):
            with self.subTest(service=service):
                result = self.poll(service, "mem", 9 * MIB)
                self.assertTrue(result["ok"])
                self.assertEqual(result["fuera_de_banda"], [])
                self.assertEqual(result["elapsed_s"], 30)

    def test_memory_above_upper_bound_still_fails(self):
        for service in TARGETS:
            with self.subTest(service=service):
                result = self.poll(service, "mem", 22 * MIB)
                self.assertFalse(result["ok"])
                self.assertEqual(result["fuera_de_banda"], [service + "/mem"])

    def test_cpu_still_requires_both_bounds(self):
        for value in (9 * MIB, 22 * MIB):
            with self.subTest(value=value):
                result = self.poll("checkoutservice", "cpu", value)
                self.assertFalse(result["ok"])
                self.assertEqual(result["fuera_de_banda"], ["checkoutservice/cpu"])

    def test_nonfinite_or_missing_memory_never_succeeds(self):
        for value in (float("nan"), float("inf"), -float("inf"), None, "9"):
            with self.subTest(value=value):
                result = self.poll("checkoutservice", "mem", value)
                self.assertFalse(result["ok"])
                self.assertIsNone(result["valores"]["checkoutservice"]["mem"])

    def test_inclusive_upper_bound_and_legacy_signature(self):
        self.assertTrue(in_band(21, (16, 21), metric="mem"))
        self.assertTrue(in_band(9, (16, 21), metric="mem"))
        self.assertFalse(in_band(9, (16, 21)))
        for value in (16, 21):
            self.assertTrue(in_band(value, (16, 21), metric="cpu"))


class PodWarmup(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="fase4-", dir=Path(__file__).parent)
        self.addCleanup(temp.cleanup)
        self.c, self.exe, self.clock, self.state, self.truth = _make_campaign(temp.name)
        self.entry = PlanEntry(0, "case-2010", "cpu", "checkoutservice")
        self.pods = _ready_pods_json()
        self.old = self.iso(-7200)
        for pod in self.pods["items"]:
            pod["metadata"]["creationTimestamp"] = self.old
            pod["status"]["conditions"][0]["lastTransitionTime"] = self.old
        self.state.last_restored = {
            "checkoutservice": {"case_id": "case-2009", "t_restaurado": self.iso(-1000)}}
        self.c.pods_provider = lambda: copy.deepcopy(self.pods)

    def iso(self, offset):
        return (self.clock.now() + dt.timedelta(seconds=offset)).isoformat().replace("+00:00", "Z")

    def test_recent_target_waits_for_ten_minutes_before_pre(self):
        for service in TARGETS:
            with self.subTest(service=service):
                pods = copy.deepcopy(self.pods)
                pod = next(p for p in pods["items"] if p["metadata"]["labels"]["app"] == service)
                created = self.clock.now() - dt.timedelta(seconds=120)
                pod["metadata"]["creationTimestamp"] = created.isoformat().replace("+00:00", "Z")
                before = self.clock.now()
                original_sleep = self.clock.sleep
                self.c.clock.sleep = Mock(wraps=original_sleep)
                self.c.pods_provider = Mock(side_effect=AssertionError("debe usar el snapshot"))
                waited = self.c._wait_separation(self.entry, pods)
                self.assertEqual(waited, 780)
                pre_start = self.clock.now() - dt.timedelta(seconds=self.c.params["pre_seconds"])
                self.assertEqual((pre_start - created).total_seconds(), 600)
                self.assertEqual((self.clock.now() - before).total_seconds(), waited)
                self.c.clock.sleep.assert_called_once_with(780)
                self.c.pods_provider.assert_not_called()
                self.c.clock.sleep = original_sleep
        self.assertEqual(self.exe.calls, [])

    def test_old_target_preserves_larger_temporal_floor(self):
        self.state.last_restored["checkoutservice"]["t_restaurado"] = self.iso(-50)
        self.assertEqual(self.c._wait_separation(self.entry, self.pods), 370)

    def test_youngest_target_determines_floor_not_only_entry_service(self):
        self.pods["items"][0]["metadata"]["creationTimestamp"] = self.iso(-500)
        self.pods["items"][2]["metadata"]["creationTimestamp"] = self.iso(-60)
        self.assertEqual(self.c._wait_separation(self.entry, self.pods), 840)

    def test_recent_non_target_does_not_add_warmup(self):
        self.pods["items"][3]["metadata"]["creationTimestamp"] = self.iso(-1)
        self.assertEqual(self.c._wait_separation(self.entry, self.pods), 0)

    def test_strict_missing_creation_time_blocks(self):
        self.c.params["strict_ready_time"] = True
        del self.pods["items"][0]["metadata"]["creationTimestamp"]
        with self.assertRaisesRegex(RuntimeError, "creationTimestamp"):
            self.c._wait_separation(self.entry, self.pods)
        self.assertEqual(self.exe.calls, [])

    def test_invalid_creation_time_is_not_ignored(self):
        self.pods["items"][0]["metadata"]["creationTimestamp"] = "invalid"
        with self.assertRaises(ValueError):
            self.c._wait_separation(self.entry, self.pods)
        self.assertEqual(self.exe.calls, [])

    def test_next_case_injection_respects_recreated_pod_pre_age(self):
        created = self.clock.now() - dt.timedelta(seconds=120)
        self.pods["items"][0]["metadata"]["creationTimestamp"] = created.isoformat().replace("+00:00", "Z")
        self.c.prometheus_range_query_fn = lambda svc, metric, start, end, step: [
            (start + i * step, 9 * MIB if metric == "mem" else 10) for i in range(21)]
        for bands in self.c.signal_bands.values():
            bands["mem"] = (16 * MIB, 21 * MIB)
        outcome = self.c.run_case(self.entry)
        self.assertEqual(outcome.export_result, "ok")
        pre_start = parse_utc(outcome.t_inject) - dt.timedelta(seconds=self.c.params["pre_seconds"])
        self.assertGreaterEqual((pre_start - created).total_seconds(), 600)

    def test_hygiene_recreated_currency_also_warms_up(self):
        self.c.hygiene.prometheus_query = lambda _: 78
        original = self.c.kubectl.rollout_status
        created = self.clock.now()

        def rollout(service, **kwargs):
            result = original(service, **kwargs)
            pod = self.pods["items"][1]
            pod["metadata"]["name"] = "currencyservice-new-1"
            pod["metadata"]["creationTimestamp"] = created.isoformat().replace("+00:00", "Z")
            pod["status"]["conditions"][0]["lastTransitionTime"] = created.isoformat().replace("+00:00", "Z")
            return result

        self.c.kubectl.rollout_status = rollout
        outcome = self.c.run_case(self.entry)
        self.assertEqual(outcome.export_result, "ok")
        self.assertEqual(parse_utc(self.state.hygiene_restarts["currencyservice"]), created)
        pre_start = parse_utc(outcome.t_inject) - dt.timedelta(seconds=self.c.params["pre_seconds"])
        self.assertGreaterEqual((pre_start - created).total_seconds(), 600)
