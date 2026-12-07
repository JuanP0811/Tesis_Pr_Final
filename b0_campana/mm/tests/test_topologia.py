"""Regresiones de topología con documentos y tablas exclusivamente sintéticos."""
from copy import deepcopy
from fractions import Fraction
import hashlib
import json
import unittest
from unittest.mock import patch

import pyarrow as pa
import pyarrow.parquet as pq

from b0_mm.components import compute_components, topology_components
from b0_mm.diagnose_mm import diagnose_case_mm
from b0_mm.onset import median, signal_onset, finding_directions, service_onset
from b0_mm.profile import MM_PROFILE
from b0_mm.topology import Topology
from b0_mm.traces import analyze_traces
from b0_mm.variant import make_variant
from tests.test_mm import TempTest, ranking_doc, findings_doc, trace_doc, edge


POLICY = {"reference": {"start": 0, "end": 3}, "analysis": {"start": 10, "end": 40}}
TIMES = [0, 1, 2, 10, 11, 20, 21]
RULES = MM_PROFILE["onset"]


def directional_findings(signals):
    doc = findings_doc(signals)
    for finding in doc["frozen_contract_view"]["findings"]:
        finding["derived_values"]["direction"] = "increase"
    return doc


class OnsetTests(unittest.TestCase):
    def test_median_even_and_odd(self):
        self.assertEqual(median([Fraction(3), Fraction(1)]), 2)
        self.assertEqual(median([3, 1, 2]), 2)

    def test_positive_mad_strict_threshold_and_streak(self):
        self.assertEqual(signal_onset(TIMES, [9, 10, 11, 13, 14, 15, 16], POLICY, "increase", RULES), 11)
        self.assertEqual(signal_onset(TIMES, [9, 10, 11, 14, 10, 15, 16], POLICY, "increase", RULES), 20)

    def test_zero_mad_exact_effect_boundary(self):
        for value, expected in ((14, None), (15, 10), (16, 10)):
            with self.subTest(value=value):
                self.assertEqual(signal_onset(TIMES, [10, 10, 10] + [value] * 4,
                                             POLICY, "increase", RULES), expected)
        self.assertIsNone(signal_onset(TIMES, [0] * 7, POLICY, "increase", RULES))

    def test_decrease_and_nonfinite_samples(self):
        self.assertEqual(signal_onset(TIMES, [15, 15, 15, 10, 10, None, float("nan")],
                                     POLICY, "decrease", RULES), 10)
        self.assertEqual(signal_onset(TIMES, [10, 10, 10, None, float("inf"), 20, 20],
                                     POLICY, "increase", RULES), 20)

    def test_insufficient_pre(self):
        self.assertIsNone(signal_onset(TIMES, [10, None, 10, 20, 20, 20, 20], POLICY, "increase", RULES))

    def test_invalid_direction(self):
        self.assertIsNone(signal_onset([], [], {}, "invalid", RULES))

    def test_windows_are_half_open_and_times_sorted(self):
        self.assertIsNone(signal_onset([0, 1, 3, 10, 11], [10, 10, 10, 20, 20], POLICY, "increase", RULES))
        self.assertIsNone(signal_onset([0, 1, 2, 39, 40], [10, 10, 10, 20, 20], POLICY, "increase", RULES))
        self.assertEqual(signal_onset(list(reversed(TIMES)), [20, 20, 20, 20, 10, 10, 10],
                                     POLICY, "increase", RULES), 10)

    def test_local_links_only_and_finding_filters(self):
        ranking = ranking_doc({"paymentservice": 1}, {"paymentservice": ["cpu", "other"]})
        findings = directional_findings({"paymentservice": ["cpu"]})
        self.assertEqual(finding_directions("paymentservice", ranking, findings, ["cpu", "mem"]),
                         {"cpu": {"increase"}, "mem": set()})
        entity = ranking["frozen_contract_view"]["analytical"]["complete_observed_entities"][0]
        finding = findings["frozen_contract_view"]["findings"][0]
        for field, value in (("entity", "frontend"), ("status", "not_triggered"),
                             ("derived_values", {"direction": "invalid"})):
            bad = deepcopy(findings)
            bad["frozen_contract_view"]["findings"][0][field] = value
            self.assertEqual(finding_directions("paymentservice", ranking, bad, ["cpu"]), {"cpu": set()})
        entity["eligible"] = False
        self.assertEqual(finding_directions("paymentservice", ranking, findings, ["cpu"]), {"cpu": set()})
        entity["eligible"] = True
        obs = entity["local_observations"][0]
        obs["derived_refs"] = obs.pop("finding_refs")
        self.assertEqual(finding_directions("paymentservice", ranking, findings, ["cpu"]), {"cpu": set()})
        self.assertEqual(finding["derived_values"]["direction"], "increase")

    def test_service_earliest_signal_and_missing_column(self):
        signals = {"paymentservice": ["cpu", "mem"]}
        ranking, findings = ranking_doc({"paymentservice": 1}, signals), directional_findings(signals)
        table = pa.table({"time": TIMES, "paymentservice_cpu": [10, 10, 10, 10, 10, 20, 20],
                          "paymentservice_mem": [10, 10, 10, 20, 20, 20, 20]})
        self.assertEqual(service_onset("paymentservice", table, POLICY, ranking, findings, RULES), 10)
        self.assertEqual(service_onset("paymentservice", table.drop(["paymentservice_mem"]),
                                      POLICY, ranking, findings, RULES), 20)
        self.assertIsNone(service_onset("paymentservice", table.select(["time"]), POLICY, ranking, findings, RULES))
        self.assertIsNone(service_onset("frontend", table, POLICY, ranking, findings, RULES))


