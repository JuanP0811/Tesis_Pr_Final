import ast
from contextlib import redirect_stdout
from copy import deepcopy
import hashlib
import io
import json
from pathlib import Path
import shutil
import tempfile
import unittest

from b0_mm import MmError, __version__
from b0_mm.profile import MM_PROFILE, profile_sha256
from b0_mm.topology import load_topology, topology_path, Topology
from b0_mm.traces import analyze_traces, rational
from b0_mm.components import compute_components
from b0_mm.types import classify
from b0_mm.variant import make_variant
from b0_mm.tiebreak import resolve_variant_tie
from b0_mm.diagnose_mm import diagnose_case_mm, canonical, sha256, numeric
from b0_mm.agent_output import agent_output, validate_agent_shape
from b0_mm.freeze import snapshot, verify
from b0_mm.cli import main

MM = Path(__file__).resolve().parents[1]
SERVICES = ["frontend", "paymentservice", "checkoutservice", "emailservice"]
HASH = MM_PROFILE["topology"]["sha256"]


def local_source_hashes():
    return {str(p.relative_to(MM)): sha256(p) for p in (MM / "b0_mm").rglob("*.py")}


BEFORE = local_source_hashes()


def tearDownModule():
    if BEFORE != local_source_hashes():
        raise AssertionError("Local source changed during tests")


def edge(service="paymentservice", source="checkoutservice", pre=10, post=20, count=100, errors=0, pre_errors=0, operation="business"):
    return {"source": source, "target": service, "operation": operation,
            "PRE": {"count": count, "error_count": pre_errors, "p50_ms": pre, "p90_ms": pre},
            "POST": {"count": count, "error_count": errors, "p50_ms": post, "p90_ms": post}}


def trace_doc(edges=None):
    return {"edges": [edge()] if edges is None else edges,
            "service_trace_status": {s: {"status": "available"} for s in SERVICES}}


def ranking_doc(grades=None, signals=None):
    grades, signals = grades or {}, signals or {}
    return {"frozen_contract_view": {"analytical": {"complete_observed_entities": [
        {"eligible": True, "candidate_service": {"raw_names": [s]}, "components": {"A": {"value": a}},
         "local_observations": [{"signals": signals.get(s, []), "finding_refs": ["f-" + s]}]}
        for s, a in grades.items()]}}}


def findings_doc(signals=None):
    return {"frozen_contract_view": {"findings": [
        {"finding_id": "f-" + s, "entity": s, "status": "triggered", "rule_id": "V2.LA.NATIVE_SHIFT",
         "derived_values": {"grade": 1, "symmetric_effect": {"numerator": "1", "denominator": "4"},
                            "reference": {"numerator": "10", "denominator": "1"},
                            "analysis": {"numerator": "50", "denominator": "3"},
                            "delta": {"numerator": "20", "denominator": "3"}, "mad_ratio": None},
         "detail": "TEXTO_LIBRE_NO_COPIAR"} for s in (signals or {})]}}


class TempTest(unittest.TestCase):
    def setUp(self):
        self.temp = Path(tempfile.mkdtemp(dir=MM / "tests" / "_tmp"))
        self.addCleanup(shutil.rmtree, self.temp)

    def write(self, path, doc):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(canonical(doc))

    def case(self, case_id="case-1", grades=None, signals=None, edges=None, k8s=None):
        run, cases = self.temp / "run", self.temp / "cases"
        self.write(run / "pilot" / case_id / "ranking_decision_v2.json", ranking_doc(grades, signals))
        self.write(run / "pilot" / case_id / "heuristic_findings_v2.json", findings_doc(signals))
        self.write(run / "k8s" / (case_id + ".json"), k8s or {"services": {}})
        self.write(run / "predictions" / (case_id + ".prediction.json"), {"variants": {"b0_k8s": {
            "bands": [{"services": SERVICES, "score": 10, "rank_min": 1, "rank_max": len(SERVICES)}],
            "unranked": [], "n_services": len(SERVICES), "n_ranked": len(SERVICES)}}})
        self.write(cases / case_id / "traces_agg.json", trace_doc([] if edges is None else edges))
        self.write(cases / case_id / "missing_signals.json", {"missing": [{"source": "traces", "signal": "spans", "reason": "unavailable", "detail": "TEXTO_LIBRE_NO_COPIAR"}]})
        self.write(cases / case_id / "manifest.json", {"topology_file_sha256": HASH, "notes": "TEXTO_LIBRE_NO_COPIAR"})
        self.write(run / "summary.json", {})
        self.write(run / "predictions_aggregate.json", {})
        return run, cases, case_id

    def diagnose(self, **kwargs):
        return diagnose_case_mm(*self.case(**kwargs))

    def cli(self, args):
        stream = io.StringIO()
        with redirect_stdout(stream):
            status = main([str(a) for a in args])
        return status, stream.getvalue()


