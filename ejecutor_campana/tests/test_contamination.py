import unittest

from ejecutor.contamination import (
    check_contamination,
    classify_injected_restart,
    last_terminated_reason,
    not_ready_pods,
    restart_counts_from_pods_json,
)


def _pod(name, restarts=0, ready=True, phase="Running"):
    return {
        "metadata": {"name": name},
        "status": {
            "phase": phase,
            "containerStatuses": [{"restartCount": restarts}],
            "conditions": [{"type": "Ready", "status": "True" if ready else "False"}],
        },
    }


class TestContamination(unittest.TestCase):
    def test_restart_counts_extraction(self):
        pods = {"items": [_pod("a", restarts=2), _pod("b", restarts=0)]}
        self.assertEqual(restart_counts_from_pods_json(pods), {"a": 2, "b": 0})

    def test_not_ready_detection(self):
        pods = {"items": [_pod("a", ready=False), _pod("b", ready=True)]}
        self.assertEqual(not_ready_pods(pods), ["a"])

    def test_foreign_pod_restart_is_contamination_a(self):
        reasons, _ = check_contamination(
            restarts_before={"cartservice-1": 0, "checkoutservice-1": 0},
            restarts_after={"cartservice-1": 1, "checkoutservice-1": 0},
            injected_pod_prefix="checkoutservice",
            is_cpu_or_memory=True,
            not_ready_after=[],
            expected_not_ready_prefixes=[],
            previous_restore_pending=False,
        )
        self.assertEqual(len(reasons), 1)
        self.assertIn("(a)", reasons[0])

    def test_injected_pod_restart_on_cpu_is_contamination_b(self):
        reasons, _ = check_contamination(
            restarts_before={"checkoutservice-1": 0},
            restarts_after={"checkoutservice-1": 1},
            injected_pod_prefix="checkoutservice",
            is_cpu_or_memory=True,
            not_ready_after=[],
            expected_not_ready_prefixes=[],
            previous_restore_pending=False,
        )
        self.assertEqual(len(reasons), 1)
        self.assertIn("(b)", reasons[0])

    def test_injected_pod_restart_on_oom_is_not_b_contamination(self):
        # oom/crashloop esperan reinicios del propio pod inyectado: no cuenta.
        reasons, _ = check_contamination(
            restarts_before={"currencyservice-1": 0},
            restarts_after={"currencyservice-1": 3},
            injected_pod_prefix="currencyservice",
            is_cpu_or_memory=False,
            not_ready_after=[],
            expected_not_ready_prefixes=[],
            previous_restore_pending=False,
        )
        self.assertEqual(reasons, [])

    def test_unrelated_not_ready_pod_is_contamination_c(self):
        reasons, _ = check_contamination(
            restarts_before={},
            restarts_after={},
            injected_pod_prefix="checkoutservice",
            is_cpu_or_memory=True,
            not_ready_after=["cartservice-1"],
            expected_not_ready_prefixes=[],
            previous_restore_pending=False,
        )
        self.assertEqual(len(reasons), 1)
        self.assertIn("(c)", reasons[0])

    def test_pending_previous_restore_is_contamination_d(self):
        reasons, _ = check_contamination(
            restarts_before={},
            restarts_after={},
            injected_pod_prefix="checkoutservice",
            is_cpu_or_memory=True,
            not_ready_after=[],
            expected_not_ready_prefixes=[],
            previous_restore_pending=True,
        )
        self.assertEqual(len(reasons), 1)
        self.assertIn("(d)", reasons[0])

    def test_no_contamination_when_clean(self):
        reasons, _ = check_contamination(
            restarts_before={"checkoutservice-1": 0},
            restarts_after={"checkoutservice-1": 0},
            injected_pod_prefix="checkoutservice",
            is_cpu_or_memory=True,
            not_ready_after=[],
            expected_not_ready_prefixes=[],
            previous_restore_pending=False,
        )
        self.assertEqual(reasons, [])


