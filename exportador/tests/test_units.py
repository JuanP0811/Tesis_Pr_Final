"""Pruebas unitarias de ventana, topologia, eventos, Loki y agregacion de trazas.
Todos los datos son sinteticos y neutros."""

import json
import os
from pathlib import Path
import tempfile
import unittest
from datetime import timedelta

from rca_exporter.constants import UNDEPLOYED_EDGE_STATUS
from rca_exporter.identity import pod_matches, service_of_pod, validate_service_name
from rca_exporter.jaeger import ENTRY, aggregate, percentile, service_status
from rca_exporter.k8s import group_events
from rca_exporter.loki import LokiCollector
from rca_exporter.timeutil import Window, iso, parse_utc, to_ns
from rca_exporter.topology import build_graph, load_topology, parse_topology
from rca_exporter.window_check import WindowCleanlinessUnknown, evaluate

T0 = parse_utc("2030-01-01T00:10:00Z")
W = Window(T0, 120, 240)


class TestTime(unittest.TestCase):
    def test_parse_requires_timezone(self):
        with self.assertRaises(ValueError):
            parse_utc("2030-01-01T00:00:00")

    def test_ns_exact(self):
        self.assertEqual(to_ns(parse_utc("1970-01-01T00:00:01.000001Z")), 1_000_001_000)

    def test_phases(self):
        self.assertEqual(W.phase_of_epoch(T0.timestamp() - 1), "PRE")
        self.assertEqual(W.phase_of_epoch(T0.timestamp()), "POST")
        self.assertIsNone(W.phase_of_epoch(T0.timestamp() + 241))


class TestWindowCleanliness(unittest.TestCase):
    def test_fails_without_other_injections(self):
        with self.assertRaises(WindowCleanlinessUnknown):
            evaluate(W, None, allow_unknown=False)

    def test_allow_unknown_is_false_not_true(self):
        r = evaluate(W, None, allow_unknown=True)
        self.assertIs(r["ventana_limpia"], False)
        self.assertEqual(r["estado"], "no_comprobada")

    def test_clean_when_separation_exceeds_pre_plus_post(self):
        r = evaluate(W, [T0 + timedelta(seconds=361), T0 - timedelta(seconds=1000)], allow_unknown=False)
        self.assertIs(r["ventana_limpia"], True)

    def test_overlap_when_too_close(self):
        r = evaluate(W, [T0 + timedelta(seconds=360)], allow_unknown=False)  # igual a PRE+POST: no supera
        self.assertIs(r["ventana_limpia"], False)
        r = evaluate(W, [T0 - timedelta(seconds=100)], allow_unknown=False)
        self.assertIs(r["ventana_limpia"], False)

    def test_empty_list_is_clean_and_self_ignored(self):
        self.assertIs(evaluate(W, [], allow_unknown=False)["ventana_limpia"], True)
        r = evaluate(W, [T0], allow_unknown=False)
        self.assertIs(r["ventana_limpia"], True)
        self.assertTrue(r["otras_inyecciones"][0]["ignorada"])


class TestIdentity(unittest.TestCase):
    def test_pod_regex(self):
        self.assertTrue(pod_matches("frontend", "frontend-6d5f7c9b8a-abcde"))
        self.assertFalse(pod_matches("frontend", "frontend-external"))
        self.assertFalse(pod_matches("cartservice", "redis-cart-5c7d8e9f0a-fghij"))
        self.assertEqual(service_of_pod("emailservice-7a8b9c0d1e-klmno", ["emailservice", "frontend"]), "emailservice")

    def test_service_names_validated(self):
        with self.assertRaises(ValueError):
            validate_service_name('x"}or{')


