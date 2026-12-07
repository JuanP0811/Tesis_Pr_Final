import json
import unittest
import urllib.parse
from unittest.mock import Mock

from ejecutor.monitoring import Prometheus


class TestPrometheusRange(unittest.TestCase):
    def prometheus(self, rows, *, status="success", result_type="matrix"):
        http = Mock()
        http.get.return_value = json.dumps({
            "status": status, "data": {"resultType": result_type, "result": rows}})
        return Prometheus("http://prometheus.invalid/", http=http), http

    def test_range_query_uses_same_sum_as_instantaneous_and_sorts(self):
        for metric in ("cpu", "mem"):
            with self.subTest(metric=metric):
                prom, http = self.prometheus([{"values": [[30, "12"], [15, "10"]]}])
                self.assertEqual(prom.service_metric_range("checkoutservice", metric, 1, 31, 15),
                                 [(15.0, 10.0), (30.0, 12.0)])
                parsed = urllib.parse.urlparse(http.get.call_args.args[0])
                params = urllib.parse.parse_qs(parsed.query)
                self.assertEqual(parsed.path, "/api/v1/query_range")
                self.assertEqual(params["start"], ["1.000"])
                self.assertEqual(params["end"], ["31.000"])
                self.assertEqual(params["step"], ["15"])
                http.get.return_value = json.dumps({"status": "success", "data": {
                    "resultType": "vector", "result": [{"metric": {}, "value": [31, "12"]}]}})
                self.assertEqual(prom.service_metric("checkoutservice", metric), 12)
                instant = urllib.parse.parse_qs(urllib.parse.urlparse(http.get.call_args.args[0]).query)
                self.assertEqual(params["query"], instant["query"])

    def test_invalid_matrix_responses_are_rejected(self):
        for status, result_type, rows in (("error", "matrix", []),
                                          ("success", "vector", []),
                                          ("success", "matrix", {})):
            with self.subTest(status=status, result_type=result_type, rows=rows):
                prom, _ = self.prometheus(rows, status=status, result_type=result_type)
                with self.assertRaisesRegex(RuntimeError, "respuesta invalida"):
                    prom.service_metric_range("checkoutservice", "cpu", 0, 300, 15)

    def test_zero_or_multiple_series_are_rejected(self):
        for rows in ([], [{"values": []}, {"values": []}]):
            with self.subTest(rows=rows):
                prom, _ = self.prometheus(rows)
                with self.assertRaisesRegex(RuntimeError, "ambigua"):
                    prom.service_metric_range("checkoutservice", "cpu", 0, 300, 15)

    def test_nonfinite_or_negative_samples_are_rejected(self):
        for value in ("NaN", "Inf", "-Inf", "-1"):
            with self.subTest(value=value):
                prom, _ = self.prometheus([{"values": [[15, value]]}])
                with self.assertRaises(ValueError):
                    prom.service_metric_range("checkoutservice", "cpu", 0, 300, 15)

    def test_allowlist_is_checked_before_http(self):
        prom, http = self.prometheus([])
        for service, metric in (("unknown", "cpu"), ("checkoutservice", "latency")):
            with self.subTest(service=service, metric=metric):
                with self.assertRaises(ValueError):
                    prom.service_metric_range(service, metric, 0, 300, 15)
        http.get.assert_not_called()


if __name__ == "__main__":
    unittest.main()
