import tempfile
import unittest
from unittest.mock import Mock, call

from ejecutor.clock import FakeClock
from ejecutor.plan import PlanEntry
from ejecutor.runner import SignalNotSteady
from ejecutor.signal_check import wait_for_steady_window
from tests.test_runner_integration import _make_campaign


class TestSignalCheckWindow(unittest.TestCase):
    def setUp(self):
        self.clock = FakeClock()
        self.initial = self.clock.now().timestamp()
        self.bands = {"checkoutservice": {"cpu": (9, 11)}}

    def points(self, values):
        return [(self.initial - 300 + i * 15, value) for i, value in enumerate(values)]

    def wait(self, query, max_seconds=120):
        return wait_for_steady_window(
            query, ["checkoutservice"], self.bands, 300, max_seconds,
            recheck_wait_seconds=60, sleep_fn=self.clock.sleep,
            monotonic_fn=lambda: self.clock.now().timestamp(),
            now_fn=lambda: self.clock.now().timestamp(),
            metrics_by_service={"checkoutservice": ("cpu",)})

    def test_clean_window_passes_without_sleep(self):
        query = Mock(return_value=self.points([10] * 21))
        result = self.wait(query)
        self.assertTrue(result["ok"])
        self.assertEqual(result["rachas"], {"checkoutservice/cpu": 0})
        self.assertEqual(result["valores"], {"checkoutservice": {"cpu": 10}})
        query.assert_called_once_with("checkoutservice", "cpu", self.initial - 300, self.initial, 15)
        self.assertEqual(self.clock.sleep_calls, [])

    def test_two_consecutive_outside_pass(self):
        query = Mock(return_value=self.points([20, 20, 10, 20, 10] + [10] * 16))
        result = self.wait(query)
        self.assertTrue(result["ok"])
        self.assertEqual(result["rachas"], {"checkoutservice/cpu": 2})
        query.assert_called_once()
        self.assertEqual(self.clock.sleep_calls, [])

    def test_three_at_start_waits_and_requeries_shifted_window(self):
        query = Mock(side_effect=[self.points([20] * 3 + [10] * 18),
                                  self.points([10] * 21)])
        result = self.wait(query)
        self.assertTrue(result["ok"])
        self.assertEqual(result["elapsed_s"], 60)
        self.assertEqual(result["rachas"], {"checkoutservice/cpu": 0})
        self.assertEqual(query.call_args_list, [
            call("checkoutservice", "cpu", self.initial - 300, self.initial, 15),
            call("checkoutservice", "cpu", self.initial - 240, self.initial + 60, 15)])
        self.assertEqual(self.clock.sleep_calls, [60])

    def test_persistent_streak_times_out(self):
        query = Mock(return_value=self.points([20] * 3 + [10] * 18))
        result = self.wait(query, max_seconds=90)
        self.assertFalse(result["ok"])
        self.assertEqual(result["elapsed_s"], 90)
        self.assertEqual(result["fuera_de_banda"], ["checkoutservice/cpu"])
        self.assertEqual(result["rachas"], {"checkoutservice/cpu": 3})
        self.assertEqual(query.call_count, 3)
        self.assertEqual(self.clock.sleep_calls, [60, 30])

    def test_campaign_timeout_records_dudoso_and_stops_before_injection(self):
        with tempfile.TemporaryDirectory() as tmp:
            campaign, executor, clock, state, truth = _make_campaign(tmp)
            campaign.params["signal_wait_max_seconds"] = 90
            campaign.prometheus_range_query_fn = Mock(side_effect=(
                lambda svc, metric, start, end, step: [
                    (start + i * step, 1000 if i < 3 else 10) for i in range(21)]))
            campaign.prometheus_query_fn = Mock(side_effect=AssertionError("consulta instantanea"))
            entry = PlanEntry(0, "case-2001", "cpu", "checkoutservice")
            with self.assertRaisesRegex(SignalNotSteady, "senal no estable; campana detenida"):
                campaign._signal(entry)
            record = truth.records()[-1]
            self.assertEqual(record["estado"], "dudoso")
            self.assertEqual(record["error"], "SignalNotSteady")
            self.assertFalse(record["c_senal"]["ok"])
            self.assertEqual(record["c_senal"]["elapsed_s"], 90)
            self.assertEqual(state.phase, "dudoso")
            self.assertEqual(clock.sleep_calls, [60, 30])
            self.assertEqual(executor.calls, [])
            campaign.prometheus_query_fn.assert_not_called()


if __name__ == "__main__":
    unittest.main()