class RationalTests(TempTest):
    def test_exact_conversion_and_large_integers(self):
        for value, expected in ((None, None),
                                ({"numerator": "1", "denominator": "3"}, 0.333333),
                                ({"numerator": "-3", "denominator": "10"}, -0.3),
                                ({"numerator": 3, "denominator": "10"}, 0.3),
                                ({"numerator": 1, "denominator": 3}, 0.333333),
                                ({"numerator": str(10**80 + 1),
                                  "denominator": str(3 * (10**80 + 1))}, 0.333333)):
            with self.subTest(value=value):
                self.assertEqual(numeric(value), expected)

    def test_invalid_rationals(self):
        for value in ({}, {"numerator": "1"}, {"denominator": "3"},
                      {"numerator": "1", "denominator": "0"},
                      {"numerator": "text", "denominator": "3"},
                      {"numerator": "1.5", "denominator": "3"},
                      {"numerator": "1", "denominator": "1/3"},
                      {"numerator": True, "denominator": "3"},
                      {"numerator": 1.5, "denominator": 3},
                      {"numerator": None, "denominator": "3"}):
            with self.subTest(value=value):
                for convert in (numeric, rational):
                    with self.assertRaisesRegex(MmError, "^RATIONAL_INVALID$"):
                        convert(value)

    def test_real_derived_values_in_diagnosis_and_agent(self):
        run, cases, case_id = self.case(grades={"paymentservice": 1}, signals={"paymentservice": ["cpu"]})
        path = run / "pilot" / case_id / "heuristic_findings_v2.json"
        doc = findings_doc({"paymentservice": ["cpu"]})
        values = doc["frozen_contract_view"]["findings"][0]["derived_values"]
        values["symmetric_effect"] = {"numerator": "1", "denominator": "3"}
        for mad, expected_mad in ((None, None), ({"numerator": "7", "denominator": "3"}, 2.333333)):
            values["mad_ratio"] = mad
            self.write(path, doc)
            diagnosis = diagnose_case_mm(run, cases, case_id)
            expected = dict(grade=1, symmetric_effect=0.333333, reference=10.0,
                            analysis=16.666667, delta=6.666667, mad_ratio=expected_mad)
            data = diagnosis["root_cause"]["findings"]["metrics"][0]["data"]
            self.assertEqual({k: data[k] for k in expected}, expected)
            records = agent_output(diagnosis)["evidence_records"]
            self.assertEqual([r["data"] for r in records if r["source"] == "metrics"], [data])
        values["reference"] = {"numerator": "bad", "denominator": "1"}
        self.write(path, doc)
        with self.assertRaisesRegex(MmError, "^RATIONAL_INVALID$"):
            diagnose_case_mm(run, cases, case_id)


class TopologyTests(TempTest):
    def test_lf_hash_and_candidates(self):
        self.assertEqual(sha256(topology_path()), HASH)
        topology = load_topology({"topology_file_sha256": HASH})
        self.assertIn("checkoutservice", topology.callers("paymentservice"))
        self.assertTrue(all(s in MM_PROFILE["topology"]["candidate_services"] for e in topology.edges for s in e))
        self.assertNotIn(("cartservice", "redis-cart"), topology.edges)

    def test_crlf(self):
        path = self.temp / "topologia.txt"
        path.write_bytes(topology_path().read_bytes().replace(b"\n", b"\r\n"))
        self.assertTrue(load_topology({"topology_file_sha256": HASH}, path).edges)

    def test_bad_hash_manifest_and_missing(self):
        for manifest in ({}, {"topology_file_sha256": "wrong"}, self.temp / "absent.json"):
            with self.subTest(manifest=manifest), self.assertRaisesRegex(MmError, "TOPOLOGY_HASH"):
                load_topology(manifest)
        path = self.temp / "bad.txt"
        path.write_bytes(b"frontend -> paymentservice:80\n")
        with self.assertRaisesRegex(MmError, "TOPOLOGY_HASH"):
            load_topology({"topology_file_sha256": HASH}, path)


