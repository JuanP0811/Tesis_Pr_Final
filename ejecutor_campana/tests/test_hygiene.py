import unittest

from ejecutor.hygiene import (
    all_pods_running_ready,
    currencyservice_needs_restart,
    no_residual_stresschaos,
    settle_elapsed,
)
import datetime


def _pod(name, app, phase="Running", ready=True):
    return {
        "metadata": {"name": name, "labels": {"app": app}},
        "status": {
            "phase": phase,
            "conditions": [{"type": "Ready", "status": "True" if ready else "False"}],
        },
    }


class TestHygiene(unittest.TestCase):
    def test_all_running_ready_ok(self):
        pods = {
            "items": [
                _pod("checkoutservice-1", "checkoutservice"),
                _pod("currencyservice-1", "currencyservice"),
                _pod("productcatalogservice-1", "productcatalogservice"),
                _pod("loadgenerator-1", "loadgenerator"),
            ]
        }
        ok, problems = all_pods_running_ready(
            pods, ("checkoutservice", "currencyservice", "productcatalogservice", "loadgenerator")
        )
        self.assertTrue(ok)
        self.assertEqual(problems, [])

    def test_detects_not_ready_pod(self):
        pods = {"items": [_pod("checkoutservice-1", "checkoutservice", ready=False)]}
        ok, problems = all_pods_running_ready(pods, ("checkoutservice",))
        self.assertFalse(ok)
        self.assertTrue(problems)

    def test_detects_missing_required_label(self):
        pods = {"items": [_pod("checkoutservice-1", "checkoutservice")]}
        ok, problems = all_pods_running_ready(pods, ("checkoutservice", "loadgenerator"))
        self.assertFalse(ok)
        self.assertIn("falta pod con app=loadgenerator", problems)

    def test_no_residual_stresschaos(self):
        ok, names = no_residual_stresschaos({"items": []})
        self.assertTrue(ok)
        ok2, names2 = no_residual_stresschaos({"items": [{"metadata": {"name": "inj-case-2001"}}]})
        self.assertFalse(ok2)
        self.assertEqual(names2, ["inj-case-2001"])

    def test_currencyservice_rule_at_91_minutes_triggers(self):
        self.assertTrue(currencyservice_needs_restart(91, working_set_mib=10))

    def test_currencyservice_rule_at_89_minutes_does_not_trigger(self):
        self.assertFalse(currencyservice_needs_restart(89, working_set_mib=10))

    def test_currencyservice_rule_at_78_mib_triggers(self):
        self.assertTrue(currencyservice_needs_restart(10, working_set_mib=78))

    def test_currencyservice_rule_at_70_mib_does_not_trigger(self):
        self.assertFalse(currencyservice_needs_restart(10, working_set_mib=70))

    def test_settle_elapsed(self):
        t0 = datetime.datetime(2030, 1, 1, tzinfo=datetime.timezone.utc)
        self.assertFalse(settle_elapsed(t0, t0 + datetime.timedelta(seconds=100), 120))
        self.assertTrue(settle_elapsed(t0, t0 + datetime.timedelta(seconds=120), 120))


if __name__ == "__main__":
    unittest.main()
