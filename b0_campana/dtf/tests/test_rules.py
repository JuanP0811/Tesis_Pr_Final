from fractions import Fraction
import hashlib
import json
from unittest.mock import patch

import pyarrow as pa

from b0_dtf import DtfError, __version__
from b0_dtf.components import compute_components, local_components
from b0_dtf.onset import finding_directions, median, service_onset, signal_onset
from b0_dtf.profile import DTF_PROFILE, profile_sha256
from b0_dtf.topology import load_topology, topology_path, Topology
from b0_dtf.variant import make_variant
from tests.helpers import SyntheticTest


class TopologyTests(SyntheticTest):
    def test_real_declared_topology_hash_crlf_filter_and_callers(self):
        raw = topology_path().read_bytes()
        self.assertIn(b"\r\n", raw)
        self.assertEqual(hashlib.sha256(raw).hexdigest(), DTF_PROFILE["topology"]["sha256"])
        topology = load_topology()
        self.assertEqual(topology.callers("currencyservice"), ["checkoutservice", "frontend"])
        self.assertEqual(topology.callers("frontend"), [])
        excluded = {"loadgenerator", "redis-cart", "shoppingassistantservice"}
        self.assertFalse(any(s in excluded for edge in topology.edges for s in edge))
        self.assertEqual(len(topology.edges), 14)

    def test_bad_hash(self):
        bad = self.work / "bad.txt"
        bad.write_bytes(b"frontend -> currencyservice:7000\r\n")
        with self.assertRaisesRegex(DtfError, "^TOPOLOGY_HASH$"):
            load_topology(bad)

    def test_self_edges_and_duplicates_filtered(self):
        raw = b"frontend -> frontend:1\r\nfrontend -> currencyservice:1\r\nfrontend -> currencyservice:2\r\n"
        path = self.work / "topology.txt"
        path.write_bytes(raw)
        with patch.dict(DTF_PROFILE["topology"], sha256=hashlib.sha256(raw).hexdigest()):
            self.assertEqual(load_topology(path).edges, {("frontend", "currencyservice")})

    def test_profile_and_version(self):
        expected = hashlib.sha256(json.dumps(DTF_PROFILE, sort_keys=True, separators=(",", ":"),
                                            ensure_ascii=False).encode()).hexdigest()
        self.assertEqual(profile_sha256(), expected)
        self.assertEqual(__version__, "1.0.0")
        self.assertEqual(DTF_PROFILE["weights"], {"A": 10, "F": 3, "T": 2, "D": 1})