class TopologicalComponentTests(unittest.TestCase):
    def compute(self, onsets=None, edges=None, grades=None, k8s=None):
        services = ["checkoutservice", "paymentservice"]
        traces = analyze_traces(trace_doc(edges or []), services)
        return compute_components(services, ranking_doc(grades or {s: 1 for s in services}),
                                  k8s or {}, traces, Topology([("checkoutservice", "paymentservice")]), onsets)

    def test_correct_edge_direction_separates_tie(self):
        # A=paymentservice, B=checkoutservice; B llama a A, por eso callers(A)=[B].
        before = self.compute()
        self.assertEqual(make_variant(before)["abstention_reason"], "TOP_PRIORITY_TIE")
        after = self.compute({"paymentservice": 10, "checkoutservice": 20})
        self.assertEqual((after["paymentservice"]["T_topology"], after["paymentservice"]["D_topology"]), (1, 1))
        self.assertEqual((after["checkoutservice"]["T_topology"], after["checkoutservice"]["D_topology"]), (0, 0))
        self.assertEqual(after["paymentservice"]["total"], 13)
        self.assertEqual(make_variant(after)["selected_service"], "paymentservice")
        reversed_onsets = self.compute({"paymentservice": 20, "checkoutservice": 10})
        self.assertEqual((reversed_onsets["paymentservice"]["T_topology"],
                          reversed_onsets["paymentservice"]["D_topology"]), (0, 1))

    def test_empty_and_omitted_onsets_match_legacy_fields(self):
        services = ["checkoutservice", "paymentservice"]
        traces = analyze_traces(trace_doc([edge()]), services)
        args = (services, ranking_doc({s: 1 for s in services}), {}, traces,
                Topology([("checkoutservice", "paymentservice")]))
        omitted = compute_components(*args)
        self.assertEqual(omitted, compute_components(*args, onsets={}))
        for service, item in omitted.items():
            expected = dict(traces["services"][service], A_metrics=1, A=1, F_k8s=0, F=0)
            expected.update(callers_checked=[] if service == "checkoutservice" else [
                {"service": "checkoutservice", "degraded_edge": True, "symptom_only": True}],
                D=int(service == "paymentservice"), total=13 if service == "paymentservice" else 10)
            self.assertEqual({k: v for k, v in item.items() if k not in
                              ("T_trace", "D_trace", "T_topology", "D_topology")}, expected)
            self.assertEqual((item["T_topology"], item["D_topology"]), (0, 0))

    def test_literal_topology_conditions(self):
        topology = Topology([("B", "A"), ("C", "A")])
        evidence = {"A": True, "B": True, "C": True, "D": False}
        for onsets, expected_t in (({"A": 10, "B": 20, "C": 30}, 1),
                                   ({"A": 10, "B": 10}, 0), ({"A": 10, "B": 5}, 0),
                                   ({"A": 10, "B": None, "C": 20}, 1), ({"A": 10}, 0), ({}, 0)):
            with self.subTest(onsets=onsets):
                result = topology_components(evidence, onsets, topology)
                self.assertEqual(result["A"], {"T_topology": expected_t, "D_topology": 1})
                self.assertEqual(result["D"], {"T_topology": 0, "D_topology": 0})
        self.assertEqual(topology_components({"A": True, "B": False}, {"A": 10, "B": 20}, topology)["A"],
                         {"T_topology": 0, "D_topology": 0})

    def test_or_preserves_trace_bits_and_caps(self):
        result = self.compute({"paymentservice": 10, "checkoutservice": 20}, edges=[edge()])
        item = result["paymentservice"]
        self.assertEqual((item["T_trace"], item["D_trace"], item["T"], item["D"]), (1, 1, 1, 1))
        self.assertEqual(item["total"], 13)
        self.assertTrue(item["callers_checked"][0]["symptom_only"])
        trace_only = self.compute({"paymentservice": 20, "checkoutservice": 10}, edges=[edge()])
        self.assertEqual((trace_only["paymentservice"]["T_trace"], trace_only["paymentservice"]["T_topology"],
                          trace_only["paymentservice"]["T"]), (1, 0, 1))

    def test_local_evidence_uses_combined_a_and_f(self):
        result = self.compute({"paymentservice": 10, "checkoutservice": 20},
                              edges=[edge(service="checkoutservice", source="frontend")],
                              grades={"paymentservice": 0, "checkoutservice": 0},
                              k8s={"services": {"paymentservice": {"f_flag": 1}}})
        self.assertEqual(result["checkoutservice"]["A_metrics"], 0)
        self.assertEqual(result["checkoutservice"]["A_trace"], 1)
        self.assertEqual((result["paymentservice"]["T_topology"], result["paymentservice"]["D_topology"]), (1, 1))