class TestTopology(unittest.TestCase):
    TEXT = "a -> b:1\nfrontend -> shoppingassistantservice:80\n# comentario\n\nb -> c\n"

    def test_undeployed_edge_marked_and_excluded(self):
        g = build_graph(parse_topology(self.TEXT), ["a", "b", "frontend"])
        self.assertNotIn(("frontend", "shoppingassistantservice"),
                         [(e["source"], e["target"]) for e in g["active_edges"]])
        self.assertEqual(g["excluded_edges"][0]["status"], UNDEPLOYED_EDGE_STATUS)
        self.assertEqual(len(g["active_edges"]), 2)

    def test_rule_is_fixed_even_if_absent(self):
        g = build_graph(parse_topology("a -> b:1"), ["a", "b"])
        self.assertEqual(g["excluded_edges"][0]["present_in_file"], False)

    def test_path_is_a_parameter(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1]) as d:
            p = os.path.join(d, "topo.txt")
            with open(p, "w", encoding="utf-8") as fh:
                fh.write(self.TEXT)
            g = load_topology(p, ["a"])
            self.assertIn("_raw_bytes", g)

    def test_bad_line(self):
        with self.assertRaises(ValueError):
            parse_topology("this is not an edge")


class TestEvents(unittest.TestCase):
    def ev(self, name, reason, first, last, count=1, kind="Pod"):
        return {"involvedObject": {"kind": kind, "name": name}, "reason": reason, "type": "Normal",
                "message": f"{reason} msg", "count": count,
                "firstTimestamp": iso(T0 + timedelta(seconds=first)), "lastTimestamp": iso(T0 + timedelta(seconds=last))}

    def test_grouped_by_object_and_reason(self):
        pod = "frontend-abc12-xyz98"
        items = [self.ev(pod, "Pulled", 0, 0), self.ev(pod, "Pulled", 10, 30, count=3),
                 self.ev(pod, "Started", 5, 5), self.ev("loadgenerator-abc12-xyz98", "Pulled", 0, 0),
                 self.ev(pod, "Pulled", -9999, -9000), self.ev("frontend", "ScalingReplicaSet", -50, 1, kind="Deployment")]
        r = group_events({"items": items}, ["frontend"], W)
        g = {(x["object_name"], x["reason"]): x for x in r["groups"]}
        self.assertEqual(len(g), 3)
        pulled = g[(pod, "Pulled")]
        self.assertEqual(pulled["count"], 4)
        self.assertEqual(pulled["first"], iso(T0))
        self.assertEqual(pulled["last"], iso(T0 + timedelta(seconds=30)))
        self.assertEqual(r["events_non_candidate"], 1)
        self.assertEqual(r["events_outside_window"], 1)
        # Nunca crudos: no hay campos del objeto Event original
        self.assertNotIn("involvedObject", pulled)


class FakeLokiHttp:
    """Loki falso: N entradas con timestamps (algunos repetidos) para probar paginacion."""

    def __init__(self, timestamps):
        self.ts = sorted(timestamps)
        self.calls = 0

    def get_json(self, url, params=None, timeout_s=None):
        self.calls += 1
        s, e, lim = int(params["start"]), int(params["end"]), int(params["limit"])
        vals = [[str(t), f"line-{i}"] for i, t in enumerate(self.ts) if s <= t < e][:lim]
        return {"status": "success", "data": {"resultType": "streams",
                                              "result": [{"stream": {"pod": "p", "container": "c"}, "values": vals}]}}


class TestLokiPagination(unittest.TestCase):
    def base(self):
        return to_ns(W.start)

    def test_all_pages_no_truncation(self):
        ts = [self.base() + i * 1_000_000 for i in range(25)]
        ts += [ts[9], ts[9]]  # duplicados de timestamp en una frontera de pagina
        http = FakeLokiHttp(ts)
        out, st = LokiCollector(http, "http://x", "ns", page_size=10, max_lines_per_service=1000).collect_service("svc", W)
        self.assertEqual(len(out), 27)
        self.assertFalse(st["truncated"])
        self.assertGreater(st["pages"], 2)

    def test_truncation_flagged(self):
        ts = [self.base() + i * 1_000_000 for i in range(50)]
        out, st = LokiCollector(FakeLokiHttp(ts), "http://x", "ns", page_size=10,
                                max_lines_per_service=20).collect_service("svc", W)
        self.assertEqual(len(out), 20)
        self.assertTrue(st["truncated"])

    def test_exact_limit_not_flagged(self):
        ts = [self.base() + i * 1_000_000 for i in range(20)]
        out, st = LokiCollector(FakeLokiHttp(ts), "http://x", "ns", page_size=10,
                                max_lines_per_service=20).collect_service("svc", W)
        self.assertEqual(len(out), 20)
        self.assertFalse(st["truncated"])

    def test_selector_uses_service_label_only(self):
        _, st = LokiCollector(FakeLokiHttp([]), "http://x", "ns").collect_service("svc", W)
        self.assertIn('service="svc"', st["query"])
        for forbidden in ("service_name", "pod=", "container="):
            self.assertNotIn(forbidden, st["query"])


