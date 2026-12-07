import os
import tempfile
import unittest

from ejecutor.state import CampaignState


class TestState(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="state_test_")
        self.path = os.path.join(self.tmp, "sub", "estado_campana.json")

    def test_new_state_defaults(self):
        st = CampaignState.load_or_new(self.path)
        self.assertEqual(st.completed_case_ids, [])
        self.assertIsNone(st.case_in_progress)

    def test_persist_and_reload(self):
        st = CampaignState.load_or_new(self.path)
        st.begin_case("case-2001", "inyectando")
        st2 = CampaignState.load_or_new(self.path)
        self.assertEqual(st2.case_in_progress, "case-2001")
        self.assertEqual(st2.phase, "inyectando")

    def test_finish_case_records_completion_and_other_injection_time(self):
        st = CampaignState.load_or_new(self.path)
        st.begin_case("case-2001", "inyectando")
        st.finish_case("case-2001", "2030-01-01T00:00:00Z", export_ok=True)
        st2 = CampaignState.load_or_new(self.path)
        self.assertIn("case-2001", st2.completed_case_ids)
        self.assertIn("case-2001", st2.export_completed_for)
        self.assertIn("2030-01-01T00:00:00Z", st2.other_injection_times)
        self.assertIsNone(st2.case_in_progress)

    def test_finish_case_export_fallido_not_in_export_completed(self):
        st = CampaignState.load_or_new(self.path)
        st.finish_case("case-2002", "2030-01-01T01:00:00Z", export_ok=False)
        st2 = CampaignState.load_or_new(self.path)
        self.assertIn("case-2002", st2.completed_case_ids)
        self.assertNotIn("case-2002", st2.export_completed_for)


if __name__ == "__main__":
    unittest.main()
