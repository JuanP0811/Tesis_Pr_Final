import ast
from contextlib import redirect_stderr
from copy import deepcopy
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import rca_k8s
from rca_k8s.cli import main
from rca_k8s.loader import CaseFormatError, load_case
from rca_k8s.rules import RULES_PROFILE, evaluate_case, f_flags, profile_sha256

ROOT = Path(__file__).resolve().parents[1]
START = 1794182400.0  # 2026-11-09T00:00:00Z, synthetic boundary only.


def entry(value=1.0, pod="pod-a", container="app", reason=None):
    labels = {"pod": pod, "container": container}
    if reason is not None:
        labels["reason"] = reason
    return {"labels": labels, "value": value}


def event(reason="BackOff", phase="POST", kind="Pod", types=None, count=3):
    return {"service": "svc", "object_kind": kind, "object_name": "private-object",
            "reason": reason, "types": ["Warning"] if types is None else types,
            "count": count, "first_phase": phase, "last_phase": "POST",
            "messages_sample": ["private-message"]}


class SyntheticCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="synthetic-k8s-", dir=ROOT)
        self.addCleanup(self.temp.cleanup)
        self.case = Path(self.temp.name)
        self.service = {
            "pods": [{"pod": "pod-a"}],
            "over_time": {"restarts_increase": {"PRE": [entry(0)], "POST": [entry(0)]}},
            "series": {"container_ready": [{"labels": {"pod": "pod-a"}, "points": [
                [START, 1.0], [START + 60, 1.0], [START + 61, 1.0], [START + 62, 1.0],
            ]}]},
        }
        self.metrics = {"window": {"start": "2026-11-09T00:00:00Z",
                                   "t_inject": "2026-11-09T00:01:00Z",
                                   "end": "2026-11-09T00:02:00Z",
                                   "pre_seconds": 60, "post_seconds": 60},
                        "services": {"svc": self.service}}
        self.state = {"events_grouped": []}

    def write_case(self):
        (self.case / "metrics.json").write_text(json.dumps(self.metrics), encoding="utf-8")
        (self.case / "k8s_state.json").write_text(json.dumps(self.state), encoding="utf-8")

    def result(self):
        self.write_case()
        return evaluate_case(self.case)

    def rule(self, name):
        return self.result()["services"]["svc"][name]

    def phases(self, name, pre=None, post=None):
        self.service["over_time"][name] = {"PRE": pre or [], "POST": post or []}

    def assert_rule(self, name, status, code):
        result = self.rule(name)
        self.assertEqual(result["status"], status)
        self.assertEqual(result["reason_codes"], [code])
        return result["evidence"]

    def ready(self, pre, post):
        self.service["series"]["container_ready"] = [{"labels": {"pod": "pod-a"},
            "points": [[START + i, value] for i, value in enumerate(pre)] +
                      [[START + 60 + i, value] for i, value in enumerate(post)]}]

    def test_k1_new_restarts_and_service_aggregation(self):
        self.phases("restarts_increase", post=[entry(2, pod="z"), entry(1, pod="a"), entry(-5)])
        evidence = self.assert_rule("K1", "triggered", "RESTARTS_NEW_IN_POST")
        self.assertEqual(evidence, {"restarts_pre": 0, "restarts_post": 3, "pods": ["a", "z"]})

    def test_k1_zero(self):
        self.assert_rule("K1", "not_triggered", "NO_RESTARTS_IN_POST")

    def test_k1_already_pre(self):
        self.phases("restarts_increase", pre=[entry()], post=[entry(2)])
        self.assert_rule("K1", "not_assessable", "RESTARTS_ALREADY_IN_PRE")

    def test_k1_empty_post(self):
        self.phases("restarts_increase")
        evidence = self.assert_rule("K1", "not_assessable", "SERIES_MISSING_POST")
        self.assertIsNone(evidence["restarts_post"])

    def test_k1_absent_post(self):
        self.service["over_time"] = {}
        self.assert_rule("K1", "not_assessable", "SERIES_MISSING_POST")

    def test_k2_new_oom_with_exit_context(self):
        self.phases("terminated_reason_max", post=[entry(reason="OOMKilled")])
        self.phases("last_terminated_reason", post=[entry(reason="OOMKilled")])
        self.phases("last_terminated_exitcode", post=[entry(137)])
        evidence = self.assert_rule("K2", "triggered", "TERMINATED_NEW_IN_POST")
        self.assertEqual(evidence["terminations"], [
            {"pod": "pod-a", "container": "app", "reason": "OOMKilled", "exit_code": 137}])

    def test_k2_inherited_across_both_series(self):
        self.phases("last_terminated_reason", pre=[entry(reason="OOMKilled")])
        self.phases("terminated_reason_max", post=[entry(reason="OOMKilled")])
        self.assert_rule("K2", "not_triggered", "TERMINATION_ALREADY_IN_PRE")

    def test_k2_completed_ignored(self):
        self.phases("terminated_reason_max", post=[entry(reason="Completed")])
        self.assert_rule("K2", "not_triggered", "NO_TERMINATION_RECORDED_IN_POST")

    def test_k2_exitcode_alone_does_not_trigger(self):
        self.phases("last_terminated_exitcode", post=[entry(137)])
        self.assert_rule("K2", "not_triggered", "NO_TERMINATION_RECORDED_IN_POST")

    def test_k2_replaced_pod_is_new_tuple(self):
        self.phases("last_terminated_reason", pre=[entry(reason="OOMKilled")],
                    post=[entry(pod="pod-b", reason="OOMKilled")])
        evidence = self.assert_rule("K2", "triggered", "TERMINATED_NEW_IN_POST")
        self.assertIsNone(evidence["terminations"][0]["exit_code"])

    def test_k2_absent_termination_normal_with_other_post_data(self):
        self.assert_rule("K2", "not_triggered", "NO_TERMINATION_RECORDED_IN_POST")

    def test_k2_empty_all_post_is_not_assessable(self):
        self.service["over_time"] = {"terminated_reason_max": {"POST": []}}
        self.assert_rule("K2", "not_assessable", "SERIES_MISSING_POST")

    def test_k2_value_zero_does_not_record_reason(self):
        self.phases("last_terminated_reason", post=[entry(0, reason="Error")])
        self.assert_rule("K2", "not_triggered", "NO_TERMINATION_RECORDED_IN_POST")

    def test_k3_new_crashloop(self):
        self.phases("waiting_reason_max", post=[entry(reason="CrashLoopBackOff")])
        self.assert_rule("K3", "triggered", "WAITING_NEW_IN_POST")

    def test_k3_startup_reasons_ignored(self):
        self.phases("waiting_reason_max", post=[entry(reason="ContainerCreating"),
                                                entry(reason="PodInitializing")])
        self.assert_rule("K3", "not_triggered", "NO_WAITING_REASON_IN_POST")

    def test_k3_inherited(self):
        self.phases("waiting_reason_max", pre=[entry(reason="CrashLoopBackOff")],
                    post=[entry(reason="CrashLoopBackOff")])
        self.assert_rule("K3", "not_triggered", "WAITING_ALREADY_IN_PRE")

    def test_k3_absent_with_other_post_data(self):
        self.assert_rule("K3", "not_triggered", "NO_WAITING_REASON_IN_POST")

    def test_k3_no_post_data(self):
        self.service["over_time"] = {}
        self.assert_rule("K3", "not_assessable", "SERIES_MISSING_POST")

    def test_k4_three_unready(self):
        self.ready([1], [0, 0, 0])
        evidence = self.assert_rule("K4", "triggered", "UNREADY_NEW_IN_POST")
        self.assertEqual(evidence, {"unready_pre": 0, "unready_post": 3,
                                    "samples_pre": 1, "samples_post": 3})

    def test_k4_gradual_replacement_max_by_timestamp(self):
        self.ready([1], [1, 1, 1])
        self.service["series"]["container_ready"].append({"labels": {"pod": "pod-b"},
            "points": [[START + 60 + i, 0] for i in range(3)]})
        evidence = self.assert_rule("K4", "not_triggered", "READY_IN_POST")
        self.assertEqual(evidence["samples_post"], 3)
        self.assertEqual(evidence["unready_post"], 0)

    def test_k4_two_samples_not_enough(self):
        self.ready([1], [0, 0])
        self.assert_rule("K4", "not_triggered", "READY_IN_POST")

    def test_k4_unready_pre_not_assessable(self):
        self.ready([0], [0, 0, 0])
        self.assert_rule("K4", "not_assessable", "UNREADY_ALREADY_IN_PRE")

    def test_k4_missing_post(self):
        self.ready([1], [])
        self.assert_rule("K4", "not_assessable", "SERIES_MISSING_POST")

    def test_k4_no_series(self):
        self.service["series"] = {}
        self.assert_rule("K4", "not_assessable", "SERIES_MISSING_POST")

    def test_k4_boundaries_and_distinct_timestamps(self):
        self.service["series"]["container_ready"] = [{"points": [
            [START - 1, 0], [START, 1], [START + 59.5, 1],
            [START + 60, 0], [START + 60, 0], [START + 61, 0],
            [START + 120, 0], [START + 121, 0],
        ]}]
        evidence = self.assert_rule("K4", "triggered", "UNREADY_NEW_IN_POST")
        self.assertEqual(evidence["samples_pre"], 2)
        self.assertEqual(evidence["samples_post"], 3)

    def test_k5_corroboration_alone_never_scores(self):
        self.state["events_grouped"] = [event()]
        service = self.result()["services"]["svc"]
        self.assertEqual(service["K5"]["status"], "triggered")
        self.assertEqual(service["K5"]["reason_codes"], ["WARNING_EVENTS_NEW_IN_POST"])
        self.assertTrue(service["corroborated_by_events"])
        self.assertEqual(service["f_flag"], 0)
        self.assertEqual(service["f_status"], "no_evidence")

    def test_k5_old_or_unknown_first_phase_ignored(self):
        self.state["events_grouped"] = [event(phase=None), event(phase="PRE")]
        self.assert_rule("K5", "not_triggered", "NO_WARNING_EVENTS_NEW_IN_POST")

    def test_k5_aggregates_sorted_and_filters_identity(self):
        self.state["events_grouped"] = [event("Unhealthy", count=2), event(count=4), event(count=5),
                                        event(kind="Deployment"), event("UnknownWarning")]
        unrelated = event()
        unrelated["service"] = "other"
        self.state["events_grouped"].append(unrelated)
        evidence = self.assert_rule("K5", "triggered", "WARNING_EVENTS_NEW_IN_POST")
        self.assertEqual(evidence["events"], [{"reason": "BackOff", "count": 9},
                                              {"reason": "Unhealthy", "count": 2}])
        text = json.dumps(evidence)
        self.assertNotIn("private", text)

    def test_campaign_normal_events_never_trigger(self):
        for phase in ("PRE", "POST"):
            for reason in ("ScalingReplicaSet", "Scheduled", "Created", "Pulled", "Started",
                           "Killing", "SuccessfulCreate", "SuccessfulDelete", "BackOff"):
                self.state["events_grouped"].append(event(reason, phase, types=["Normal"]))
        self.state["events_grouped"].append(event(types=["Warning", "Normal"]))
        service = self.result()["services"]["svc"]
        self.assertTrue(all(service[key]["status"] == "not_triggered"
                            for key in ("K1", "K2", "K3", "K4", "K5")))

    def test_no_injection_leak_in_full_cli_output(self):
        self.state["events_grouped"] = [event(kind="PodNetworkChaos"), event(kind="StressChaos"),
                                        event(kind="NetworkChaos"), event(kind="CustomChaos")]
        for value in self.state["events_grouped"]:
            value["reason"] = "Chaos-secret"
            value["object_name"] = "Chaos-name"
            value["messages_sample"] = ["Chaos-message"]
        self.state["pods"] = [{"snapshot": "Chaos-snapshot"}]
        self.write_case()
        output = self.case / "out.json"
        self.assertEqual(main(["evaluate", "--case-dir", str(self.case), "--out", str(output)]), 0)
        text = output.read_text(encoding="utf-8")
        self.assertNotIn("Chaos", text)
        self.assertNotIn("PodNetworkChaos", text)
        self.assertEqual(json.loads(text)["services"]["svc"]["K5"]["evidence"], {"events": []})

    def test_all_not_assessable_and_pure_flags(self):
        self.service.clear()
        result = self.result()
        before = deepcopy(result)
        self.assertEqual(result["services"]["svc"]["f_status"], "not_assessable")
        self.assertEqual(f_flags(result), {"svc": 0})
        self.assertEqual(result, before)

    def test_any_primary_trigger_sets_flag_one(self):
        self.phases("restarts_increase", post=[entry(1)])
        self.phases("waiting_reason_max", post=[entry(reason="ErrImagePull")])
        result = self.result()
        self.assertEqual(result["services"]["svc"]["f_status"], "evidence")
        self.assertEqual(f_flags(result), {"svc": 1})

    def test_deterministic_bytes_and_sorted_services(self):
        self.metrics["services"] = {"zeta": deepcopy(self.service), "alpha": self.service}
        self.write_case()
        for name in ("one.json", "two.json"):
            self.assertEqual(main(["evaluate", "--case-dir", str(self.case),
                                   "--out", str(self.case / name)]), 0)
        first = (self.case / "one.json").read_bytes()
        self.assertEqual(first, (self.case / "two.json").read_bytes())
        result = evaluate_case(self.case)
        self.assertEqual(list(result["services"]), ["alpha", "zeta"])
        expected = json.dumps(result, sort_keys=True, indent=2, ensure_ascii=False,
                              allow_nan=False) + "\n"
        self.assertEqual(first, expected.encode("utf-8"))
        self.assertNotIn(str(self.case), expected)

    def test_cli_module_creates_and_refuses_existing_without_touching(self):
        self.write_case()
        output = self.case / "cli.json"
        command = [sys.executable, "-B", "-m", "rca_k8s", "evaluate", "--case-dir",
                   str(self.case), "--out", str(output)]
        first = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, check=False)
        self.assertEqual(first.returncode, 0, first.stderr)
        original = output.read_bytes()
        stat = output.stat()
        second = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, check=False)
        self.assertEqual(second.returncode, 2, second.stderr)
        self.assertEqual(output.read_bytes(), original)
        self.assertEqual(output.stat().st_mtime_ns, stat.st_mtime_ns)

    def test_cli_requires_existing_parent(self):
        self.write_case()
        with redirect_stderr(io.StringIO()):
            code = main(["evaluate", "--case-dir", str(self.case),
                         "--out", str(self.case / "missing" / "out.json")])
        self.assertEqual(code, 2)
        self.assertFalse((self.case / "missing").exists())

    def test_loader_missing_window(self):
        del self.metrics["window"]
        self.write_case()
        with self.assertRaises(CaseFormatError) as caught:
            load_case(self.case)
        self.assertEqual(caught.exception.code, "MISSING_WINDOW")

    def test_loader_missing_services_and_events(self):
        del self.metrics["services"]
        self.write_case()
        with self.assertRaises(CaseFormatError) as caught:
            load_case(self.case)
        self.assertEqual(caught.exception.code, "MISSING_SERVICES")
        self.metrics["services"] = {}
        del self.state["events_grouped"]
        self.write_case()
        with self.assertRaises(CaseFormatError) as caught:
            load_case(self.case)
        self.assertEqual(caught.exception.code, "MISSING_EVENTS_GROUPED")

    def test_loader_hashes_original_bytes_and_utc_epoch(self):
        self.write_case()
        loaded = load_case(self.case)
        for name in ("metrics.json", "k8s_state.json"):
            self.assertEqual(loaded["inputs_sha256"][name],
                             hashlib.sha256((self.case / name).read_bytes()).hexdigest())
        self.assertEqual(loaded["window_epoch"],
                         {"start": START, "t_inject": START + 60, "end": START + 120})

    def test_invalid_input_codes(self):
        for invalid in (None, [], {"start": "bad", "t_inject": "bad", "end": "bad"},
                        {"start": "2026-11-09T00:00:00", "t_inject": "x", "end": "x"}):
            with self.subTest(window=invalid):
                self.metrics["window"] = invalid
                self.write_case()
                with self.assertRaises(CaseFormatError) as caught:
                    load_case(self.case)
                self.assertEqual(caught.exception.code, "INVALID_WINDOW")

    def test_nonfinite_input_rejected(self):
        self.service["over_time"]["restarts_increase"]["POST"][0]["value"] = float("nan")
        self.write_case()
        with self.assertRaises(CaseFormatError) as caught:
            load_case(self.case)
        self.assertEqual(caught.exception.code, "INVALID_JSON")

    def test_loader_reads_only_two_inputs_at_runtime(self):
        self.write_case()
        real_read = Path.read_bytes
        reads = []

        def guarded_read(path):
            self.assertIn(path, [self.case / "metrics.json", self.case / "k8s_state.json"])
            reads.append(path.name)
            return real_read(path)

        with patch.object(Path, "read_bytes", guarded_read):
            evaluate_case(self.case)
        self.assertEqual(reads, ["metrics.json", "k8s_state.json"])


