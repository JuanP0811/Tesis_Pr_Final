import datetime
import unittest

from ejecutor.tinject import t_inject_from_replicaset_list, t_inject_from_stresschaos


class TestTInject(unittest.TestCase):
    def test_replicaset_picks_newest_after_command(self):
        after = datetime.datetime(2030, 1, 1, 0, 0, 0, tzinfo=datetime.timezone.utc)
        rs_list = {
            "items": [
                {"metadata": {"creationTimestamp": "2029-12-31T23:59:00Z"}},  # anterior: ignorado
                {"metadata": {"creationTimestamp": "2030-01-01T00:00:05Z"}},
                {"metadata": {"creationTimestamp": "2030-01-01T00:00:10Z"}},  # el mas reciente
            ]
        }
        t_inject, source = t_inject_from_replicaset_list(rs_list, after)
        self.assertEqual(t_inject, "2030-01-01T00:00:10Z")
        self.assertEqual(source, "replicaset_creationTimestamp")

    def test_replicaset_raises_if_none_after(self):
        after = datetime.datetime(2030, 1, 1, 0, 0, 0, tzinfo=datetime.timezone.utc)
        rs_list = {"items": [{"metadata": {"creationTimestamp": "2029-01-01T00:00:00Z"}}]}
        with self.assertRaises(ValueError):
            t_inject_from_replicaset_list(rs_list, after)

    def test_stresschaos_creation_timestamp(self):
        sc = {"metadata": {"creationTimestamp": "2030-02-02T10:00:00Z"}}
        t_inject, source = t_inject_from_stresschaos(sc)
        self.assertEqual(t_inject, "2030-02-02T10:00:00Z")
        self.assertEqual(source, "stresschaos_creationTimestamp")


if __name__ == "__main__":
    unittest.main()