class TestRule6k(unittest.TestCase):
    target = "checkoutservice-1"

    def check(self, reason="Error", **overrides):
        pod = _pod(self.target, restarts=1)
        pod["status"]["containerStatuses"][0]["lastState"] = {"terminated": {"reason": reason}}
        kwargs = dict(restarts_before={self.target: 0}, restarts_after={self.target: 1},
                      injected_pod_prefix="checkoutservice", is_cpu_or_memory=True,
                      not_ready_after=[], expected_not_ready_prefixes=[],
                      previous_restore_pending=False, fault_type="loss",
                      pods_after_json={"items": [pod]})
        kwargs.update(overrides)
        return check_contamination(**kwargs)

    def test_loss_error_is_induced(self):
        self.assertEqual(self.check(), ([], [self.target]))

    def test_oomkilled_stays_contaminated(self):
        reasons, induced = self.check(reason="OOMKilled")
        self.assertEqual(induced, [])
        self.assertTrue(any("(b)" in reason for reason in reasons))

    def test_other_restart_blocks_exception(self):
        reasons, induced = self.check(restarts_after={self.target: 1, "cartservice-new": 1})
        self.assertEqual(induced, [])
        self.assertTrue(any("(a)" in reason for reason in reasons))
        self.assertTrue(any("(b)" in reason for reason in reasons))

    def test_other_not_ready_blocks_exception(self):
        reasons, induced = self.check(not_ready_after=["cartservice-1"])
        self.assertEqual(induced, [])
        self.assertTrue(any("(c)" in reason for reason in reasons))
        self.assertTrue(any("(b)" in reason for reason in reasons))

    def test_expected_other_not_ready_still_blocks_exception(self):
        reasons, induced = self.check(not_ready_after=["cartservice-1"],
                                      expected_not_ready_prefixes=["cartservice"])
        self.assertEqual(induced, [])
        self.assertEqual(reasons, [f"(b) pod inyectado se reinicio inesperadamente: {self.target}"])

    def test_delay_cpu_memory_and_default_remain_contaminated(self):
        for fault_type in ("delay", "cpu", "memory", None):
            with self.subTest(fault_type=fault_type):
                reasons, induced = self.check(fault_type=fault_type)
                self.assertEqual(induced, [])
                self.assertTrue(any("(b)" in reason for reason in reasons))

    def test_new_foreign_pod_restart_is_detected(self):
        reasons, induced = self.check(restarts_before={}, restarts_after={"cartservice-new": 1})
        self.assertEqual(induced, [])
        self.assertEqual(reasons, ["(a) pod NO inyectado aumento reinicios: cartservice-new 0->1"])

    def test_induced_not_ready_does_not_duplicate_c(self):
        self.assertEqual(self.check(not_ready_after=[self.target]), ([], [self.target]))

    def test_oomkilled_not_ready_keeps_b_and_c(self):
        reasons, induced = self.check(reason="OOMKilled", not_ready_after=[self.target])
        self.assertEqual(induced, [])
        self.assertEqual(len(reasons), 2)
        self.assertTrue(any("(b)" in reason for reason in reasons))
        self.assertTrue(any("(c)" in reason for reason in reasons))

    def test_missing_termination_data_is_allowed_by_rule(self):
        self.assertEqual(self.check(pods_after_json={}), ([], [self.target]))
        self.assertEqual(classify_injected_restart("loss", False, None), "inducido_por_falla")

    def test_last_termination_only_reads_requested_pod(self):
        pod = _pod(self.target)
        pod["status"]["containerStatuses"] = [{}, {"lastState": {"terminated": {"reason": "Error"}}}]
        self.assertEqual(last_terminated_reason({"items": [pod]}, self.target), "Error")
        self.assertIsNone(last_terminated_reason({"items": [pod]}, "missing"))
        pod["status"]["containerStatuses"] = None
        self.assertIsNone(last_terminated_reason({"items": [pod]}, self.target))


if __name__ == "__main__":
    unittest.main()
