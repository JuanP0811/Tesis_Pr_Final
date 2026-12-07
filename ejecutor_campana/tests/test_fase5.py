"""Restauracion e inventario de red: solo FakeExecutor y reloj virtual."""
import copy
import datetime as dt
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from ejecutor.kubeclient import CommandResult, ForbiddenKubectlCommand
from ejecutor.plan import PlanEntry
from ejecutor.runtime import other_chaos_objects, parse_utc
from tests.test_runner_integration import _make_campaign, _ready_pods_json


class NetworkRestore(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="fase5-", dir=Path(__file__).parent)
        self.addCleanup(temp.cleanup)
        self.c, self.exe, self.clock, self.state, self.truth = _make_campaign(temp.name)
        self.pods = _ready_pods_json()
        self.c.pods_provider = lambda: copy.deepcopy(self.pods)
        self.name = self.pods["items"][0]["metadata"]["name"]
        self.entry = PlanEntry(0, "case-2018", "loss", "checkoutservice")
        self.exe.program(["kubectl", "--context", "docker-desktop", "get", "pods"],
                         CommandResult([], 0, json.dumps(self.pods)))

    def obj(self, spec):
        return {"kind": "PodNetworkChaos", "metadata": {"name": self.name}, "spec": spec}

    def inventory(self, spec):
        return {"items": [self.obj(spec)]}

    def deletes(self):
        return [a for a in self.exe.calls if a[3:5] == ["delete", "podnetworkchaos"]]

    def test_active_rules_empty_after_polls_are_deleted_for_loss_and_delay(self):
        for fault in ("loss", "delay"):
            with self.subTest(fault=fault):
                self.entry.type = fault
                self.exe.calls.clear()
                start = self.clock.now()
                self.c.other_chaos_list_provider = Mock(side_effect=[
                    self.inventory({"tcs": [{}]}), self.inventory({"ipsets": [{}]}),
                    self.inventory({"iptables": [{}]}), self.inventory({})])
                self.assertTrue(self.c._restore(self.entry, None))
                self.assertEqual((self.clock.now() - start).total_seconds(), 15)
                self.assertEqual(len(self.deletes()), 1)
                self.assertEqual(self.deletes()[0][5:], [self.name, "-n", "online-boutique",
                                                        "--ignore-not-found=true"])

    def test_active_rules_timeout_uses_existing_error_path(self):
        self.c.params["podnetworkchaos_wait_seconds"] = 7
        self.c.other_chaos_list_provider = Mock(return_value=self.inventory({"tcs": [1]}))
        self.c.execution_log.event = Mock()
        start = self.clock.now()
        self.assertFalse(self.c._restore(self.entry, None))
        self.assertEqual((self.clock.now() - start).total_seconds(), 7)
        self.assertEqual(self.c.other_chaos_list_provider.call_count, 3)
        self.assertEqual(self.deletes(), [])
        self.assertNotIn(self.entry.service, self.state.last_restored)
        self.assertEqual(self.c.execution_log.event.call_args.args[1], "error_restauracion")

    def test_empty_object_deleted_immediately(self):
        self.c.other_chaos_list_provider = lambda: self.inventory({})
        start = self.clock.now()
        self.assertTrue(self.c._restore(self.entry, None))
        self.assertEqual(self.clock.now(), start)
        self.assertEqual(len(self.deletes()), 1)

    def test_absent_object_does_not_fail_or_delete(self):
        self.assertTrue(self.c._restore(self.entry, None))
        self.assertEqual(self.deletes(), [])

    def test_multiple_target_pods_and_foreign_objects(self):
        second = copy.deepcopy(self.pods["items"][0])
        second["metadata"]["name"] += "-second"
        self.pods["items"].append(second)
        self.exe.program(["kubectl", "--context", "docker-desktop", "get", "pods"],
                         CommandResult([], 0, json.dumps(self.pods)))
        other = self.obj({})
        other["metadata"]["name"] = second["metadata"]["name"]
        foreign = self.obj({"tcs": [1]})
        foreign["metadata"]["name"] = "currencyservice-aaa-1"
        self.c.other_chaos_list_provider = lambda: {"items": [self.obj({}), other, foreign]}
        self.assertTrue(self.c._restore(self.entry, None))
        self.assertEqual({a[5] for a in self.deletes()}, {self.name, other["metadata"]["name"]})

    def test_delete_allowlist_checks_live_pod_and_target_label(self):
        for name, service in (("arbitrary", "checkoutservice"),
                              (self.name, "currencyservice"),
                              ("--all", "checkoutservice"), (self.name, "frontend")):
            with self.subTest(name=name, service=service):
                with self.assertRaises(ForbiddenKubectlCommand):
                    self.c.kubectl.delete_podnetworkchaos(name, service)
        self.assertEqual(self.deletes(), [])

    def test_delete_failure_is_restore_failure(self):
        self.c.other_chaos_list_provider = lambda: self.inventory({})
        self.c.kubectl.delete_podnetworkchaos = Mock(side_effect=RuntimeError("delete failed"))
        self.assertFalse(self.c._restore(self.entry, None))

    def test_hygiene_empty_passes_active_and_other_kinds_block(self):
        for spec, kind, expected in (({}, "PodNetworkChaos", True),
                                      ({"tcs": []}, "PodNetworkChaos", True),
                                      ({"tcs": [1]}, "PodNetworkChaos", False),
                                      ({"ipsets": [1]}, "PodNetworkChaos", False),
                                      ({"iptables": [1]}, "PodNetworkChaos", False),
                                      ({}, "PodIOChaos", False), ({}, "PodHttpChaos", False)):
            with self.subTest(spec=spec, kind=kind):
                obj = self.obj(spec)
                obj["kind"] = kind
                result = self.c.hygiene.check_and_fix(self.pods, {"items": []}, 0, True,
                                                     other_chaos_list_json={"items": [obj]})
                self.assertEqual(result.ok, expected)
                self.assertEqual(any(self.name in p for p in result.problems), not expected)

    def test_discovery_keeps_full_spec_and_supplies_missing_kind(self):
        prefix = ["kubectl", "--context", "docker-desktop", "get"]
        crd = {"metadata": {"name": "podnetworkchaos.chaos-mesh.org"},
               "spec": {"scope": "Namespaced", "names": {"kind": "PodNetworkChaos"}}}
        obj = self.obj({"ipsets": [{"name": "active"}]})
        del obj["kind"]
        self.exe.program(prefix + ["crd"], CommandResult([], 0, json.dumps({"items": [crd]})))
        self.exe.program(prefix + [crd["metadata"]["name"]],
                         CommandResult([], 0, json.dumps({"items": [obj]})))
        result = other_chaos_objects(self.c.kubectl)["items"][0]
        self.assertEqual(result["spec"], obj["spec"])
        self.assertEqual(result["kind"], "PodNetworkChaos")

    def test_empty_internal_object_allows_case_and_clean_cluster_evidence(self):
        self.entry.type = "cpu"
        self.c.other_chaos_list_provider = lambda: self.inventory({})
        outcome = self.c.run_case(self.entry)
        self.assertEqual(outcome.restore_result, "ok")
        records = self.truth.records()
        self.assertTrue(records[-1]["b_cluster_ok"])
        self.assertFalse(records[-1]["contaminado"])

    def test_target_restart_rolls_out_only_four_fault_types(self):
        before = copy.deepcopy(self.pods)
        self.pods["items"][0]["status"]["containerStatuses"][0]["restartCount"] = 1
        for fault in ("cpu", "memory", "delay", "loss", "oom", "crashloop"):
            with self.subTest(fault=fault):
                self.entry.type = fault
                self.entry.var = "SHIPPING_SERVICE_ADDR"
                self.c.kubectl.rollout_restart = Mock()
                self.c.kubectl.rollout_status = Mock()
                self.assertTrue(self.c._restore(self.entry, None, before))
                self.assertEqual(self.c.kubectl.rollout_restart.call_count,
                                 int(fault in ("cpu", "memory", "delay", "loss")))
                self.c.kubectl.rollout_status.assert_called_once_with("checkoutservice", timeout_s=120)

    def test_no_increase_or_only_foreign_restart_does_not_roll_out(self):
        for fault in ("cpu", "memory", "delay", "loss"):
            with self.subTest(fault=fault):
                self.entry.type = fault
                before = copy.deepcopy(self.pods)
                self.pods["items"][1]["status"]["containerStatuses"][0]["restartCount"] += 1
                self.c.kubectl.rollout_restart = Mock()
                self.assertTrue(self.c._restore(self.entry, None, before))
                self.c.kubectl.rollout_restart.assert_not_called()

    def test_failed_restart_rollout_is_restore_failure(self):
        before = copy.deepcopy(self.pods)
        self.pods["items"][0]["status"]["containerStatuses"][0]["restartCount"] = 1
        self.c.kubectl.rollout_status = Mock(side_effect=RuntimeError("rollout failed"))
        self.assertFalse(self.c._restore(self.entry, None, before))

    def test_generic_rollout_new_pod_warms_up_in_next_case(self):
        self.entry.type = "cpu"
        created = []
        original_export = self.c.exporter.export_case

        def export(**kwargs):
            self.pods["items"][0]["status"]["containerStatuses"][0]["restartCount"] += 1
            return original_export(**kwargs)

        def restart(service):
            created.append(self.clock.now())
            pod = self.pods["items"][0]
            pod["metadata"]["name"] = "checkoutservice-new-1"
            pod["metadata"]["creationTimestamp"] = created[-1].isoformat().replace("+00:00", "Z")
            pod["status"]["containerStatuses"][0]["restartCount"] = 0
            pod["status"]["conditions"][0]["lastTransitionTime"] = pod["metadata"]["creationTimestamp"]

        self.c.exporter.export_case = export
        self.c.kubectl.rollout_restart = Mock(side_effect=restart)
        first = self.c.run_case(self.entry)
        self.assertEqual(first.restore_result, "ok")
        self.c.kubectl.rollout_restart.assert_called_once_with("checkoutservice")
        self.c.exporter.export_case = original_export
        next_entry = PlanEntry(1, "case-2020", "cpu", "productcatalogservice")
        second = self.c.run_case(next_entry)
        self.assertEqual(second.export_result, "ok")
        pre_start = parse_utc(second.t_inject) - dt.timedelta(seconds=self.c.params["pre_seconds"])
        self.assertGreaterEqual((pre_start - created[0]).total_seconds(), 600)
