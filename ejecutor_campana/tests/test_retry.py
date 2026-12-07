"""Reutilizacion modelada por contenido, sin cluster ni HTTP."""
import copy
import json
from pathlib import Path
import shutil
import tempfile
import unittest

from ejecutor.baseline import TARGET_SERVICES
from ejecutor.kubeclient import (ATTEMPT_ANNOTATION, CASE_ANNOTATION,
                                FakeExecutor, KubectlRunner, SubprocessExecutor)
from ejecutor.plan import PlanEntry
from ejecutor.recipes import inject_oom, inject_crashloop
from ejecutor.runtime import get_json
from ejecutor.state import CampaignState
from ejecutor.yamlmini import load_yaml
from tests.test_runner_integration import _make_campaign, _ready_pods_json

ROOT = Path(__file__).resolve().parents[1]


class TestRetry(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="retry-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.fake = self.root / "kubectl.py"
        shutil.copyfile(ROOT / "tests" / "fake_kubectl.py", self.fake)
        self.bases = {s: load_yaml((ROOT / "campana" / (s + "_deployment.yaml")).read_text(encoding="utf-8"))
                      for s in TARGET_SERVICES}
        (self.root / "cluster.json").write_text(json.dumps({
            "deployments": self.bases, "rs_timestamp": "2030-01-01T00:00:00Z"}), encoding="utf-8")
        pods = _ready_pods_json()
        for p in pods["items"]:
            p["metadata"]["creationTimestamp"] = "2030-01-01T00:00:00Z"
            p["status"]["conditions"][0]["lastTransitionTime"] = "2030-01-01T00:00:00Z"
        self.campaign, _, _, _, _ = _make_campaign(str(self.root), pods_provider=lambda: pods)
        self.campaign.kubectl = KubectlRunner(str(self.fake), executor=SubprocessExecutor())
        self.campaign.hygiene.kubectl = self.campaign.kubectl
        self.campaign.params.update(strict_ready_time=True, post_seconds=0, export_delay_seconds=0,
                                    settle_after_ready_seconds=0, replicaset_wait_seconds=2)
        self.campaign.rs_provider = lambda svc: get_json(self.campaign.kubectl, "rs", "-l", "app=" + svc)
        original_executor = self.campaign.kubectl.executor
        def timed_executor(argv):
            stamp = self.campaign.clock.now().strftime("%Y-%m-%dT%H:%M:%SZ")
            data = self.cluster()
            data["rs_timestamp"] = stamp
            (self.root / "cluster.json").write_text(json.dumps(data), encoding="utf-8")
            result = original_executor(argv)
            if "rollout" in argv and "status" in argv:
                for pod in pods["items"]:
                    pod["status"]["conditions"][0]["lastTransitionTime"] = stamp
                    service = pod["metadata"]["labels"]["app"]
                    active = next((rs for rs in self.cluster().get("replicasets", {}).get(service, [])
                                   if rs["spec"]["replicas"] > 0), None)
                    if active:
                        pod["metadata"]["labels"]["pod-template-hash"] = active["metadata"]["labels"]["pod-template-hash"]
            return result
        self.campaign.kubectl.executor = timed_executor

    def cluster(self):
        return json.loads((self.root / "cluster.json").read_text(encoding="utf-8"))

    def events(self):
        return [e for e in self.cluster()["template_events"]
                if ATTEMPT_ANNOTATION in e["template"].get("metadata", {}).get("annotations", {})]

    def test_retry_after_resume_creates_new_rs_for_both_recipes(self):
        for index, (kind, svc, var) in enumerate((("oom", "currencyservice", None),
                               ("crashloop", "checkoutservice", "SHIPPING_SERVICE_ADDR"))):
            with self.subTest(kind=kind):
                entry = PlanEntry(0, "case-" + str(2001 + index), kind, svc, var)
                exporter = self.campaign.exporter

                class Interrupted:
                    def export_case(self, **kwargs):
                        raise RuntimeError("corte simulado")

                self.campaign.exporter = Interrupted()
                with self.assertRaisesRegex(RuntimeError, "corte simulado"):
                    self.campaign.run_case(entry)
                self.assertNotIn(entry.case_id, self.campaign.state.completed_case_ids)
                self.campaign.state = CampaignState.load_or_new(self.campaign.state.path)
                self.assertEqual(self.campaign.state.case_attempts[entry.case_id], 1)
                self.campaign.exporter = exporter
                outcome = self.campaign.run_plan([entry], resume=True)[0]
                self.assertEqual((outcome.export_result, outcome.restore_result), ("ok", "ok"))
                events = [e for e in self.events() if e["service"] == svc]
                self.assertEqual([e["template"]["metadata"]["annotations"][ATTEMPT_ANNOTATION] for e in events], ["1", "2"])
                self.assertFalse(any(e["reused"] for e in events))
                self.assertNotEqual(events[0]["metadata"]["name"], events[1]["metadata"]["name"])
                first, second = (copy.deepcopy(e["template"]) for e in events)
                first["metadata"]["annotations"].pop(ATTEMPT_ANNOTATION)
                second["metadata"]["annotations"].pop(ATTEMPT_ANNOTATION)
                self.assertEqual(first, second)
                live = self.cluster()["deployments"][svc]["spec"]["template"]
                base = copy.deepcopy(self.bases[svc]["spec"]["template"])
                for template in (live, base):
                    template["spec"]["containers"][0]["env"].sort(key=lambda e: e["name"])
                self.assertEqual(live, base)

    def test_without_annotations_reuses_same_rs_and_campaign_aborts(self):
        original = self.campaign.kubectl.executor

        def without_annotations(argv):
            argv = list(argv)
            if "-p" in argv:
                patch = json.loads(argv[-1])
                template = patch.get("spec", {}).get("template")
                if template:
                    template.pop("metadata", None)
                    argv[-1] = json.dumps(patch)
            return original(argv)

        self.campaign.kubectl.executor = without_annotations
        entry = PlanEntry(0, "case-2001", "oom", "currencyservice")
        self.campaign.run_case(entry)
        with self.assertRaisesRegex(RuntimeError, "reutilizacion"):
            self.campaign.run_case(entry)
        events = [e for e in self.cluster()["template_events"] if
                  e["template"]["spec"]["containers"][0]["resources"]["limits"]["memory"] == "24Mi"]
        self.assertEqual(len(events), 2)
        self.assertEqual(events[0]["template"], events[1]["template"])
        self.assertEqual(events[0]["metadata"], events[1]["metadata"])
        self.assertTrue(events[1]["reused"])
        truth = [json.loads(line) for line in Path(self.campaign.truth_log.path).read_text().splitlines()]
        self.assertIn("reutilizacion", truth[-1]["error"])
        self.assertEqual(truth[-1]["restore_result"], "ok")

    def test_counter_is_per_case_persistent_and_old_state_compatible(self):
        path = str(self.root / "old.json")
        Path(path).write_text('{"completed_case_ids": []}', encoding="utf-8")
        state = CampaignState.load_or_new(path)
        self.assertEqual(state.next_attempt("case-2001"), 1)
        self.assertEqual(state.next_attempt("case-2002"), 1)
        state = CampaignState.load_or_new(path)
        self.assertEqual(state.next_attempt("case-2001"), 2)
        self.assertEqual(state.case_attempts["case-2002"], 1)

    def test_annotation_keys_are_neutral_and_in_same_mutation_patch(self):
        for recipe, args in ((inject_oom, ("currencyservice",)),
                             (inject_crashloop, ("checkoutservice", "SHIPPING_SERVICE_ADDR"))):
            with self.subTest(recipe=recipe.__name__):
                exe = FakeExecutor()
                recipe(KubectlRunner(executor=exe), *args, attempt=7, case_id="case-2001")
                self.assertEqual(len(exe.calls), 2)  # estrategia + mutacion atomica
                self.assertIn("--type=strategic", exe.calls[1])
                template = json.loads(exe.calls[1][-1])["spec"]["template"]
                annotations = template["metadata"]["annotations"]
                self.assertEqual(annotations, {ATTEMPT_ANNOTATION: "7", CASE_ANNOTATION: "case-2001"})
                for key in annotations:
                    self.assertRegex(key, r"^execution\.local/(attempt|case)$")
                    for word in ("inyec", "injec", "injection", "injek", "fault", "chaos", "caos", "failure", "fallo", "falla", "oom", "crashloop"):
                        self.assertNotIn(word, key.lower())
                container = template["spec"]["containers"][0]
                self.assertTrue("resources" in container or "env" in container)

    def test_attempt_reserved_before_first_mutation_even_on_error(self):
        def rejected(argv):
            disk = CampaignState.load_or_new(self.campaign.state.path)
            self.assertEqual(disk.case_attempts["case-2001"], 1)
            raise RuntimeError("patch rechazado")

        self.campaign.kubectl.executor = rejected
        # La lectura del snapshot RS no debe pasar por el executor rechazado.
        self.campaign.rs_provider = lambda svc: {"items": []}
        from ejecutor.runner import RestoreFailed
        with self.assertRaises(RestoreFailed):
            self.campaign.run_case(PlanEntry(0, "case-2001", "oom", "currencyservice"))
