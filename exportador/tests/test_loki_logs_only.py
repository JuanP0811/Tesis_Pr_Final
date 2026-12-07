"""Pipeline solo logs con HTTP falso; nunca consulta endpoints reales."""
import unittest

from rca_exporter.loki import LokiCollector, log_volume
from rca_exporter.timeutil import Window, parse_utc, to_ns


class FakeHttp:
    def __init__(self, rows, streams=True):
        self.rows, self.streams, self.calls = rows, streams, []

    def get_json(self, url, params):
        self.calls.append(params.copy())
        values = [[str(ts), line] for ts, line in self.rows
                  if int(params["start"]) <= ts < int(params["end"])][:int(params["limit"])]
        result = [{"stream": {"pod": "p", "container": "server", "scenario_id": "private"},
                   "values": values}] if self.streams else []
        return {"status": "success", "data": {"resultType": "streams", "result": result}}


class LogsOnlyTest(unittest.TestCase):
    def setUp(self):
        self.w = Window(parse_utc("2030-01-01T00:05:00Z"), 30, 30)

    def test_arbitrary_selector_and_normal_share_pipeline(self):
        ts = to_ns(self.w.t_inject)
        rows = [(ts - 1, 'scenario_id="private" hello'), (ts, "é" * 20)]
        http = FakeHttp(rows)
        collector = LokiCollector(http, "http://fake", "ns", page_size=1, max_line_bytes=32)
        custom, stats = collector.collect_selector('{pod=~"p|q",container="server"}', self.w, "svc")
        normal, _ = collector.collect_service("svc", self.w)
        self.assertEqual(custom, normal)
        self.assertEqual([r["phase"] for r in custom], ["PRE", "POST"])
        self.assertIn("[redacted]", custom[0]["line"])
        self.assertNotIn("private", str(custom))
        self.assertTrue(custom[1]["line_truncated"])
        self.assertEqual(stats["lines_cut_to_max_bytes"], 1)
        self.assertEqual(stats["query"], '{pod=~"p|q",container="server"}')
        self.assertEqual(http.calls[0]["start"], str(to_ns(self.w.start)))
        self.assertEqual(http.calls[0]["end"], str(to_ns(self.w.end) + 1))

    def test_many_equal_timestamps_and_duplicates_never_skip(self):
        ts = to_ns(self.w.t_inject)
        rows = [(ts, str(i)) for i in range(12)]
        rows.insert(1, rows[0])
        out, stats = LokiCollector(FakeHttp(rows), "http://fake", "ns", page_size=3).collect_service("svc", self.w)
        self.assertEqual({r["line"] for r in out}, {str(i) for i in range(12)})
        self.assertEqual(len(out), 12)
        self.assertFalse(stats["truncated"])

    def test_empty_stream_is_not_missing(self):
        out, stats = LokiCollector(FakeHttp([]), "http://fake", "ns").collect_service("svc", self.w)
        self.assertEqual(out, [])
        self.assertEqual(stats["streams"], 1)
        self.assertFalse(stats["missing"])
        self.assertTrue(log_volume(stats)["PRE"]["exacto"])
