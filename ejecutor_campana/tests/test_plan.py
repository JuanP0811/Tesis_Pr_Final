import unittest

from ejecutor.plan import (
    DEFAULT_PLAN_SPEC,
    InvalidPlanSpec,
    generate_plan,
    validate_combo,
)


class TestPlan(unittest.TestCase):
    def test_default_plan_has_17_cases(self):
        entries = generate_plan(DEFAULT_PLAN_SPEC, seed=42)
        self.assertEqual(len(entries), 17)

    def test_same_seed_same_order(self):
        a = generate_plan(DEFAULT_PLAN_SPEC, seed=7)
        b = generate_plan(DEFAULT_PLAN_SPEC, seed=7)
        self.assertEqual([(e.type, e.service, e.var) for e in a], [(e.type, e.service, e.var) for e in b])

    def test_different_seed_likely_different_order(self):
        a = generate_plan(DEFAULT_PLAN_SPEC, seed=1)
        b = generate_plan(DEFAULT_PLAN_SPEC, seed=2)
        self.assertNotEqual([(e.type, e.service) for e in a], [(e.type, e.service) for e in b])

    def test_case_ids_sequential_by_execution_order(self):
        entries = generate_plan(DEFAULT_PLAN_SPEC, seed=5)
        ids = [e.case_id for e in entries]
        self.assertEqual(ids, [f"case-{2001 + i}" for i in range(len(entries))])

    def test_dev_run_prefix(self):
        entries = generate_plan(DEFAULT_PLAN_SPEC, seed=5, id_prefix="case-dev", id_start=1001)
        self.assertEqual(entries[0].case_id, "case-dev1001")

    def test_rejects_memory_currencyservice(self):
        with self.assertRaises(InvalidPlanSpec):
            validate_combo("memory", "currencyservice")

    def test_rejects_crashloop_currencyservice(self):
        with self.assertRaises(InvalidPlanSpec):
            validate_combo("crashloop", "currencyservice")

    def test_rejects_oom_other_service(self):
        with self.assertRaises(InvalidPlanSpec):
            validate_combo("oom", "checkoutservice")

    def test_crashloop_var_chosen_from_allowed_set(self):
        entries = generate_plan(DEFAULT_PLAN_SPEC, seed=9)
        from ejecutor.plan import CRASHLOOP_VARS

        for e in entries:
            if e.type == "crashloop":
                self.assertIn(e.var, CRASHLOOP_VARS[e.service])
            else:
                self.assertIsNone(e.var)

    def test_crashloop_var_reproducible_with_seed(self):
        a = generate_plan(DEFAULT_PLAN_SPEC, seed=123)
        b = generate_plan(DEFAULT_PLAN_SPEC, seed=123)
        vars_a = [e.var for e in a if e.type == "crashloop"]
        vars_b = [e.var for e in b if e.type == "crashloop"]
        self.assertEqual(vars_a, vars_b)


if __name__ == "__main__":
    unittest.main()