class TraceTests(unittest.TestCase):
    def analyze(self, e=None, doc=None):
        return analyze_traces(doc if doc is not None else trace_doc([e or edge()]), SERVICES)

    def test_exact_boundaries(self):
        # pre=denominator-numerator, post=denominator+numerator => exact symmetric effect.
        for n, grade in ((199999, 0), (200000, 1), (200001, 1), (399999, 1),
                         (400000, 2), (400001, 2), (599999, 2), (600000, 3), (600001, 3)):
            with self.subTest(n=n):
                result = self.analyze(edge(pre=1000000-n, post=1000000+n))
                self.assertEqual(result["services"]["paymentservice"]["A_trace"], grade)

    def test_abs_min_and_sample_count(self):
        for e in (edge(pre=.1, post=.9), edge(count=29)):
            self.assertEqual(self.analyze(e)["findings"], [])
        e = edge()
        e["POST"]["count"] = 29
        self.assertEqual(self.analyze(e)["findings"], [])
        self.assertEqual(len(self.analyze(edge(pre=1, post=2))["findings"]), 1)

    def test_zero_denominator(self):
        self.assertEqual(self.analyze(edge(pre=0, post=0))["findings"], [])

    def test_invalid_trace_number(self):
        for value in ("invalid", {"numerator": "1", "denominator": "0"}):
            e = edge()
            e["POST"]["p90_ms"] = value
            with self.subTest(value=value), self.assertRaisesRegex(MmError, "^RATIONAL_INVALID$"):
                self.analyze(e)

    def test_trace_rational_pairs(self):
        e = edge()
        for phase in ("PRE", "POST"):
            e[phase] = {k: {"numerator": str(v), "denominator": "1"} for k, v in e[phase].items()}
        findings = self.analyze(e)["findings"]
        self.assertEqual(findings, self.analyze(edge())["findings"])

    def test_health_excluded_and_root_included(self):
        health = self.analyze(edge(operation="prefix.grpc.health.v1.Health/Check"))
        self.assertEqual(health["findings"], [])
        self.assertEqual(health["services"]["paymentservice"]["trace_status"], "assessable")
        self.assertEqual(health["audit"]["edges_qualified"], 0)
        self.assertEqual(self.analyze(edge(source="__root__"))["services"]["paymentservice"]["T"], 1)

    def test_error_boundaries(self):
        for count, before, after, expected in ((100, 0, 5, 1), (100, 0, 4, 0), (30, 0, 2, 0),
                                                (100, 10, 5, 0), (60, 0, 3, 1)):
            with self.subTest(values=(count, before, after)):
                r = self.analyze(edge(pre=10, post=10, count=count, pre_errors=before, errors=after))
                self.assertEqual(r["services"]["paymentservice"]["F_trace"], expected)

    def test_degraded(self):
        for flag, value in (("available", False), ("partial", True), ("reliable", False)):
            doc = trace_doc()
            doc[flag] = value
            r = self.analyze(doc=doc)
            self.assertEqual(r["caveats"], ["TRACES_DEGRADED"])
            self.assertTrue(all(x["trace_status"] == "not_assessable" and x["T"] == x["F_trace"] == 0 for x in r["services"].values()))

    def test_unavailable_no_data_empty_and_absent_flags(self):
        for status in ("unavailable", "no_data"):
            doc = trace_doc()
            doc["service_trace_status"]["paymentservice"]["status"] = status
            self.assertEqual(self.analyze(doc=doc)["services"]["paymentservice"]["trace_status"], "not_assessable")
        self.assertEqual(self.analyze(doc=trace_doc([]))["services"]["paymentservice"]["trace_status"], "not_assessable")
        self.assertEqual(self.analyze()["services"]["paymentservice"]["trace_status"], "assessable")

    def test_finding_shape_sort_and_no_free_text(self):
        e = edge(errors=5)
        e["notes"] = "TEXTO_LIBRE_NO_COPIAR"
        findings = self.analyze(e)["findings"]
        self.assertEqual([f["rule"] for f in findings], ["TR-ERR", "TR-LAT"])
        self.assertEqual(set(findings[0]), {"rule", "service", "source", "operation", "pre", "post", "effect", "grade"})
        self.assertNotIn(b"TEXTO_LIBRE", canonical(findings))


class ComponentTests(unittest.TestCase):
    def compute(self, grades=None, edges=None, k8s=None):
        t = analyze_traces(trace_doc([edge()] if edges is None else edges), SERVICES)
        return compute_components(SERVICES, ranking_doc(grades), k8s or {}, t,
                                  Topology([("checkoutservice", "paymentservice")]))

    def test_a_max_and_eligibility(self):
        c = self.compute({"paymentservice": 3})
        self.assertEqual((c["paymentservice"]["A"], c["paymentservice"]["A_trace"]), (3, 1))
        c = self.compute({"paymentservice": 0})
        self.assertEqual(c["paymentservice"]["A"], 1)
        self.assertTrue(all(not x["T"] or x["A_trace"] > 0 for x in c.values()))
        self.assertEqual(make_variant(c)["n_ranked"], 1)

    def test_only_eligible_entities_and_none(self):
        ranking = ranking_doc({"paymentservice": 3, "frontend": None})
        ranking["frozen_contract_view"]["analytical"]["complete_observed_entities"][0]["eligible"] = False
        c = compute_components(SERVICES, ranking, {}, analyze_traces(trace_doc([]), SERVICES), Topology([]))
        self.assertTrue(all(x["A"] == 0 for x in c.values()))

    def test_f_cap_and_t_own_only(self):
        c = self.compute(edges=[edge(errors=5)], k8s={"services": {"paymentservice": {"f_flag": 1}}})
        self.assertEqual((c["paymentservice"]["F"], c["paymentservice"]["F_trace"], c["paymentservice"]["F_k8s"]), (1, 1, 1))
        self.assertEqual(c["checkoutservice"]["T"], 0)
        self.assertEqual(c["paymentservice"]["total"], 16)

    def test_error_only_enables_eligibility_and_d(self):
        c = self.compute(edges=[edge(pre=10, post=10, errors=5)])
        self.assertEqual((c["paymentservice"]["A"], c["paymentservice"]["T"],
                          c["paymentservice"]["F"], c["paymentservice"]["D"]), (0, 0, 1, 1))
        self.assertEqual(make_variant(c)["selected_service"], "paymentservice")

    def test_max_across_duplicate_eligible_entities(self):
        r = ranking_doc({"paymentservice": 1})
        items = r["frozen_contract_view"]["analytical"]["complete_observed_entities"]
        duplicate = deepcopy(items[0])
        duplicate["components"]["A"]["value"] = 2
        items.append(duplicate)
        c = compute_components(SERVICES, r, {}, analyze_traces(trace_doc([]), SERVICES), Topology([]))
        self.assertEqual(c["paymentservice"]["A_metrics"], 2)

    def test_d_symptom_and_disqualifiers(self):
        self.assertEqual(self.compute({"checkoutservice": 1})["paymentservice"]["D"], 1)
        self.assertEqual(self.compute({"checkoutservice": 2})["paymentservice"]["D"], 0)
        self.assertEqual(self.compute(k8s={"services": {"checkoutservice": {"f_flag": 1}}})["paymentservice"]["D"], 0)
        self.assertEqual(self.compute(edges=[edge(), edge(service="checkoutservice", source="frontend")])["paymentservice"]["D"], 0)

    def test_d_no_edge_or_local_evidence(self):
        c = self.compute({"paymentservice": 1}, edges=[edge(pre=10, post=10)])
        self.assertEqual(c["paymentservice"]["D"], 0)
        c = self.compute(edges=[])
        self.assertEqual(c["paymentservice"]["D"], 0)
        c = self.compute(edges=[edge(source="frontend")])
        self.assertEqual(c["paymentservice"]["D"], 0)