class OnsetTests(SyntheticTest):
    policy = {"reference": {"start": 0, "end": 45}, "analysis": {"start": 45, "end": 150}}

    def onset(self, values, direction="increase", times=None):
        return signal_onset(times or list(range(0, len(values) * 15, 15)), values, self.policy, direction)

    def test_increase_nonzero_mad_strict(self):
        self.assertEqual(self.onset([0., 1., 2., 4., 5., 6.]), 60)

    def test_decrease_nonzero_mad(self):
        self.assertEqual(self.onset([9., 10., 11., 7., 5., 4.], "decrease"), 60)

    def test_zero_mad_boundary_inclusive(self):
        self.assertEqual(self.onset([2., 2., 2., 3., 3.]), 45)
        self.assertIsNone(self.onset([2., 2., 2., 2.9, 2.9]))

    def test_zero_mad_decrease(self):
        self.assertEqual(self.onset([3., 3., 3., 2., 2.], "decrease"), 45)

    def test_zero_baseline_and_zero_denominator(self):
        self.assertEqual(self.onset([0., 0., 0., 0., 1., 1.]), 60)
        self.assertIsNone(self.onset([0.] * 6))

    def test_single_spike_no_onset(self):
        self.assertIsNone(self.onset([1., 1., 1., 3., 1., 1.]))

    def test_two_consecutive_and_nulls_skipped(self):
        self.assertEqual(self.onset([1., 1., 1., 3., None, float("nan"), float("inf"), 3.]), 45)

    def test_insufficient_pre(self):
        self.assertIsNone(self.onset([1., None, 1., 3., 3.]))

    def test_sorting_and_half_open_windows(self):
        times = [150, 75, 0, 45, -15, 30, 60, 15]
        values = [3., 3., 1., 1., 20., 1., 3., 1.]
        self.assertEqual(self.onset(values, times=times), 60)
        self.assertIsNone(self.onset([1., 1., 1., 3., 1., 1., 1., 1., 1., 1., 3.]))

    def test_exact_fraction_median_and_float_boundary(self):
        self.assertEqual(median([Fraction(0.1), Fraction(0.2)]),
                         (Fraction(0.1) + Fraction(0.2)) / 2)
        # Binary 0.15 is just below 3/2 * binary 0.1: exact effect < 1/5.
        self.assertIsNone(self.onset([0.1, 0.1, 0.1, 0.15, 0.15]))
        self.assertEqual(self.onset([0.1, 0.1, 0.1, 0.15000000000000002, 0.15000000000000002]), 45)

    def test_even_pre_median_and_mad(self):
        policy = {"reference": {"start": 0, "end": 60}, "analysis": {"start": 60, "end": 120}}
        self.assertEqual(signal_onset(list(range(0, 105, 15)),
                                      [0., 1., 2., 3., 4.5, 5., 5.], policy, "increase"), 75)

    def test_direction_join_eligibility_and_minimum_signals(self):
        run = self.case()
        ranking = json.loads((run / "pilot/case1/ranking_decision_v2.json").read_text())
        findings = json.loads((run / "pilot/case1/heuristic_findings_v2.json").read_text())
        entity = ranking["frozen_contract_view"]["analytical"]["complete_observed_entities"][1]
        entity["local_observations"].append({"signals": ["mem"], "finding_refs": ["mem", "down"]})
        records = findings["frozen_contract_view"]["findings"]
        for ref, direction in (("mem", "increase"), ("down", "decrease")):
            records.append({"finding_id": ref, "entity": "currencyservice", "status": "triggered",
                            "derived_values": {"direction": direction}})
        table = pa.table({"time": list(range(0, 120, 15)),
                          "currencyservice_cpu": [1., 1., 1., 1., 1., 3., 3., 3.],
                          "currencyservice_mem": [3., 3., 3., 2., 2., 6., 6., 6.]})
        self.assertEqual(service_onset("currencyservice", table, self.policy, ranking, findings), 45)
        entity["eligible"] = False
        self.assertIsNone(service_onset("currencyservice", table, self.policy, ranking, findings))

    def test_derived_refs_unchanged_untriggered_and_wrong_entity_ignored(self):
        run = self.case()
        ranking = json.loads((run / "pilot/case1/ranking_decision_v2.json").read_text())
        findings = json.loads((run / "pilot/case1/heuristic_findings_v2.json").read_text())
        entity = ranking["frozen_contract_view"]["analytical"]["complete_observed_entities"][0]
        entity["local_observations"][0]["finding_refs"] = []
        entity["local_observations"][0]["derived_refs"] = ["checkoutservice-cpu"]
        self.assertEqual(finding_directions("checkoutservice", ranking, findings), {"cpu": set(), "mem": set()})
        entity["local_observations"][0]["finding_refs"] = ["checkoutservice-cpu"]
        record = findings["frozen_contract_view"]["findings"][0]
        for change in ({"status": "not_triggered"}, {"entity": "frontend"},
                       {"derived_values": {"direction": "unchanged"}}):
            with patch.dict(record, change):
                self.assertFalse(finding_directions("checkoutservice", ranking, findings)["cpu"])


