import os
import json
import tempfile
import unittest

from ejecutor.kubeclient import FakeExecutor, KubectlRunner
from ejecutor.recipes import (
    inject_crashloop,
    inject_oom,
    render_stresschaos_manifest,
    restore_crashloop,
    restore_oom,
    restore_stresschaos,
)

INFRA_DIR = os.path.join(os.path.dirname(__file__), "..", "infra")


class TestRecipes(unittest.TestCase):
    def setUp(self):
        self.exe = FakeExecutor()
        self.k = KubectlRunner(executor=self.exe)
        self.tmpdir = tempfile.mkdtemp(prefix="ejecutor_test_")

    def test_render_cpu_manifest_has_unique_name_and_no_type_in_name(self):
        info = render_stresschaos_manifest(
            os.path.join(INFRA_DIR, "smoke-cpu-checkout.yaml"),
            "checkoutservice",
            "case-2001",
            360,
            self.tmpdir,
            "cpu",
        )
        self.assertEqual(info.name, "inj-case-2001")
        self.assertNotIn("cpu", info.name)
        with open(info.rendered_path, encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn("name: inj-case-2001", text)
        self.assertIn("app: checkoutservice", text)
        self.assertIn('duration: "360s"', text)

    def test_cpu_inject_then_restore_commands(self):
        info = render_stresschaos_manifest(
            os.path.join(INFRA_DIR, "smoke-cpu-checkout.yaml"), "checkoutservice", "case-2001", 360, self.tmpdir, "cpu"
        )
        self.k.apply_stresschaos(info.rendered_path, info.name)
        restore_stresschaos(self.k, info)
        self.assertEqual(self.exe.calls[0][3], "apply")
        self.assertEqual(self.exe.calls[1][3], "delete")
        self.assertIn("inj-case-2001", self.exe.calls[1])

    def test_memory_valid_only_checkout_and_productcatalog_by_recipe_doc(self):
        # La propia receta no impide el servicio (eso lo valida plan.py);
        # aqui solo verificamos que renderiza igual para ambos.
        for svc in ("checkoutservice", "productcatalogservice"):
            info = render_stresschaos_manifest(
                os.path.join(INFRA_DIR, "smoke-mem-checkout.yaml"), svc, "case-x", 360, self.tmpdir, "memory"
            )
            with open(info.rendered_path, encoding="utf-8") as fh:
                self.assertIn(f"app: {svc}", fh.read())

    def test_oom_inject_commands_then_restore_are_inverse(self):
        inject_oom(self.k, "currencyservice", memory_limit="24Mi")
        self.assertEqual(self.exe.calls[0][3], "patch")
        self.assertIn('"Recreate"', self.exe.calls[0][-1])
        patch = json.loads(self.exe.calls[1][-1])["spec"]["template"]
        self.assertEqual(patch["spec"]["containers"][0]["resources"]["limits"]["memory"], "24Mi")
        self.assertEqual(patch["metadata"]["annotations"]["execution.local/attempt"], "1")

        restore_oom(self.k, "currencyservice")
        patch = json.loads(self.exe.calls[2][-1])["spec"]["template"]
        self.assertEqual(patch["spec"]["containers"][0]["resources"]["limits"]["memory"], "128Mi")
        self.assertIsNone(patch["metadata"]["annotations"]["execution.local/attempt"])
        self.assertIn('"RollingUpdate"', self.exe.calls[3][-1])

    def test_crashloop_inject_then_restore_inverse(self):
        inject_crashloop(self.k, "checkoutservice", "SHIPPING_SERVICE_ADDR")
        self.assertEqual(self.exe.calls[0][3], "patch")
        patch = json.loads(self.exe.calls[1][-1])["spec"]["template"]
        self.assertEqual(patch["spec"]["containers"][0]["env"], [{"name": "SHIPPING_SERVICE_ADDR", "$patch": "delete"}])
        self.assertEqual(patch["metadata"]["annotations"]["execution.local/attempt"], "1")

        restore_crashloop(self.k, "checkoutservice", "SHIPPING_SERVICE_ADDR", "shippingservice:50051")
        patch = json.loads(self.exe.calls[2][-1])["spec"]["template"]
        self.assertEqual(patch["spec"]["containers"][0]["env"], [{"name": "SHIPPING_SERVICE_ADDR", "value": "shippingservice:50051"}])
        self.assertIsNone(patch["metadata"]["annotations"]["execution.local/attempt"])
        self.assertIn('"RollingUpdate"', self.exe.calls[3][-1])


if __name__ == "__main__":
    unittest.main()
