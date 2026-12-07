"""Protecciones y medidas verificadas con backends sinteticos."""

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from rca_exporter.cli import build_parser, config_from_args
from rca_exporter.exporter import Config, run_export, validate_config
from rca_exporter.http import HttpError
from rca_exporter.jaeger import JaegerApiError, JaegerCollector
from rca_exporter.kube import ReadOnlyKubectl
from rca_exporter.loki import LokiCollector
from rca_exporter.prometheus import PrometheusCollector
from rca_exporter.synthetic import SyntheticHttp, SyntheticKubectlRunner
from rca_exporter.timeutil import parse_utc

ROOT = Path(__file__).resolve().parents[1]
NOW = parse_utc("2030-01-01T01:00:00Z")


class MemoryHttp(SyntheticHttp):
    def __init__(self, memory="60", limit="100", unavailable=False):
        super().__init__()
        self.memory, self.limit, self.unavailable = memory, limit, unavailable

    def _prom_instant(self, p):
        if 'namespace="monitoring"' in p["query"]:
            if self.unavailable:
                raise HttpError("synthetic unavailable", 503)
            v = self.limit if "resource_limits" in p["query"] else self.memory
            rows = [] if v is None else [{"metric": {"pod": "jaeger"}, "value": [float(p["time"]), v]}]
            return {"status": "success", "data": {"resultType": "vector", "result": rows}}
        return super()._prom_instant(p)


class ChangingRunner(SyntheticKubectlRunner):
    def __init__(self, change="restart"):
        super().__init__()
        self.snapshots = 0
        self.change = change

    def __call__(self, cmd, **kwargs):
        result = super().__call__(cmd, **kwargs)
        if "monitoring" in cmd:
            self.snapshots += 1
            body = json.loads(result.stdout)
            pod = body["items"][0]
            pod["metadata"]["uid"] = "new" if self.snapshots > 1 and self.change == "uid" else "old"
            cs = pod["status"]["containerStatuses"][0]
            if self.snapshots > 1:
                if self.change == "restart":
                    cs["restartCount"] = 1
                elif self.change == "termination":
                    cs["lastState"] = {"terminated": {"reason": "Completed", "exitCode": 0}}
                elif self.change == "error":
                    result.returncode, result.stderr = 1, "synthetic unavailable"
            result.stdout = json.dumps(body)
        return result


class ExportGuardsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        topo = self.root / "topo.txt"
        topo.write_text("svcalpha -> svcbeta:80\n", encoding="utf-8")
        self.cfg = Config(case_id="case-test", t_inject=parse_utc("2030-01-01T00:10:00Z"),
                          pre_seconds=30, post_seconds=30, topology_file=str(topo),
                          output_dir=str(self.root / "out"), other_injections=[], dry_run=True)

    def export(self, http=None, runner=None):
        self.http = http or MemoryHttp()
        self.kube = ReadOnlyKubectl(namespace="online-boutique", runner=runner or SyntheticKubectlRunner())
        self.manifest = run_export(self.cfg, self.http, self.kube, now_fn=lambda: NOW)
        case = Path(self.manifest["output_path"])
        return {name: json.loads((case / (name + ".json")).read_text(encoding="utf-8"))
                for name in ("metrics", "traces_agg", "missing_signals")}

    def test_guard_blocks_all_jaeger_http_including_probe(self):
        docs = self.export(MemoryHttp("71"))
        self.assertFalse(any("/api/services" in u or "/api/traces" in u for u in self.http.urls))
        reason = next(m for m in docs["missing_signals"]["missing"] if m["reason"] == "jaeger_memory_guard")
        self.assertEqual(reason["detail"]["pods"][0]["ratio"], .71)
        self.assertFalse(docs["traces_agg"]["available"])
        self.assertTrue(all(s["status"] == "unavailable" for s in docs["traces_agg"]["service_trace_status"].values()))

    def test_threshold_equality_allows_collection_and_snapshots(self):
        docs = self.export(MemoryHttp("70"))
        self.assertTrue(docs["traces_agg"]["reliable"])
        self.assertTrue(any("/api/traces" in u for u in self.http.urls))
        calls = [c for c in self.kube.calls if "monitoring" in c]
        self.assertEqual(len(calls), 2)
        self.assertTrue(all(c[1] == "get" for c in calls))
        state = self.manifest["jaeger_state"]
        self.assertFalse(state["restarted_during_export"])
        self.assertIn("last_terminated", state["before"]["pods"][0]["containers"][0])

    def test_unknown_memory_uses_defaults_and_reports_measurement(self):
        self.cfg.jaeger_chunk_seconds, self.cfg.jaeger_limit_per_chunk = 60, 1000
        docs = self.export(MemoryHttp(unavailable=True))
        self.assertIn("jaeger_memory_unknown", [m["reason"] for m in docs["missing_signals"]["missing"]])
        self.assertTrue(any("/api/traces" in u for u in self.http.urls))
        self.assertEqual(self.manifest["limits"]["jaeger_chunk_seconds"], 30)
        self.assertEqual(self.manifest["limits"]["jaeger_limit_per_chunk"], 300)

    def test_invalid_or_missing_memory_is_unknown(self):
        for mem, limit in ((None, "100"), ("60", None), ("NaN", "100"), ("60", "0"), ("-1", "100")):
            with self.subTest(memory=mem, limit=limit):
                result = PrometheusCollector(MemoryHttp(mem, limit), "http://x", "ns").jaeger_memory(NOW.timestamp(), .7)
                self.assertTrue(result["unknown"])
                self.assertFalse(result["blocked"])
                self.assertIn("[5m]", result["queries"]["memory_max_bytes"])

    def test_restart_count_change_marks_partial_unreliable(self):
        docs = self.export(runner=ChangingRunner())
        self.assertTrue(self.manifest["jaeger_state"]["restarted_during_export"])
        self.assertTrue(docs["traces_agg"]["partial"])
        self.assertFalse(docs["traces_agg"]["reliable"])
        self.assertIn("jaeger_restarted_during_export", [m["reason"] for m in docs["missing_signals"]["missing"]])

    def test_last_termination_change_is_detected(self):
        self.export(runner=ChangingRunner("termination"))
        self.assertTrue(self.manifest["jaeger_state"]["restarted_during_export"])

    def test_pod_replacement_is_detected(self):
        self.export(runner=ChangingRunner("uid"))
        self.assertTrue(self.manifest["jaeger_state"]["restarted_during_export"])

    def test_snapshot_failure_does_not_claim_reliability(self):
        docs = self.export(runner=ChangingRunner("error"))
        self.assertIsNone(self.manifest["jaeger_state"]["restarted_during_export"])
        self.assertFalse(docs["traces_agg"]["reliable"])

    def test_probe_failure_with_restart_still_writes_manifest(self):
        with patch.object(JaegerCollector, "probe_api", side_effect=JaegerApiError("synthetic unavailable")):
            docs = self.export(runner=ChangingRunner())
        self.assertTrue(docs["traces_agg"]["partial"])
        self.assertFalse(docs["traces_agg"]["available"])

    def test_fetch_failure_preserves_after_snapshot_and_partial_flag(self):
        with patch.object(JaegerCollector, "fetch_traces", side_effect=JaegerApiError("synthetic unavailable")):
            docs = self.export()
        self.assertTrue(docs["traces_agg"]["partial"])
        self.assertFalse(docs["traces_agg"]["reliable"])
        self.assertIn("after", self.manifest["jaeger_state"])

    def test_measured_zero_is_volume_not_missing_signal(self):
        def empty(*args):
            return [], {"pre_lines": 0, "post_lines": 0, "truncated": False, "lines": 0,
                        "lines_cut_to_max_bytes": 0, "streams": 1, "missing": False}
        with patch.object(LokiCollector, "collect_service", side_effect=empty):
            docs = self.export()
        self.assertTrue(docs["metrics"]["log_volume"])
        for phases in docs["metrics"]["log_volume"].values():
            self.assertEqual(phases, {ph: {"lines": 0, "exacto": True} for ph in ("PRE", "POST")})
        self.assertFalse(any(m["source"] == "loki" for m in docs["missing_signals"]["missing"]))

    def test_volume_counts_match_exported_lines_and_truncation(self):
        self.cfg.loki_max_lines_per_service = 2
        docs = self.export()
        rows = [json.loads(line) for line in (Path(self.manifest["output_path"]) / "logs.jsonl").read_text(encoding="utf-8").splitlines()]
        for svc, phases in docs["metrics"]["log_volume"].items():
            for phase, measure in phases.items():
                self.assertEqual(measure["lines"], sum(r["service"] == svc and r["phase"] == phase for r in rows))
                self.assertFalse(measure["exacto"])

    def test_loki_failure_does_not_invent_zero(self):
        with patch.object(LokiCollector, "collect_service", side_effect=HttpError("synthetic unavailable", 503)):
            docs = self.export()
        self.assertEqual(docs["metrics"]["log_volume"], {})
        self.assertTrue(any(m["source"] == "loki" and m["reason"] == "query_error" for m in docs["missing_signals"]["missing"]))

    def test_no_streams_are_missing_not_exact_zero(self):
        http = MemoryHttp()
        original = http.get_json
        def get(url, params=None, timeout_s=None):
            if url.endswith("/query_range") and "/loki/" in url:
                return {"status": "success", "data": {"resultType": "streams", "result": []}}
            return original(url, params, timeout_s)
        http.get_json = get
        docs = self.export(http)
        missing = [m for m in docs["missing_signals"]["missing"] if m["source"] == "loki"]
        self.assertTrue(missing)
        self.assertTrue(all(m["reason"] == "missing" and m["signal"] == "logs" for m in missing))
        self.assertEqual(docs["missing_signals"]["summary"]["loki"]["missing"], len(missing))
        for phases in docs["metrics"]["log_volume"].values():
            self.assertEqual(phases, {ph: {"lines": 0, "exacto": False} for ph in ("PRE", "POST")})

    def test_stream_in_post_keeps_pre_exact_zero(self):
        http = MemoryHttp()
        original = http.get_json
        from rca_exporter.timeutil import to_ns
        def get(url, params=None, timeout_s=None):
            if url.endswith("/query_range") and "/loki/" in url:
                return {"status": "success", "data": {"resultType": "streams", "result": [
                    {"stream": {"pod": "p", "container": "server"},
                     "values": [[str(to_ns(self.cfg.t_inject)), "message"]]}]}}
            return original(url, params, timeout_s)
        http.get_json = get
        docs = self.export(http)
        for phases in docs["metrics"]["log_volume"].values():
            self.assertEqual(phases["PRE"], {"lines": 0, "exacto": True})
            self.assertEqual(phases["POST"], {"lines": 1, "exacto": True})
        self.assertFalse(any(m["source"] == "loki" for m in docs["missing_signals"]["missing"]))

    def test_cli_guard_and_invalid_values(self):
        args = build_parser().parse_args(["--case-id", "case-test", "--t-inject", "2030-01-01T00:00:00Z",
                                          "--topology-file", "t.txt", "--jaeger-memory-guard", "0.6"])
        self.assertEqual(config_from_args(args).jaeger_memory_guard, .6)
        for value in (0, -1, 1.1, float("nan"), float("inf")):
            self.cfg.jaeger_memory_guard = value
            with self.assertRaises(ValueError):
                validate_config(self.cfg)