class TopologicalDiagnosisTests(TempTest):
    def setup_case(self):
        signals = {s: ["cpu"] for s in ("paymentservice", "checkoutservice")}
        args = self.case(grades={s: 1 for s in signals}, signals=signals)
        run, _, case_id = args
        self.write(run / "pilot" / case_id / "heuristic_findings_v2.json", directional_findings(signals))
        return args

    def optional_inputs(self, args):
        run, _, case_id = args
        inputs = run / "convert" / "inputs" / case_id
        table = pa.table({"time": TIMES, "paymentservice_cpu": [10, 10, 10, 20, 20, 20, 20],
                          "checkoutservice_cpu": [10, 10, 10, 10, 10, 20, 20]})
        buffer = pa.BufferOutputStream()
        pq.write_table(table, buffer)
        metrics = inputs / (case_id + "_metrics.parquet")
        manifest = inputs / (case_id + "_experiment_manifest.json")
        self.write(manifest, {"temporal_policy": POLICY})
        metrics.write_bytes(buffer.getvalue().to_pybytes())
        return metrics, manifest

    def test_present_inputs_hashes_and_diagnosis_change(self):
        args = self.setup_case()
        before = diagnose_case_mm(*args)
        self.assertEqual(before["abstention_reason"], "TOP_BAND_TIE")
        metrics, manifest = self.optional_inputs(args)
        result = diagnose_case_mm(*args)
        self.assertEqual(result["root_cause"]["service"], "paymentservice")
        self.assertEqual(result["root_cause"]["type"], "cpu")
        self.assertEqual(result["score_breakdown"]["paymentservice"]["T_topology"], 1)
        for key, path in (("metrics", metrics), ("experiment_manifest", manifest)):
            self.assertEqual(result["inputs_sha256"][key], hashlib.sha256(path.read_bytes()).hexdigest())
        self.assertEqual(result, diagnose_case_mm(*args))

    def test_missing_inputs_preserve_trace_diagnosis(self):
        args = self.case(edges=[edge()])
        result = diagnose_case_mm(*args)
        self.assertEqual(result["root_cause"]["service"], "paymentservice")
        self.assertEqual(result["root_cause"]["type"], "network_delay")
        self.assertEqual(result["root_cause"]["score"], 13)
        self.assertNotIn("metrics", result["inputs_sha256"])
        self.assertNotIn("experiment_manifest", result["inputs_sha256"])
        self.assertTrue(all(c["T_topology"] == c["D_topology"] == 0 for c in result["score_breakdown"].values()))

    def test_partial_corrupt_and_unreadable_inputs_fall_back_atomically(self):
        args = self.setup_case()
        baseline = diagnose_case_mm(*args)
        for broken in ("metrics_missing", "manifest_missing", "metrics_corrupt", "manifest_corrupt",
                       "policy_missing", "time_missing", "unreadable"):
            with self.subTest(broken=broken):
                metrics, manifest = self.optional_inputs(args)
                if broken == "metrics_missing":
                    metrics.unlink()
                elif broken == "manifest_missing":
                    manifest.unlink()
                elif broken == "metrics_corrupt":
                    metrics.write_bytes(b"not parquet")
                elif broken == "manifest_corrupt":
                    manifest.write_bytes(b"{")
                elif broken == "policy_missing":
                    self.write(manifest, {})
                elif broken == "time_missing":
                    buffer = pa.BufferOutputStream()
                    pq.write_table(pa.table({"other": [1]}), buffer)
                    metrics.write_bytes(buffer.getvalue().to_pybytes())
                if broken == "unreadable":
                    original = type(metrics).read_bytes

                    def read_bytes(path):
                        if path == metrics:
                            raise PermissionError("synthetic")
                        return original(path)

                    with patch.object(type(metrics), "read_bytes", read_bytes):
                        result = diagnose_case_mm(*args)
                else:
                    result = diagnose_case_mm(*args)
                self.assertEqual(result, baseline)

    def test_onsets_calculated_for_every_topology_candidate(self):
        args = self.setup_case()
        self.optional_inputs(args)
        with patch("b0_mm.diagnose_mm.service_onset", wraps=service_onset) as onset:
            diagnose_case_mm(*args)
        self.assertEqual([call.args[0] for call in onset.call_args_list], MM_PROFILE["topology"]["candidate_services"])