class TypeTests(unittest.TestCase):
    def kind(self, rules=None, signals=None, trace_f=0, t=0):
        signals = {"paymentservice": signals} if signals else {}
        return classify("paymentservice", ranking_doc({"paymentservice": 1}, signals), findings_doc(signals),
                        {"services": {"paymentservice": rules or {}}}, {"F_trace": trace_f, "T": t})

    def test_each_type_and_unknown(self):
        for rules, signals, f, t, expected in (
            ({"K2": {"status": "triggered", "evidence": {"terminations": [{"reason": "OOMKilled"}]}}}, None, 0, 0, "oom_killed"),
            ({"K3": {"status": "triggered"}}, None, 0, 0, "crash_loop"),
            ({}, ["mem"], 0, 0, "memory"), ({}, ["cpu"], 0, 0, "cpu"),
            ({}, None, 1, 1, "network_loss"), ({}, None, 0, 1, "network_delay"), ({}, None, 0, 0, "unknown")):
            with self.subTest(expected=expected):
                self.assertEqual(self.kind(rules, signals, f, t)["type"], expected)

    def test_precedence_secondaries_and_residual(self):
        rules = {"K2": {"status": "triggered", "evidence": {"terminations": [{"reason": "OOMKilled"}, {"reason": "Error"}]}}, "K1": {"status": "triggered"}, "K3": {"status": "triggered"}}
        result = self.kind(rules, ["cpu", "mem"], 1, 1)
        self.assertEqual(result["type"], "oom_killed")
        self.assertEqual(result["secondary_types"], ["crash_loop", "memory", "cpu"])
        self.assertEqual(result["type_evidence"]["crash_loop"], ["K1", "K2", "K3"])
        self.assertEqual(self.kind(signals=["mem", "cpu"], trace_f=1, t=1)["secondary_types"], ["cpu"])
        self.assertEqual(self.kind(trace_f=1, t=1)["secondary_types"], [])
        self.assertNotIn("network_delay", self.kind(signals=["cpu"], t=1)["type_evidence"])

    def test_k2_non_oom_and_k4_k5(self):
        self.assertEqual(self.kind({"K2": {"status": "triggered", "evidence": {"terminations": [{"reason": "Error"}]}}})["type"], "crash_loop")
        self.assertEqual(self.kind({"K4": {"status": "triggered"}, "K5": {"status": "triggered"}})["type"], "unknown")

    def test_metric_requires_eligible_and_active_reference(self):
        r = ranking_doc({"paymentservice": 1}, {"paymentservice": ["cpu"]})
        f = findings_doc({"paymentservice": ["cpu"]})
        f["frozen_contract_view"]["findings"][0]["status"] = "not_triggered"
        self.assertEqual(classify("paymentservice", r, f, {}, {"F_trace": 0, "T": 0})["type"], "unknown")
        f["frozen_contract_view"]["findings"][0]["status"] = "triggered"
        r["frozen_contract_view"]["analytical"]["complete_observed_entities"][0]["eligible"] = False
        self.assertEqual(classify("paymentservice", r, f, {}, {"F_trace": 0, "T": 0})["type"], "unknown")


