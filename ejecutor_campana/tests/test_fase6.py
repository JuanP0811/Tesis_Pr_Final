"""Restauracion por ReplicaSet actual: providers falsos y reloj virtual."""
import copy
import datetime as dt
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from ejecutor.plan import PlanEntry
from tests.test_runner_integration import _make_campaign


class ReplicaSetRestore(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="fase6-", dir=Path(__file__).parent)
        self.addCleanup(temp.cleanup)
        self.c, self.exe, self.clock, self.state, self.truth = _make_campaign(temp.name)
        self.entry = PlanEntry(0, "case-2009", "crashloop", "checkoutservice", "SHIPPING_SERVICE_ADDR")
        self.c.params.update(rollout_timeout_s=5, strict_ready_time=True)
        self.start = self.clock.now()
        self.c.execution_log.event = Mock()
        self.c.rs_provider = Mock(return_value={"items": [self.rs("current")]})
        self.c.pods_provider = Mock(return_value={"items": [self.pod("new")]})

    def iso(self, seconds=0):
        return (self.start + dt.timedelta(seconds=seconds)).isoformat().replace("+00:00", "Z")

    def rs(self, template_hash, created=0, replicas=1):
        return {"metadata": {"labels": {"pod-template-hash": template_hash},
                             "creationTimestamp": self.iso(created)}, "spec": {"replicas": replicas}}

    def pod(self, name, template_hash="current", ready=True, terminating=False, stamp=0):
        metadata = {"name": name, "labels": {"app": self.entry.service, "pod-template-hash": template_hash}}
        if terminating:
            metadata["deletionTimestamp"] = self.iso()
        return {"metadata": metadata, "status": {"conditions": [
            {"type": "Ready", "status": "True" if ready else "False", "lastTransitionTime": self.iso(stamp)}]}}

    def elapsed(self):
        return (self.clock.now() - self.start).total_seconds()

    def assert_timeout(self):
        self.assertFalse(self.c._restore(self.entry, None))
        self.assertEqual(self.elapsed(), 5)
        self.assertNotIn(self.entry.service, self.state.last_restored)
        self.c.execution_log.event.assert_called_with(
            self.entry, "error_restauracion", returncode=1,
            error="pod no Ready al restaurar tras agotar rollout_timeout_s, revisar manualmente")

    def test_terminating_old_rs_pod_is_ignored_for_both_faults(self):
        for fault, service in (("crashloop", "checkoutservice"), ("oom", "currencyservice")):
            with self.subTest(fault=fault):
                self.entry.type, self.entry.service = fault, service
                self.c.pods_provider.return_value = {"items": [
                    self.pod("old", "old", ready=False, terminating=True), self.pod("new")]}
                self.assertTrue(self.c._restore(self.entry, None))
                self.assertEqual(self.elapsed(), 0)
                self.assertEqual(self.c._restored_at, self.iso())

    def test_nonterminating_old_hash_is_also_excluded(self):
        self.c.pods_provider.return_value = {"items": [self.pod("old", "old", ready=False), self.pod("new")]}
        self.assertTrue(self.c._restore(self.entry, None))
        self.assertEqual(self.elapsed(), 0)

    def test_current_unready_pod_times_out_for_both_faults(self):
        for fault, service in (("crashloop", "checkoutservice"), ("oom", "currencyservice")):
            with self.subTest(fault=fault):
                self.entry.type, self.entry.service = fault, service
                self.c.pods_provider.return_value = {"items": [self.pod("new", ready=False)]}
                before = self.clock.now()
                self.assertFalse(self.c._restore(self.entry, None))
                self.assertEqual((self.clock.now() - before).total_seconds(), 5)
                self.assertNotIn(service, self.state.last_restored)
                self.assertEqual(self.c.execution_log.event.call_args.kwargs["error"],
                                 "pod no Ready al restaurar tras agotar rollout_timeout_s, revisar manualmente")

    def test_two_current_pods_wait_for_both_and_use_latest_transition(self):
        self.c.pods_provider.side_effect = [
            {"items": [self.pod("one", stamp=-1), self.pod("two", ready=False)]},
            {"items": [self.pod("one", stamp=-1), self.pod("two", ready=False)]},
            {"items": [self.pod("one", stamp=-1), self.pod("two", stamp=3)]}]
        self.state.case_history.append({"case_id": self.entry.case_id, "t_restaurado": None})
        self.assertTrue(self.c._restore(self.entry, None))
        self.assertEqual(self.elapsed(), 4)
        self.assertEqual(self.c._restored_at, self.iso(3))
        self.assertEqual(self.state.last_restored[self.entry.service]["t_restaurado"], self.iso(3))
        self.assertEqual(self.state.case_history[-1]["t_restaurado"], self.iso(3))

    def test_one_of_two_current_pods_unready_still_times_out(self):
        self.c.pods_provider.return_value = {"items": [self.pod("one"), self.pod("two", ready=False)]}
        self.assert_timeout()
        self.assertEqual(self.c.pods_provider.call_count, 4)

    def test_empty_filtered_set_waits_for_new_pod(self):
        self.c.pods_provider.side_effect = [
            {"items": [self.pod("old", "old", ready=False, terminating=True)]},
            {"items": [self.pod("new", terminating=True)]},
            {"items": [self.pod("new", stamp=4)]}]
        self.assertTrue(self.c._restore(self.entry, None))
        self.assertEqual(self.elapsed(), 4)

    def test_empty_filtered_set_never_counts_as_success(self):
        self.c.pods_provider.return_value = {"items": [self.pod("old", "old")]}
        self.assert_timeout()

    def test_latest_active_rs_wins_and_inactive_newer_rs_is_ignored(self):
        self.c.rs_provider.return_value = {"items": [
            self.rs("inactive", created=2, replicas=0), self.rs("current"), self.rs("old", created=-2)]}
        self.c.pods_provider.return_value = {"items": [
            self.pod("old", "old", ready=False), self.pod("new"), self.pod("inactive", "inactive", ready=False)]}
        self.assertTrue(self.c._restore(self.entry, None))
        self.assertEqual(self.elapsed(), 0)

    def test_status_replicas_and_rechecking_rs_after_poll(self):
        current = self.rs("current")
        current["spec"]["replicas"] = 0
        current["status"] = {"replicas": 1}
        self.c.rs_provider.side_effect = [{"items": []}, {"items": [current]}]
        self.assertTrue(self.c._restore(self.entry, None))
        self.assertEqual(self.elapsed(), 2)

    def test_missing_rs_hash_does_not_match_unlabelled_pods(self):
        del self.c.rs_provider.return_value["items"][0]["metadata"]["labels"]["pod-template-hash"]
        del self.c.pods_provider.return_value["items"][0]["metadata"]["labels"]["pod-template-hash"]
        self.assert_timeout()

    def test_strict_missing_transition_time_still_fails_immediately(self):
        del self.c.pods_provider.return_value["items"][0]["status"]["conditions"][0]["lastTransitionTime"]
        self.assertFalse(self.c._restore(self.entry, None))
        self.assertEqual(self.elapsed(), 0)
        self.assertEqual(self.c.execution_log.event.call_args.kwargs["error"],
                         "Ready sin lastTransitionTime al restaurar")

    def test_nonstrict_missing_transition_time_uses_clock(self):
        self.c.params["strict_ready_time"] = False
        del self.c.pods_provider.return_value["items"][0]["status"]["conditions"][0]["lastTransitionTime"]
        self.assertTrue(self.c._restore(self.entry, None))
        self.assertEqual(self.c._restored_at, self.iso())

    def test_rollout_and_verifier_precede_first_poll(self):
        order = []
        self.c.kubectl.rollout_status = Mock(side_effect=lambda *a, **kw: order.append("rollout"))
        self.c.restore_verifier = Mock(side_effect=lambda entry: order.append("verifier"))
        pods = copy.deepcopy(self.c.pods_provider.return_value)
        self.c.pods_provider.side_effect = lambda: (order.append("pods") or pods)
        self.assertTrue(self.c._restore(self.entry, None))
        self.assertEqual(order, ["rollout", "verifier", "pods"])
        self.c.kubectl.rollout_status.assert_called_once_with(self.entry.service, timeout_s=5)

    def test_four_chaos_types_preserve_absence_check_without_rs_polling(self):
        self.c.rs_provider.side_effect = AssertionError("esta rama no debe consultar ReplicaSets")
        self.c.pods_provider.return_value = {"items": [self.pod("unready", ready=False)]}
        for fault in ("cpu", "memory", "delay", "loss"):
            with self.subTest(fault=fault):
                self.entry.type = fault
                self.assertTrue(self.c._restore(self.entry, None))
                provider = (self.c.stresschaos_list_provider if fault in ("cpu", "memory")
                            else self.c.networkchaos_list_provider)
                residual = lambda: {"items": [{"metadata": {"name": "inj-" + self.entry.case_id}}]}
                if fault in ("cpu", "memory"):
                    self.c.stresschaos_list_provider = residual
                else:
                    self.c.networkchaos_list_provider = residual
                self.assertFalse(self.c._restore(self.entry, None))
                self.assertEqual(self.c.execution_log.event.call_args.kwargs["error"],
                                 "objeto Chaos no confirmado ausente")
                if fault in ("cpu", "memory"):
                    self.c.stresschaos_list_provider = provider
                else:
                    self.c.networkchaos_list_provider = provider
                self.assertEqual(self.elapsed(), 0)
        self.c.rs_provider.assert_not_called()
