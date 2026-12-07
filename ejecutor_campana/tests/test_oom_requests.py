"""Regresion del rechazo real, usando solo kubectl falso local."""
import json
import copy
import contextlib
import io
import shlex
from dataclasses import replace
from pathlib import Path
import shutil
import tempfile
import unittest

from ejecutor.baseline import baseline_from_live_json, load_all_baselines
from ejecutor.kubeclient import KubectlRunner, SubprocessExecutor
from ejecutor.recipes import inject_oom, restore_oom
from ejecutor.plan import PlanEntry
from ejecutor.runner import RestoreFailed
from tests.test_runner_integration import _make_campaign
from ejecutor.yamlmini import load_yaml

ROOT = Path(__file__).resolve().parents[1]
SERVICE = "currencyservice"


class TestOomRequests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="oom-", dir=ROOT)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.fake = self.root / "kubectl.py"
        shutil.copyfile(ROOT / "tests" / "fake_kubectl.py", self.fake)
        self.base_doc = load_yaml((ROOT / "campana" / (SERVICE + "_deployment.yaml")).read_text(encoding="utf-8"))
        self.path = self.root / "cluster.json"
        self.path.write_text(json.dumps({"deployments": {SERVICE: self.base_doc}}), encoding="utf-8")
        self.k = KubectlRunner(str(self.fake), executor=SubprocessExecutor())
        self.base = load_all_baselines(str(ROOT / "campana"))[SERVICE]

    def live(self):
        return json.loads(self.path.read_text(encoding="utf-8"))["deployments"][SERVICE]

    def test_oom_recipe_is_accepted_by_validating_fake(self):
        inject_oom(self.k, SERVICE)
        resources = self.live()["spec"]["template"]["spec"]["containers"][0]["resources"]
        self.assertEqual(resources["limits"]["memory"], "24Mi")
        self.assertEqual(resources["requests"]["memory"], "24Mi")
        calls = [json.loads(line) for line in (self.root / "calls.jsonl").read_text().splitlines()]
        self.assertEqual(len(calls), 2)
        patch = json.loads(calls[1][-1])
        self.assertEqual(patch["spec"]["template"]["spec"]["containers"][0]["resources"],
                         {"limits": {"memory": "24Mi"}, "requests": {"memory": "24Mi"}})

    def patch_resources(self, resources):
        patch = {"spec": {"template": {"spec": {"containers": [{"name": "server", "resources": resources}]}}}}
        return self.k._run(self.k._base() + ["patch", "deployment", SERVICE, "-n", self.k.namespace,
                                            "--type=strategic", "-p", json.dumps(patch)])

    def test_fake_rejects_resulting_request_above_limit_atomically(self):
        for resources, limit in (({"limits": {"memory": "24Mi"}}, "24Mi"),
                                 ({"requests": {"memory": "129Mi"}}, "128Mi"),
                                 ({"limits": {"memory": "24Mi"}, "requests": {"memory": "25Mi"}}, "24Mi"),
                                 ({"limits": {"memory": "0.05Gi"}}, "0.05Gi")):
            with self.subTest(resources=resources):
                with self.assertRaisesRegex(RuntimeError, "must be less than or equal to memory limit of " + limit):
                    self.patch_resources(resources)
                self.assertEqual(self.live(), self.base_doc)

    def test_configurable_injection_and_restore_use_snapshot_values(self):
        # Valores distintos a los observados: no aceptar restauracion hardcodeada.
        base = replace(self.base, limits_memory="192Mi", requests_memory="80Mi",
                       max_surge="30%", max_unavailable="10%")
        inject_oom(self.k, SERVICE, memory_limit="32Mi")
        resources = self.live()["spec"]["template"]["spec"]["containers"][0]["resources"]
        self.assertEqual((resources["limits"]["memory"], resources["requests"]["memory"]), ("32Mi", "32Mi"))
        restore_oom(self.k, SERVICE, base)
        self.assertEqual(base.diff(baseline_from_live_json(SERVICE, self.live())), [])

    def test_baseline_detects_request_only_difference(self):
        doc = copy.deepcopy(self.base_doc)
        self.assertEqual(self.base.requests_memory, "64Mi")
        self.assertEqual(self.base.diff(baseline_from_live_json(SERVICE, doc)), [])
        doc["spec"]["template"]["spec"]["containers"][0]["resources"]["requests"]["memory"] = "48Mi"
        self.assertEqual(self.base.diff(baseline_from_live_json(SERVICE, doc)),
                         ["requests_memory: base='64Mi' vivo='48Mi'"])

    def campaign(self):
        campaign, _, _, _, _ = _make_campaign(str(self.root))
        campaign.kubectl = self.k
        campaign.hygiene.kubectl = self.k
        return campaign

    def test_injection_rejected_after_recreate_is_restored_automatically(self):
        campaign = self.campaign()
        original = self.k.executor
        observed = []

        def reject_memory_patch(argv):
            argv = list(argv)
            if "-p" in argv:
                patch = json.loads(argv[-1])
                template = patch.get("spec", {}).get("template", {})
                annotations = template.get("metadata", {}).get("annotations", {})
                if annotations.get("execution.local/attempt"):
                    observed.append(self.live()["spec"]["strategy"]["type"])
                    # Reproducir el patch antiguo; el rechazo lo hace el doble.
                    template["spec"]["containers"][0]["resources"].pop("requests")
                    argv[-1] = json.dumps(patch)
            return original(argv)

        self.k.executor = reject_memory_patch
        entry = PlanEntry(0, "case-2001", "oom", SERVICE)
        with self.assertRaisesRegex(RuntimeError, "must be less than or equal to memory limit of 24Mi"):
            campaign.run_case(entry)
        self.assertEqual(observed, ["Recreate"])
        self.assertEqual(self.base.diff(baseline_from_live_json(SERVICE, self.live())), [])
        truth = json.loads(Path(campaign.truth_log.path).read_text().splitlines()[-1])
        self.assertEqual(truth["restore_result"], "ok")
        self.assertIsNone(truth["t_inject"])
        self.assertNotIn(entry.case_id, campaign.state.completed_case_ids)

    def test_strategy_restore_attempted_even_if_memory_restore_is_rejected(self):
        inject_oom(self.k, SERVICE)
        with self.assertRaisesRegex(RuntimeError, "must be less than or equal"):
            restore_oom(self.k, SERVICE, replace(self.base, limits_memory="16Mi", requests_memory="64Mi"))
        self.assertEqual(self.live()["spec"]["strategy"], self.base_doc["spec"]["strategy"])

    def test_printed_recovery_patch_restores_both_snapshot_fields(self):
        campaign = self.campaign()
        base = replace(self.base, limits_memory="192Mi", requests_memory="80Mi", max_surge="30%")
        campaign.baselines[SERVICE] = base
        campaign._restore = lambda entry, manifest: False
        entry = PlanEntry(0, "case-2001", "oom", SERVICE)
        output = io.StringIO()
        with contextlib.redirect_stdout(output), self.assertRaises(RestoreFailed) as raised:
            campaign.run_case(entry)
        commands = raised.exception.manual_commands
        self.assertEqual(len(commands), 1)
        self.assertIn(commands[0], output.getvalue())
        argv = shlex.split(commands[0])
        self.k._run(self.k._base() + argv[1:])
        self.assertEqual(base.diff(baseline_from_live_json(SERVICE, self.live())), [])