class TieBreakTests(unittest.TestCase):
    """Pruebas unitarias puras de resolve_variant_tie, sin pasar por diagnose_case_mm
    (evita cualquier dependencia de la topología real: no hace falta reproducirla aquí)."""

    def variant(self, services, score=10, extra_bands=None):
        band = {"rank_min": 1, "rank_max": len(services), "score": score, "services": sorted(services)}
        return {"bands": [band] + (extra_bands or []), "unranked": [], "n_services": len(services),
                "n_ranked": len(services), "selected_service": None, "abstention_reason": "TOP_PRIORITY_TIE"}

    def components(self, a_metrics):
        return {s: {"A_metrics": v} for s, v in a_metrics.items()}

    def traces(self, finding_services):
        return {"findings": [{"service": s} for s in finding_services]}

    def test_single_service_band_returns_unchanged(self):
        v = self.variant(["a"])
        result, tie = resolve_variant_tie(v, self.components({"a": 0}), self.traces([]))
        self.assertIs(result, v)
        self.assertIsNone(tie)

    def test_no_bands_returns_unchanged(self):
        v = {"bands": [], "selected_service": None, "abstention_reason": "NO_ELIGIBLE_CANDIDATE"}
        result, tie = resolve_variant_tie(v, {}, self.traces([]))
        self.assertIs(result, v)
        self.assertIsNone(tie)

    def test_resolved_by_direct_metric_evidence_alone(self):
        v = self.variant(["a", "b"])
        before = deepcopy(v)
        result, tie = resolve_variant_tie(v, self.components({"a": 3, "b": 0}), self.traces(["b"]))
        self.assertEqual(v, before)  # resolve_variant_tie no muta su argumento
        self.assertEqual(tie, {"winner": "a", "rule": "DIRECT_METRIC_EVIDENCE", "tied_services": ["a", "b"],
                                "metric": {"a": {"A_metrics": 3, "trace_finding_count": 0},
                                           "b": {"A_metrics": 0, "trace_finding_count": 1}}})
        self.assertEqual(result["bands"], [{"rank_min": 1, "rank_max": 1, "score": 10, "services": ["a"]},
                                            {"rank_min": 2, "rank_max": 2, "score": 10, "services": ["b"]}])
        self.assertEqual(result["selected_service"], "a")
        self.assertIsNone(result["abstention_reason"])

    def test_resolved_by_trace_finding_fanin_when_nobody_has_direct_evidence(self):
        v = self.variant(["a", "b"])
        result, tie = resolve_variant_tie(v, self.components({"a": 0, "b": 0}), self.traces(["a", "a", "b"]))
        self.assertEqual(tie["winner"], "a")
        self.assertEqual(tie["rule"], "TRACE_FINDING_FANIN")
        self.assertEqual(tie["metric"], {"a": {"A_metrics": 0, "trace_finding_count": 2},
                                          "b": {"A_metrics": 0, "trace_finding_count": 1}})

    def test_resolved_by_trace_finding_fanin_when_direct_evidence_is_tied_too(self):
        # Los dos tienen evidencia directa (no discrimina por sí sola): decide el fan-in.
        v = self.variant(["a", "b"])
        result, tie = resolve_variant_tie(v, self.components({"a": 1, "b": 1}), self.traces(["a", "a", "b"]))
        self.assertEqual(tie["winner"], "a")
        self.assertEqual(tie["rule"], "TRACE_FINDING_FANIN")

    def test_unresolved_when_nothing_discriminates(self):
        for a_metrics, findings in (({"a": 1, "b": 1}, []), ({"a": 0, "b": 0}, ["a", "b"]),
                                     ({"a": 2, "b": 2}, ["a", "b"])):
            with self.subTest(a_metrics=a_metrics, findings=findings):
                v = self.variant(["a", "b"])
                result, tie = resolve_variant_tie(v, self.components(a_metrics), self.traces(findings))
                self.assertIs(result, v)
                self.assertIsNone(tie)

    def test_three_way_tie_splits_rest_correctly_and_keeps_later_bands(self):
        later = [{"rank_min": 4, "rank_max": 4, "score": 5, "services": ["z"]}]
        v = self.variant(["a", "b", "c"], score=33, extra_bands=later)
        result, tie = resolve_variant_tie(v, self.components({"a": 3, "b": 0, "c": 0}), self.traces(["b", "c"]))
        self.assertEqual(tie["winner"], "a")
        self.assertEqual(result["bands"], [
            {"rank_min": 1, "rank_max": 1, "score": 33, "services": ["a"]},
            {"rank_min": 2, "rank_max": 3, "score": 33, "services": ["b", "c"]},
            {"rank_min": 4, "rank_max": 4, "score": 5, "services": ["z"]}])