class ComponentTests(SyntheticTest):
    topology = Topology({("frontend", "checkoutservice"), ("checkoutservice", "currencyservice")})

    def components(self, onsets=None, anomalous=None, f_only=None):
        anomalous = set(anomalous if anomalous is not None else ["frontend", "checkoutservice", "currencyservice"])
        local = {s: {"A": int(s in anomalous and s != f_only), "F": int(s == f_only),
                     "local_evidence": s in anomalous or s == f_only}
                 for s in ("frontend", "checkoutservice", "currencyservice")}
        return compute_components(local, onsets or {}, self.topology)

    def test_chain_callee_first(self):
        result = self.components({"currencyservice": 45, "checkoutservice": 60, "frontend": 75})
        self.assertEqual((result["currencyservice"]["T"], result["currencyservice"]["D"]), (1, 1))

    def test_isolated_anomaly(self):
        result = self.components({"currencyservice": 45}, ["currencyservice"])["currencyservice"]
        self.assertEqual((result["T"], result["D"]), (0, 0))

    def test_caller_earlier(self):
        result = self.components({"currencyservice": 60, "checkoutservice": 45})["currencyservice"]
        self.assertEqual((result["T"], result["D"]), (0, 1))

    def test_equal_onset_strict(self):
        result = self.components({"currencyservice": 45, "checkoutservice": 45})["currencyservice"]
        self.assertEqual((result["T"], result["D"]), (0, 1))

    def test_non_anomalous_callers(self):
        result = self.components({"currencyservice": 45, "checkoutservice": 60}, ["currencyservice"])
        self.assertEqual((result["currencyservice"]["T"], result["currencyservice"]["D"]), (0, 0))

    def test_f_only_with_anomalous_caller_no_onset(self):
        result = self.components({"checkoutservice": 60}, ["checkoutservice"], "currencyservice")["currencyservice"]
        self.assertEqual((result["A"], result["F"], result["T"], result["D"]), (0, 1, 0, 1))

    def test_no_local_evidence(self):
        result = self.components({"currencyservice": 45, "checkoutservice": 60}, ["checkoutservice"])
        self.assertEqual((result["currencyservice"]["T"], result["currencyservice"]["D"]), (0, 0))

    def test_no_callers(self):
        result = self.components({"frontend": 45})["frontend"]
        self.assertEqual((result["T"], result["D"]), (0, 0))

    def test_all_defined_callers_and_undefined_ignored(self):
        local = {s: {"A": 1, "F": 0, "local_evidence": True} for s in ("x", "y", "z")}
        topology = Topology({("x", "z"), ("y", "z")})
        result = compute_components(local, {"x": 60, "z": 45}, topology)["z"]
        self.assertEqual((result["T"], result["D"]), (1, 1))
        self.assertEqual(result["callers_with_evidence"], ["x", "y"])
        self.assertEqual(compute_components(local, {"x": 60, "y": 30, "z": 45}, topology)["z"]["T"], 0)

    def test_local_max_eligible_none_and_f_cap(self):
        def entity(a, eligible=True):
            return {"candidate_service": {"raw_names": ["currencyservice"]}, "eligible": eligible,
                    "components": {"A": {"value": a}}}
        ranking = {"frozen_contract_view": {"analytical": {"complete_observed_entities":
                   [entity(None), entity(1), entity(2), entity(3, False)]}}}
        result = local_components(["currencyservice", "frontend"], ranking,
                                  {"services": {"currencyservice": {"f_flag": 2}}})
        self.assertEqual(result["currencyservice"], {"A": 2, "F": 1, "local_evidence": True})
        self.assertEqual(result["frontend"], {"A": 0, "F": 0, "local_evidence": False})

    def test_weights_break_tie_without_arbitrary_tie_breaker(self):
        detail = self.components({"currencyservice": 45, "checkoutservice": 60},
                                 ["currencyservice", "checkoutservice"])
        variant = make_variant(detail, ["currencyservice", "checkoutservice"])
        self.assertEqual(variant["selected_service"], "currencyservice")
        self.assertEqual([b["score"] for b in variant["bands"]], [13, 10])
        for item in detail.values():
            self.assertEqual(10 * item["A"] + 3 * item["F"] + 2 * item["T"] + item["D"], item["total"])
        tied = make_variant({"a": {"total": 10}, "z": {"total": 10}}, ["z", "a"])
        self.assertIsNone(tied["selected_service"])
        self.assertEqual(tied["abstention_reason"], "TOP_PRIORITY_TIE")

    def test_empty_variant(self):
        result = make_variant({"a": {"total": 0}}, ["a"])
        self.assertEqual(result["unranked"], ["a"])
        self.assertEqual(result["abstention_reason"], "NO_ELIGIBLE_CANDIDATE")

    def test_d_weight_alone_separates_equal_a_f(self):
        detail = self.components({}, ["currencyservice", "checkoutservice"])
        result = make_variant(detail, ["currencyservice", "checkoutservice"])
        self.assertEqual([b["score"] for b in result["bands"]], [11, 10])
        self.assertEqual(result["selected_service"], "currencyservice")

    def test_t_weight_alone_separates_equal_a_f_d(self):
        detail = self.components({"frontend": 30, "checkoutservice": 60, "currencyservice": 45})
        result = make_variant(detail, ["currencyservice", "checkoutservice"])
        self.assertEqual([b["score"] for b in result["bands"]], [13, 11])
        self.assertEqual(result["selected_service"], "currencyservice")
