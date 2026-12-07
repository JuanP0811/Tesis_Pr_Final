import unittest

from ejecutor.kubeclient import FakeExecutor, ForbiddenKubectlCommand, KubectlRunner


class TestAllowlist(unittest.TestCase):
    def setUp(self):
        self.exe = FakeExecutor()
        self.k = KubectlRunner(executor=self.exe)

    def test_get_describe_logs_allowed(self):
        self.k.get(["pods", "-n", "online-boutique", "-o", "json"])
        self.k.describe(["pod", "foo", "-n", "online-boutique"])
        self.k.logs(["pod/foo", "-n", "online-boutique"])
        self.assertEqual(len(self.exe.calls), 3)

    def test_apply_stresschaos_requires_inj_prefix(self):
        with self.assertRaises(ForbiddenKubectlCommand):
            self.k.apply_stresschaos("x.yaml", "smoke-cpu-checkout")

    def test_apply_stresschaos_allowed_with_inj_prefix(self):
        self.k.apply_stresschaos("x.yaml", "inj-case-2001")
        self.assertIn("apply", self.exe.calls[-1])

    def test_delete_stresschaos_requires_inj_prefix(self):
        with self.assertRaises(ForbiddenKubectlCommand):
            self.k.delete_stresschaos("other-name")

    def test_patch_rejects_non_target_service(self):
        with self.assertRaises(ForbiddenKubectlCommand):
            self.k.patch_deployment_strategy("frontend", {"type": "Recreate"})

    def test_set_resources_rejects_non_target_service(self):
        with self.assertRaises(ForbiddenKubectlCommand):
            self.k.set_resources_memory("redis-cart", "24Mi")

    def test_set_env_rejects_non_target_service(self):
        with self.assertRaises(ForbiddenKubectlCommand):
            self.k.set_env_unset("cartservice", "FOO")

    def test_rollout_rejects_non_target_service(self):
        with self.assertRaises(ForbiddenKubectlCommand):
            self.k.rollout_restart("loadgenerator")

    def test_patch_allowed_for_target_services(self):
        for svc in ("checkoutservice", "currencyservice", "productcatalogservice"):
            self.k.patch_deployment_strategy(svc, {"type": "Recreate"})

    def test_raw_always_forbidden(self):
        with self.assertRaises(ForbiddenKubectlCommand):
            self.k.raw(["delete", "namespace", "online-boutique"])
        with self.assertRaises(ForbiddenKubectlCommand):
            self.k.raw(["exec", "-it", "pod/foo", "--", "sh"])


if __name__ == "__main__":
    unittest.main()