class DiagnosisTests(TempTest):
    def test_diagnosed(self):
        d = self.diagnose(edges=[edge()])
        self.assertEqual(d["status"], "diagnosed")
        self.assertEqual(d["root_cause"]["type"], "network_delay")
        self.assertEqual(d["diagnosis_variant"], "b0_mm")
        self.assertEqual(d["mm_version"], "1.2.0")
        self.assertEqual(set(d["inputs_sha256"]), {"ranking", "findings", "k8s", "prediction", "traces_agg", "missing_signals", "topology", "manifest"})
        self.assertIn("10×A(1) + 3×F(0) + 2×T(1) + 1×D(1) = 13", d["statement_mm"])

    def test_localized_only(self):
        d = self.diagnose(grades={"paymentservice": 1})
        self.assertEqual(d["status"], "localized_only")
        self.assertEqual(d["root_cause"]["type"], "unknown")
        self.assertEqual(d["abstention_reason"], "NO_TYPE_EVIDENCE")

    def test_tie_abstains(self):
        d = self.diagnose(grades={"paymentservice": 1, "frontend": 1})
        self.assertEqual(d["status"], "abstained")
        self.assertEqual(d["abstention_reason"], "TOP_BAND_TIE")
        self.assertIsNone(d["variant"]["selected_service"])
        self.assertEqual({c["service"] for c in d["candidates"]}, {"paymentservice", "frontend"})
        self.assertNotIn("tie_break", d)
        self.assertNotIn("TOP_BAND_TIE_BROKEN_BY_SECONDARY_EVIDENCE", d["caveats"])

    def test_tie_broken_by_trace_finding_fanin_end_to_end(self):
        # frontend y paymentservice quedan empatados en score (misma A_metrics=1, mismo
        # A_trace=1, mismo T=1); "source=__root__" evita cualquier bono de topología real
        # (D=0 para ambos) para no depender de la topología real en esta prueba. Frontend
        # tiene 2 aristas (2 hallazgos de traza distintos) contra 1 de paymentservice.
        edges = [edge(service="frontend", source="__root__", operation="op1"),
                 edge(service="frontend", source="__root__", operation="op2"),
                 edge(service="paymentservice", source="__root__", operation="op3")]
        d = self.diagnose(grades={"paymentservice": 1, "frontend": 1}, edges=edges)
        self.assertEqual(d["score_breakdown"]["frontend"]["total"], d["score_breakdown"]["paymentservice"]["total"])
        self.assertEqual(d["status"], "diagnosed")
        self.assertEqual(d["root_cause"]["service"], "frontend")
        self.assertEqual(d["tie_break"], {
            "winner": "frontend", "rule": "TRACE_FINDING_FANIN",
            "tied_services": ["frontend", "paymentservice"],
            "metric": {"frontend": {"A_metrics": 1, "trace_finding_count": 2},
                       "paymentservice": {"A_metrics": 1, "trace_finding_count": 1}}})
        self.assertIn("TOP_BAND_TIE_BROKEN_BY_SECONDARY_EVIDENCE", d["caveats"])
        self.assertEqual([c["service"] for c in d["candidates"]], ["paymentservice"])
        self.assertEqual(d["variant"]["selected_service"], "frontend")
        self.assertEqual(d["variant"]["bands"][0], {"rank_min": 1, "rank_max": 1,
            "score": d["score_breakdown"]["frontend"]["total"], "services": ["frontend"]})
        self.assertEqual(d["variant"]["bands"][1]["services"], ["paymentservice"])
        # Consistencia con el archivo .result_b0.json: ya no debe verse como empate.
        a = agent_output(d)
        self.assertFalse(a["abstained"])
        self.assertIsNotNone(a["diagnosis"]["confidence"])
        ranking_by_service = {r["service"]: r for r in a["diagnosis"]["ranking"]}
        self.assertIsNone(ranking_by_service["frontend"]["tie_group"])
        self.assertEqual((ranking_by_service["frontend"]["rank_min"], ranking_by_service["frontend"]["rank_max"]), (1, 1))

    def test_empty(self):
        d = self.diagnose()
        self.assertEqual(d["abstention_reason"], "NO_ELIGIBLE_CANDIDATE")
        self.assertEqual(d["variant"]["n_ranked"], 0)
        self.assertEqual(set(d["unranked_services"]), set(SERVICES))

    def test_traces_separate_previous_tie(self):
        d = self.diagnose(grades={"paymentservice": 1, "frontend": 1}, edges=[edge(errors=5)])
        self.assertEqual(d["variant"]["selected_service"], "paymentservice")
        self.assertEqual(d["root_cause"]["type"], "network_loss")
        self.assertEqual(d["alternatives"][0]["service"], "frontend")

    def test_deterministic_and_no_text(self):
        args = self.case(grades={"paymentservice": 1}, signals={"paymentservice": ["cpu"]}, edges=[edge()])
        d1, d2 = diagnose_case_mm(*args), diagnose_case_mm(*args)
        self.assertEqual(canonical(d1), canonical(d2))
        self.assertEqual(canonical(agent_output(d1)), canonical(agent_output(d2)))
        encoded = canonical(d1) + canonical(agent_output(d1))
        self.assertNotIn(b"TEXTO_LIBRE", encoded)
        self.assertNotIn(str(self.temp).encode(), encoded)
        for word in MM_PROFILE["forbidden_fragments"]:
            self.assertNotIn(word.lower().encode(), encoded.lower())
        self.assertTrue(encoded.endswith(b"\n"))

    def test_input_mutation_changes_hash(self):
        args = self.case()
        d1 = diagnose_case_mm(*args)
        path = args[1] / args[2] / "missing_signals.json"
        self.write(path, {"missing": []})
        self.assertNotEqual(d1["inputs_sha256"]["missing_signals"], diagnose_case_mm(*args)["inputs_sha256"]["missing_signals"])


class AgentTests(TempTest):
    def test_shape_confidence_and_ids(self):
        d = self.diagnose(edges=[edge(errors=5)])
        a = agent_output(d)
        self.assertTrue(validate_agent_shape(a))
        c = a["diagnosis"]["ranking"][0]
        self.assertEqual(c["confidence"], round(16 / 36, 6))
        self.assertEqual(a["diagnosis"]["confidence"], c["confidence"])
        self.assertTrue(all(i.startswith("ev-") and len(i) == 19 for i in c["evidence_ids"]))
        self.assertTrue(all(r == "support" for r in c["evidence_roles"]))
        self.assertIsNone(a["evidence_records"][0]["window"])

    def test_max_three_and_truncated_tie_ranges(self):
        a = agent_output(self.diagnose(grades={s: 1 for s in SERVICES}))
        ranking = a["diagnosis"]["ranking"]
        self.assertEqual(len(ranking), 3)
        self.assertEqual([r["service"] for r in ranking], sorted(SERVICES)[:3])
        self.assertEqual({r["tie_group"] for r in ranking}, {1})
        self.assertTrue(all(r["rank_min"] == 1 and r["rank_max"] == 4 for r in ranking))
        self.assertIsNone(a["diagnosis"]["confidence"])
        self.assertTrue(a["abstained"])
        self.assertIn("no expresa prioridad", a["tie_note"])

    def test_empty(self):
        a = agent_output(self.diagnose())
        self.assertEqual(a["diagnosis"]["ranking"], [])
        self.assertIsNone(a["diagnosis"]["confidence"])

    def test_context_rules(self):
        k8s = {"services": {"paymentservice": {"f_flag": 1, "K4": {"status": "triggered", "evidence": {"unready_post": 3, "notes": "TEXTO_LIBRE"}}, "K5": {"status": "not_triggered"}}}}
        a = agent_output(self.diagnose(k8s=k8s))
        self.assertEqual(a["diagnosis"]["ranking"][0]["evidence_roles"], ["context", "context"])
        self.assertNotIn(b"TEXTO_LIBRE", canonical(a))

    def test_validator_rejects_invalid(self):
        a = agent_output(self.diagnose(edges=[edge()]))
        for mutate in (lambda d: d.update(agent_runs=None),
                       lambda d: d["diagnosis"]["ranking"][0].update(failure_type="invented"),
                       lambda d: d["diagnosis"].update(ranking=[{}] * 4),
                       lambda d: d.pop("tie_note")):
            bad = deepcopy(a)
            mutate(bad)
            with self.assertRaisesRegex(MmError, "AGENT_SHAPE"):
                validate_agent_shape(bad)


