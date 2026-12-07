"""El wrapper de kubectl debe aceptar SOLO get/describe/logs y rechazar todo lo demas
ANTES de invocar el proceso."""

import ast
import pathlib
import unittest
from types import SimpleNamespace

from rca_exporter.kube import ALLOWED_VERBS, ForbiddenKubectlVerb, ReadOnlyKubectl

PKG = pathlib.Path(__file__).resolve().parents[1] / "rca_exporter"


class RecordingRunner:
    def __init__(self):
        self.calls = []

    def __call__(self, cmd, **kw):
        self.calls.append(cmd)
        return SimpleNamespace(returncode=0, stdout="{}", stderr="")


class TestReadOnlyKubectl(unittest.TestCase):
    def setUp(self):
        self.runner = RecordingRunner()
        self.k = ReadOnlyKubectl(context="ctx", namespace="ns", runner=self.runner)

    def test_allowed_verbs_are_exactly_get_describe_logs(self):
        self.assertEqual(ALLOWED_VERBS, frozenset({"get", "describe", "logs"}))

    def test_rejects_apply_and_delete_without_invoking_kubectl(self):
        for verb in ("apply", "delete"):
            with self.subTest(verb=verb):
                with self.assertRaises(ForbiddenKubectlVerb):
                    self.k.run(verb, "-f", "x.yaml")
        self.assertEqual(self.runner.calls, [], "kubectl nunca debe invocarse con un verbo prohibido")
        self.assertEqual(self.k.calls, [])

    def test_rejects_all_other_mutating_or_interactive_verbs(self):
        forbidden = ["patch", "edit", "exec", "cp", "create", "replace", "scale", "rollout", "label",
                     "annotate", "taint", "drain", "cordon", "uncordon", "set", "expose", "run",
                     "attach", "port-forward", "proxy", "debug", "auth", "certificate", "autoscale",
                     "config", "version", "", "GET", "Get", " get", "get ", "--context"]
        for verb in forbidden:
            with self.subTest(verb=verb):
                with self.assertRaises(ForbiddenKubectlVerb):
                    self.k.run(verb, "pods")
        self.assertEqual(self.runner.calls, [])

    def test_rejects_non_string_verb(self):
        with self.assertRaises(ForbiddenKubectlVerb):
            self.k.run(None)  # type: ignore[arg-type]
        self.assertEqual(self.runner.calls, [])

    def test_rejects_blocking_flags(self):
        for verb, flag in (("get", "--watch"), ("get", "-w"), ("logs", "-f"), ("logs", "--follow")):
            with self.subTest(flag=flag):
                with self.assertRaises(ForbiddenKubectlVerb):
                    self.k.run(verb, "pods", flag)
        self.assertEqual(self.runner.calls, [])

    def test_allowed_verbs_invoke_with_context_and_namespace(self):
        self.k.run("get", "pods", "-o", "json")
        self.k.run("describe", "pod", "x")
        self.k.run("logs", "x", "--tail", "5")
        self.assertEqual(len(self.runner.calls), 3)
        self.assertEqual(self.runner.calls[0][:6], ["kubectl", "get", "--context", "ctx", "--namespace", "ns"])
        self.assertEqual([c[1] for c in self.runner.calls], ["get", "describe", "logs"])

    def test_verb_is_always_first_argument(self):
        # Un verbo prohibido escondido como argumento no cambia el verbo efectivo.
        self.k.run("get", "delete")
        self.assertEqual(self.runner.calls[0][1], "get")


class TestSingleWrapper(unittest.TestCase):
    """Ningun modulo, salvo kube.py, puede importar subprocess (ni os.system/popen)."""

    def test_only_kube_module_spawns_processes(self):
        offenders = []
        for path in PKG.glob("*.py"):
            if path.name == "kube.py":
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import) and any(a.name.split(".")[0] == "subprocess" for a in node.names):
                    offenders.append(f"{path.name}: import subprocess")
                if isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[0] == "subprocess":
                    offenders.append(f"{path.name}: from subprocess")
                if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "os" \
                        and node.attr in ("system", "popen", "execv", "execvp", "spawnv", "spawnl"):
                    offenders.append(f"{path.name}: os.{node.attr}")
        self.assertEqual(offenders, [])


if __name__ == "__main__":
    unittest.main()
