"""Pruebas de funciones con copias sinteticas y HTTP falso, sin ejecutar main."""
import json
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import Mock, patch

from scripts.recuperar_logs_propios_v2 import (
    dumps, fingerprint, historical_selector, plan_case, read_json, recover_case,
    verify_hashes)
from rca_exporter.timeutil import parse_utc, to_ns

ROOT = Path(__file__).resolve().parents[1]


class HistoricalHttp:
    def __init__(self, rows=None):
        self.calls = []
        inject = to_ns(parse_utc("2030-01-01T00:05:00Z"))
        self.rows = rows if rows is not None else [
            (inject - 1, "frontend-oldrs-abcde", "info", "PRE message"),
            (inject, "frontend-newrs-fghij", "info", "POST message"),
            (inject + 1, "frontend-newrs-fghij", "info", "é" * 100)]

    def get_json(self, url, params):
        self.calls.append(params.copy())
        start, end = int(params["start"]), int(params["end"])
        query = params["query"]
        pattern = json.loads(query.split("pod=~", 1)[1][:-1]) if "pod=~" in query else None
        rows = [row for row in sorted(self.rows) if start <= row[0] < end
                and (pattern is None or re.fullmatch(pattern, row[1]))][:int(params["limit"])]
        streams = {}
        for ts, pod, level, line in rows:
            streams.setdefault((pod, level), []).append([str(ts), line])
        result = [{"stream": {"namespace": "online-boutique", "pod": pod,
                              "container": "server", "detected_level": level}, "values": values}
                  for (pod, level), values in streams.items()]
        return {"status": "success", "data": {"resultType": "streams", "result": result}}


class RecoveryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.source = root / "v2" / "case-2099"
        self.destination = root / "v3" / self.source.name
        self.source.mkdir(parents=True)
        self.pods = [
            {"service": "frontend", "pod": "frontend-oldrs-abcde", "most_recent": False,
             "containers": [{"name": "server"}]},
            {"service": "frontend", "pod": "frontend-newrs-fghij", "most_recent": True,
             "containers": [{"name": "server"}]},
            {"service": "quiet", "pod": "other-name", "containers": [{"name": "app"}]},
            {"service": "excluded", "pod": "excluded-pod", "containers": [{"name": "server"}]}]
        times = {"start": "2030-01-01T00:04:29.500000Z", "t_inject": "2030-01-01T00:05:00Z",
                 "end": "2030-01-01T00:05:31.250000Z", "pre_seconds": 30, "post_seconds": 30}
        files = {"logs.jsonl": b"", "metrics.json": dumps({"window": times, "services": {"keep": 42},
                    "log_volume": {s: {p: {"lines": 0, "exacto": True} for p in ("PRE", "POST")}
                                   for s in ("frontend", "quiet")}}),
                 "k8s_state.json": dumps({"pods": self.pods}),
                 "missing_signals.json": dumps({"case_id": self.source.name, "window": times,
                    "missing": [{"source": "loki", "signal": "logs", "reason": "missing", "service": "frontend"},
                                {"source": "jaeger", "signal": "traces", "reason": "unavailable", "service": "quiet"}],
                    "summary": {}, "caveats": [{"source": "kubectl", "signal": "pods", "note": "snapshot"}]}),
                 "untouched.txt": b"keep unchanged\n"}
        for name, data in files.items():
            (self.source / name).write_bytes(data)
        manifest = {"case_id": self.source.name, "times": times, "exporter": {"version": "0.3.0"},
                    "parameters": {"candidates_effective": ["frontend", "quiet"], "always_excluded": ["excluded"],
                                   "loki_page_size": 1, "loki_max_lines_per_service": 10, "loki_max_line_bytes": 40},
                    "files": {name: fingerprint(data) for name, data in files.items()},
                    "truncation": {"jaeger": {"quiet": {"truncated": True}}}, "hash_algorithm": "sha256"}
        (self.source / "manifest.json").write_bytes(dumps(manifest))
        self.before = self.snapshot(self.source)

    def snapshot(self, root):
        return {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()}

    def plan(self):
        plan = plan_case(self.source, self.destination)
        plan["loki_url"] = "http://synthetic.invalid"
        return plan

    def test_copy_recovery_hashes_provenance_and_source_immutable(self):
        plan = self.plan()
        http = HistoricalHttp()
        result = recover_case(plan, http, emit=Mock())
        self.assertTrue(result["todos_hashes_ok"])
        self.assertEqual(result["servicios"]["frontend"]["PRE"], 1)
        self.assertEqual(result["servicios"]["frontend"]["POST"], 2)
        self.assertTrue(result["servicios"]["quiet"]["sin_streams"])
        self.assertEqual(result["servicios"]["frontend"]["lines_cut_to_max_bytes"], 1)
        self.assertEqual(self.before, self.snapshot(self.source))
        self.assertEqual((self.destination / "untouched.txt").read_bytes(), b"keep unchanged\n")
        self.assertEqual(http.calls[0]["start"], str(to_ns(parse_utc(plan["manifest"]["times"]["start"]))))
        self.assertEqual(http.calls[0]["end"], str(to_ns(parse_utc(plan["manifest"]["times"]["end"])) + 1))
        manifest = read_json(self.destination / "manifest.json")
        self.assertTrue(all(verify_hashes(self.destination, manifest).values()))
        provenance = manifest.pop("logs_recuperados")
        self.assertEqual(provenance["exporter_version"], "0.3.1")
        self.assertEqual(provenance["selectores"], plan["selectors"])
        self.assertEqual(provenance["hashes"]["manifest.json"]["nuevo"], fingerprint(dumps(manifest)))
        for name, versions in provenance["hashes"].items():
            self.assertEqual(versions["anterior"], fingerprint(self.before[name]))
            if name != "manifest.json":
                self.assertEqual(versions["nuevo"], fingerprint((self.destination / name).read_bytes()))
        metrics = read_json(self.destination / "metrics.json")
        self.assertEqual(metrics["services"], {"keep": 42})
        self.assertEqual(metrics["log_volume"]["quiet"]["PRE"], {"lines": 0, "exacto": False})
        missing = read_json(self.destination / "missing_signals.json")
        self.assertEqual(missing["summary"], {"jaeger": {"unavailable": 1}, "loki": {"missing": 1}})
        self.assertEqual(missing["missing"][-1]["service"], "quiet")

    def test_dry_run_no_writes_and_no_http(self):
        plan = self.plan()
        before = self.snapshot(Path(self.tmp.name))
        http, emit = Mock(), Mock()
        recover_case(plan, http, dry_run=True, emit=emit)
        self.assertEqual(before, self.snapshot(Path(self.tmp.name)))
        self.assertFalse(self.destination.exists())
        http.get_json.assert_not_called()
        self.assertTrue(json.loads(emit.call_args.args[0])["dry_run"])

    def test_existing_destination_refused_even_in_dry_run(self):
        plan = self.plan()
        self.destination.mkdir(parents=True)
        for dry in (True, False):
            with self.assertRaises(FileExistsError):
                recover_case(plan, Mock(), dry_run=dry)
        with self.assertRaises(FileExistsError):
            self.plan()
        self.assertEqual(self.before, self.snapshot(self.source))

    def test_selector_uses_all_discovered_pods_with_exact_service_and_re2_escape(self):
        pods = ["odd.web-oldrs-abcde", "odd.web-newrs-fghij", "oddXweb-oldrs-abcde",
                "odd.web-extra-oldrs-abcde", "odd.web-oldrs-abcde-extra"]
        query = historical_selector("odd.web", pods, "ns")
        pattern = json.loads(query.split("pod=~", 1)[1][:-1])
        self.assertTrue(re.fullmatch(pattern, pods[0]))
        self.assertTrue(re.fullmatch(pattern, pods[1]))
        for pod in pods[2:]:
            self.assertFalse(re.fullmatch(pattern, pod))
        self.assertFalse(re.fullmatch(pattern, "excluded-pod"))
        self.assertIn('container="server"', query)
        self.assertNotIn(r"\-", pattern)
        self.assertIn('pod=~"^$"', historical_selector("unknown", pods, "ns"))

    def test_corrupt_original_hash_prevents_copy(self):
        (self.source / "untouched.txt").write_bytes(b"corrupt")
        with self.assertRaises(ValueError):
            self.plan()
        self.assertFalse(self.destination.exists())

    def test_truncation_and_hash_validation_detect_tampering(self):
        manifest = read_json(self.source / "manifest.json")
        manifest["parameters"]["loki_max_lines_per_service"] = 1
        (self.source / "manifest.json").write_bytes(dumps(manifest))
        with self.assertRaisesRegex(ValueError, "Conteo Loki independiente distinto"):
            recover_case(self.plan(), HistoricalHttp(), emit=Mock())
        manifest = read_json(self.destination / "manifest.json")
        self.assertTrue(manifest["truncation"]["loki"]["frontend"]["truncated"])
        (self.destination / "untouched.txt").write_bytes(b"tampered")
        self.assertFalse(verify_hashes(self.destination, manifest)["untouched.txt"])

    def replacement_fixture(self):
        """Snapshot solo POST; stream PRE ausente, con dos detected_level."""
        old, new = "sampleapi-68c965b747-gwhdp", "sampleapi-d5f8cd695-lwnsl"
        state = {"pods": [{"pod": new, "service": "sampleapi",
                          "created": "2030-01-01T00:05:00Z", "most_recent": True,
                          "owner": ["ReplicaSet/sampleapi-d5f8cd695"],
                          "containers": [{"name": "server"}]}]}
        (self.source / "k8s_state.json").write_bytes(dumps(state))
        manifest = read_json(self.source / "manifest.json")
        manifest["times"].update(start="2030-01-01T00:00:00Z", end="2030-01-01T00:10:00Z",
                                 pre_seconds=300, post_seconds=300)
        manifest["parameters"].update(candidates_effective=["sampleapi", "sampleapi-extra"],
                                       loki_page_size=1000, loki_max_lines_per_service=5000)
        manifest["files"]["k8s_state.json"] = fingerprint(dumps(state))
        (self.source / "manifest.json").write_bytes(dumps(manifest))
        inject = to_ns(parse_utc(manifest["times"]["t_inject"]))
        rows = [(inject - 3000 + i, old, "info", f"PRE {i}") for i in range(2307)]
        rows += [(inject - 1, old, "unknown", "PRE unknown")]
        rows += [(inject + i, new, "info", f"POST {i}") for i in range(6)]
        return old, new, rows

    def test_replaced_pod_absent_from_snapshot_recovers_all_three_streams(self):
        old, new, rows = self.replacement_fixture()
        inject = to_ns(parse_utc("2030-01-01T00:05:00Z"))
        # Mismo timestamp: conservar niveles distintos y deduplicar solo exactos.
        rows += [(inject, "sampleapi-extra-rs123-abcde", "info", "other service"),
                 (inject, "sampleapi-extra-rs123-abcde", "info", "other service"),
                 (inject, "sampleapi-extra-rs123-abcde", "unknown", "other service")]
        http, plan = HistoricalHttp(rows), self.plan()
        result = recover_case(plan, http, emit=Mock())
        self.assertEqual(result["servicios"]["sampleapi"]["PRE"], 2308)
        self.assertEqual(result["servicios"]["sampleapi"]["POST"], 6)
        self.assertEqual(result["servicios"]["sampleapi-extra"]["POST"], 2)
        query = read_json(self.destination / "manifest.json")["logs_recuperados"]["selectores"]["sampleapi"]
        self.assertIn(old, query)
        self.assertIn(new, query)
        broad = [call for call in http.calls if "pod=" not in call["query"]]
        self.assertGreaterEqual(sum(call["start"] == http.calls[0]["start"] for call in broad), 2)
        self.assertTrue(all('container="server"' in c["query"] for c in http.calls))

    def test_independent_validation_detects_defective_selector(self):
        old, new, rows = self.replacement_fixture()
        original = historical_selector

        def defective(service, pods, namespace):
            return original(service, [p for p in pods if p != old], namespace)

        with patch("scripts.recuperar_logs_propios_v2.historical_selector", side_effect=defective):
            with self.assertRaisesRegex(ValueError, "sampleapi PRE: export=0, Loki=2308"):
                recover_case(self.plan(), HistoricalHttp(rows), emit=Mock())
        self.assertNotIn(old, read_json(self.destination / "manifest.json")["logs_recuperados"]["selectores"]["sampleapi"])

    def test_discovery_and_validation_use_exact_inclusive_window(self):
        plan = self.plan()
        start = to_ns(plan["window"].start)
        end = to_ns(plan["window"].end)
        inject = to_ns(plan["window"].t_inject)
        rows = [(start - 1, "frontend-before-abcde", "info", "outside"),
                (start, "frontend-start-abcde", "info", "start"),
                (inject - 1, "frontend-start-abcde", "info", "PRE boundary"),
                (inject, "frontend-endrs-fghij", "info", "POST boundary"),
                (end, "frontend-endrs-fghij", "info", "end"),
                (end + 1, "frontend-after-fghij", "info", "outside")]
        result = recover_case(plan, HistoricalHttp(rows), emit=Mock())
        self.assertEqual(result["servicios"]["frontend"]["PRE"], 2)
        self.assertEqual(result["servicios"]["frontend"]["POST"], 2)
        self.assertNotIn("before", plan["selectors"]["frontend"])
        self.assertNotIn("after", plan["selectors"]["frontend"])