class CliFreezeTests(TempTest):
    def flags(self, run):
        flags = ["--run-dir", run]
        for flag in ("localization-freeze", "diag-freeze", "dtf-freeze"):
            path = self.temp / (flag + ".json")
            if not path.exists():
                self.write(path, {})
            flags.extend(["--" + flag, path])
        return flags

    def test_diagnose_create_only_and_determinism(self):
        run, cases, case_id = self.case(edges=[edge()])
        out = self.temp / "output"
        args = ["diagnose", "--run-dir", run, "--cases-dir", cases, "--case-id", case_id, "--out-dir", out]
        self.assertEqual(self.cli(args)[0], 0)
        original = {p.name: p.read_bytes() for p in out.iterdir()}
        self.assertEqual(self.cli(args)[0], 2)
        self.assertEqual(original, {p.name: p.read_bytes() for p in out.iterdir()})
        self.assertEqual(self.cli(args[:-1] + [self.temp / "output2"])[0], 0)
        self.assertEqual(original, {p.name: p.read_bytes() for p in (self.temp / "output2").iterdir()})

    def test_batch_continues_and_audit(self):
        run, cases, _ = self.case(case_id="case-1", edges=[edge()])
        self.case(case_id="case-2")
        self.case(case_id="case-3", grades={"frontend": 1, "paymentservice": 1})
        (cases / "case-2" / "traces_agg.json").write_bytes(b"{broken")
        out = self.temp / "batch"
        status, text = self.cli(["batch", "--run-dir", run, "--cases-dir", cases, "--out-dir", out])
        self.assertEqual(status, 2)
        aggregate = json.loads((out / "diagnoses_aggregate.json").read_bytes())
        self.assertEqual(aggregate["counts"], {"diagnosed": 1, "abstained": 1, "localized_only": 0})
        self.assertEqual(aggregate["failed_cases"], [{"case_id": "case-2", "error": "INPUT_INCONSISTENT"}])
        self.assertEqual(json.loads(text), dict(status="PARTIAL", counts=aggregate["counts"],
                                               failed_cases=aggregate["failed_cases"]))
        for case_id in ("case-1", "case-3"):
            self.assertTrue((out / "diagnoses" / (case_id + ".diagnosis.json")).is_file())
            self.assertTrue((out / "results" / (case_id + ".result_b0.json")).is_file())
        c = json.loads((out / "mm_components.json").read_bytes())
        self.assertEqual(c["case-1"]["trace_audit"], {"edges_total": 1, "edges_qualified": 1, "edges_triggered": 1})
        self.assertEqual(set(c["case-3"]["services"]), set(SERVICES))

    def test_batch_without_failures(self):
        run, cases, _ = self.case(case_id="case-1", edges=[edge()])
        self.case(case_id="case-2", grades={"frontend": 1})
        out = self.temp / "batch"
        status, text = self.cli(["batch", "--run-dir", run, "--cases-dir", cases, "--out-dir", out])
        self.assertEqual(status, 0)
        self.assertEqual(json.loads(text), {"status": "OK", "failed_cases": [],
                         "counts": {"diagnosed": 1, "localized_only": 1, "abstained": 0}})
        aggregate = json.loads((out / "diagnoses_aggregate.json").read_bytes())
        self.assertEqual(len(aggregate["diagnoses"]), 2)
        self.assertEqual(len(list((out / "results").glob("*.result_b0.json"))), 2)

    def test_batch_specific_error_codes(self):
        run, cases, _ = self.case(case_id="case-rational", grades={"paymentservice": 1},
                                  signals={"paymentservice": ["cpu"]})
        doc = findings_doc({"paymentservice": ["cpu"]})
        doc["frozen_contract_view"]["findings"][0]["derived_values"]["symmetric_effect"]["denominator"] = "0"
        self.write(run / "pilot" / "case-rational" / "heuristic_findings_v2.json", doc)
        self.case(case_id="case-missing")
        (cases / "case-missing" / "traces_agg.json").unlink()
        self.case(case_id="case-topology")
        self.write(cases / "case-topology" / "manifest.json", {"topology_file_sha256": "wrong"})
        self.case(case_id="case-z-valid", edges=[edge()])
        out = self.temp / "batch"
        status, text = self.cli(["batch", "--run-dir", run, "--cases-dir", cases, "--out-dir", out])
        self.assertEqual(status, 2)
        summary = json.loads(text)
        self.assertEqual(summary["status"], "PARTIAL")
        self.assertEqual(summary["failed_cases"], [
            {"case_id": "case-missing", "error": "INPUT_MISSING"},
            {"case_id": "case-rational", "error": "RATIONAL_INVALID"},
            {"case_id": "case-topology", "error": "TOPOLOGY_HASH"}])
        self.assertNotIn(str(self.temp), text)
        self.assertTrue((out / "results" / "case-z-valid.result_b0.json").is_file())
        self.assertTrue((out / "mm_components.json").is_file())

    def test_freeze_create_verify_and_mismatch_before_output(self):
        run, cases, _ = self.case()
        flags = self.flags(run)
        freeze = self.temp / "freeze.json"
        self.assertEqual(self.cli(["freeze", "create", "--out", freeze] + flags)[0], 0)
        status, text = self.cli(["freeze", "verify", "--freeze", freeze] + flags)
        self.assertEqual((status, json.loads(text)), (0, {"status": "OK"}))
        self.assertEqual(self.cli(["freeze", "create", "--out", freeze] + flags)[0], 2)
        self.write(run / "summary.json", {"changed": 1})
        out = self.temp / "never-created"
        self.assertEqual(self.cli(["batch", "--cases-dir", cases, "--out-dir", out, "--freeze", freeze] + flags)[0], 2)
        self.assertFalse(out.exists())
        self.assertEqual(self.cli(["batch", "--run-dir", run, "--cases-dir", cases, "--out-dir", out, "--freeze", freeze])[0], 2)
        self.assertFalse(out.exists())

    def test_freeze_copied_code_topology_and_upstream(self):
        run, _, _ = self.case()
        self.flags(run)
        package = self.temp / "package"
        package.mkdir()
        for source in (MM / "b0_mm").glob("*.py"):
            shutil.copyfile(source, package / source.name)
        topology = self.temp / "topologia.txt"
        shutil.copyfile(topology_path(), topology)
        args = (run, self.temp / "localization-freeze.json", self.temp / "diag-freeze.json", self.temp / "dtf-freeze.json")
        before = snapshot(*args, package_dir=package, topology_file=topology)
        for path, key in ((package / "profile.py", "code_sha256"), (topology, "topology_sha256"),
                          (args[2], "diag_freeze_sha256")):
            old = path.read_bytes()
            path.write_bytes(old + b"\n")
            result = verify(before, snapshot(*args, package_dir=package, topology_file=topology))
            self.assertEqual(result, {"status": "MISMATCH", "differences": [key]})
            path.write_bytes(old)