def _trace(tid, t_us, err=False):
    def span(sid, proc, op, start, dur, kind, parent=None, tags=None):
        tg = [{"key": "span.kind", "value": kind}] + (tags or [])
        refs = [{"refType": "CHILD_OF", "traceID": tid, "spanID": parent}] if parent else []
        return {"traceID": tid, "spanID": sid, "operationName": op, "references": refs,
                "startTime": start, "duration": dur, "tags": tg, "processID": proc}
    code = [{"key": "rpc.grpc.status_code", "value": 14 if err else 0}]
    return {"traceID": tid, "processes": {"p1": {"serviceName": "svcalpha"}, "p2": {"serviceName": "svcbeta"}},
            "spans": [span("1", "p1", "GET /", t_us, 10_000, "server"),
                      span("2", "p1", "pkg.BetaService/Op1", t_us + 1, 2_000, "client", "1", code),
                      span("3", "p2", "pkg.BetaService/Op1", t_us + 2, 1_000, "server", "2"),
                      span("4", "p1", "pkg.GammaService/Op2", t_us + 3, 4_000, "client", "1",
                           [{"key": "rpc.service", "value": "pkg.GammaService"}]),
                      span("5", "p1", "x.TraceService/Export", t_us + 4, 500, "client", None,
                           [{"key": "net.peer.name", "value": "jaeger.monitoring.svc.cluster.local"},
                            {"key": "rpc.service", "value": "x.TraceService"}])]}


class TestTraceAggregation(unittest.TestCase):
    def test_percentile(self):
        self.assertEqual(percentile([1, 2, 3, 4], 0.5), 2.5)
        self.assertAlmostEqual(percentile(list(range(1, 11)), 0.9), 9.1)
        self.assertIsNone(percentile([], 0.5))

    def test_edges_pre_post_and_no_raw_spans(self):
        t0_us = int(T0.timestamp() * 1e6)
        traces = [_trace(f"a{i}", t0_us - 60_000_000 + i) for i in range(3)]
        traces += [_trace(f"b{i}", t0_us + 60_000_000 + i, err=True) for i in range(5)]
        traces += [_trace("a0", t0_us - 60_000_000)]  # duplicado: no debe contarse dos veces
        r = aggregate(traces, W, ["svcalpha", "svcbeta", "gammaservice"], {})
        e = {(x["source"], x["target"], x["operation"]): x for x in r["edges"]}
        conv = e[("svcalpha", "svcbeta", "pkg.BetaService/Op1")]
        self.assertEqual(conv["PRE"]["count"], 3)
        self.assertEqual(conv["POST"]["count"], 5)
        self.assertEqual(conv["POST"]["error_count"], 5)
        self.assertEqual(conv["PRE"]["p50_ms"], 2.0)
        self.assertIn(("svcalpha", "gammaservice", "pkg.GammaService/Op2"), e)
        self.assertIn((ENTRY, "svcalpha", "GET /"), e)
        self.assertFalse(any(x["target"] == "jaeger" for x in r["edges"]))
        self.assertGreater(r["excluded_non_candidate_calls"], 0)
        self.assertEqual(r["unique_traces"], 8)
        dumped = json.dumps(r)
        for raw_key in ("spanID", "traceID", "references", "startTime"):
            self.assertNotIn(raw_key, dumped)

    def test_non_emitters_unavailable_never_normal(self):
        st = service_status(["cartservice", "frontend", "adservice", "shippingservice"], ["frontend"], {"frontend": 0})
        for s in ("cartservice", "adservice", "shippingservice"):
            self.assertEqual(st[s]["status"], "unavailable")
        self.assertEqual(st["frontend"]["status"], "no_data")


if __name__ == "__main__":
    unittest.main()