class ProfileAndSourceTests(unittest.TestCase):
    def test_profile_canonical_stable_and_sensitive(self):
        expected = hashlib.sha256(json.dumps(RULES_PROFILE, sort_keys=True, separators=(",", ":"),
                                              ensure_ascii=False).encode("utf-8")).hexdigest()
        self.assertEqual(profile_sha256(), expected)
        self.assertEqual(profile_sha256(), expected)
        for key in RULES_PROFILE:
            with self.subTest(constant=key):
                value = RULES_PROFILE[key]
                changed = value + ["synthetic"] if isinstance(value, list) else value + 1
                with patch.dict(RULES_PROFILE, {key: changed}):
                    self.assertNotEqual(profile_sha256(), expected)
                self.assertEqual(profile_sha256(), expected)

    def test_frozen_profile_and_versions(self):
        self.assertEqual(rca_k8s.__version__, "1.0.0")
        self.assertEqual(rca_k8s.RULES_VERSION, "K8S-RULES-1.0.0")
        self.assertEqual(RULES_PROFILE, {
            "terminated_reasons": ["OOMKilled", "Error", "ContainerCannotRun", "DeadlineExceeded"],
            "waiting_reasons": ["CrashLoopBackOff", "ImagePullBackOff", "ErrImagePull",
                                "CreateContainerConfigError", "CreateContainerError", "InvalidImageName"],
            "min_unready_samples": 3, "event_object_kinds": ["Pod"],
            "event_warning_reasons": ["BackOff", "Unhealthy", "Evicted", "FailedScheduling",
                                      "FailedMount", "OOMKilling", "Failed", "FailedCreatePodSandBox"],
        })

    def test_a6_source_inspection_for_imports_and_file_reads(self):
        forbidden_imports = {"socket", "urllib", "http", "subprocess"}
        read_calls = []
        loader_calls = []
        for source in sorted((ROOT / "rca_k8s").glob("*.py")):
            tree = ast.parse(source.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        self.assertNotIn(alias.name.split(".")[0], forbidden_imports)
                if isinstance(node, ast.ImportFrom):
                    self.assertNotIn((node.module or "").split(".")[0], forbidden_imports)
                if isinstance(node, ast.Call):
                    function = node.func
                    name = function.attr if isinstance(function, ast.Attribute) else (
                        function.id if isinstance(function, ast.Name) else "")
                    self.assertNotIn(name, {"eval", "exec", "__import__", "read_text", "iterdir", "glob", "rglob"})
                    if name == "read_bytes":
                        self.assertEqual(source.name, "loader.py")
                        read_calls.append(ast.unparse(node))
                    if name == "open":
                        self.assertEqual(source.name, "cli.py")
                        self.assertIsInstance(function, ast.Attribute)
                        self.assertEqual(ast.unparse(function.value), "output")
                        self.assertEqual(ast.literal_eval(node.args[0]), "x")
                    if name == "_read_input":
                        self.assertEqual(source.name, "loader.py")
                        loader_calls.append(ast.unparse(node.args[0]))
        self.assertEqual(read_calls, ["path.read_bytes()"])
        self.assertEqual(loader_calls, ["directory / 'metrics.json'", "directory / 'k8s_state.json'"])


if __name__ == "__main__":
    unittest.main()