class DevFormatTests(TempTest):
    def test_synthetic_fixtures_format_only(self):
        for case_id in ("synthetic-1", "synthetic-2", "synthetic-3"):
            with self.subTest(case=case_id):
                case = self.temp / case_id
                self.write(case / "traces_agg.json", trace_doc([] if case_id == "synthetic-2" else [edge()]))
                self.write(case / "missing_signals.json", {"missing": []})
                self.write(case / "manifest_topology_only.json", {"topology_file_sha256": HASH})
                traces = json.loads((case / "traces_agg.json").read_bytes())
                missing = json.loads((case / "missing_signals.json").read_bytes())
                manifest = json.loads((case / "manifest_topology_only.json").read_bytes())
                self.assertIsInstance(traces["edges"], list)
                self.assertIsInstance(traces["service_trace_status"], dict)
                self.assertIsInstance(missing["missing"], list)
                self.assertEqual(manifest["topology_file_sha256"], HASH)
                for e in traces["edges"]:
                    self.assertTrue({"source", "target", "operation", "PRE", "POST"}.issubset(e))
                    for phase in ("PRE", "POST"):
                        self.assertTrue(set(MM_PROFILE["trace"]["numeric_fields"]).issubset(e[phase]))
                if case_id == "synthetic-2":
                    self.assertEqual(traces["edges"], [])
                    result = analyze_traces(traces, MM_PROFILE["topology"]["candidate_services"])
                    self.assertTrue(all(x["trace_status"] == "not_assessable" for x in result["services"].values()))
                if case_id == "synthetic-1":
                    self.assertFalse(any(k in traces for k in ("available", "partial", "reliable")))


class InspectionTests(unittest.TestCase):
    def test_version_profile_and_local_sources(self):
        self.assertEqual(__version__, "1.2.0")
        expected = hashlib.sha256(json.dumps(MM_PROFILE, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()
        self.assertEqual(profile_sha256(), expected)
        self.assertEqual(BEFORE, local_source_hashes())

    def test_imports_and_io_sites(self):
        io_sites = set()
        forbidden = {"socket", "urllib", "http", "subprocess"}
        for path in (MM / "b0_mm").glob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    self.assertTrue(all(n.name.split(".")[0] not in forbidden for n in node.names))
                if isinstance(node, ast.ImportFrom):
                    self.assertNotIn((node.module or "").split(".")[0], forbidden)
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                    if node.func.attr in ("read_bytes", "read_text", "open", "mkdir", "write_bytes", "write_text", "glob"):
                        io_sites.add((path.name, node.func.attr))
            if path.name != "profile.py":
                text = path.read_text(encoding="utf-8").casefold()
                for name in ("evaluator_private", ".env", "ground", "truth"):
                    self.assertNotIn(name, text)
        self.assertEqual(io_sites, {
            ("topology.py", "read_bytes"), ("topology.py", "read_text"),
            ("diagnose_mm.py", "read_bytes"), ("freeze.py", "glob"), ("freeze.py", "open"),
            ("cli.py", "read_text"), ("cli.py", "glob"), ("cli.py", "mkdir")})
