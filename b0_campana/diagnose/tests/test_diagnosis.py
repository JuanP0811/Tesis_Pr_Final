from copy import deepcopy
import hashlib
import json
import unittest

from b0_diagnose import DiagnoseError, __version__
from b0_diagnose.diagnose import diagnose_case
from b0_diagnose.freeze import canonical_json
from b0_diagnose.rules import RULES_PROFILE, profile_sha256, type_evidence
from b0_diagnose.scoring import normalize_true_type, score_diagnosis
from tests.fixtures import case, entity, finding, observation


def run_case(documents):
    return diagnose_case("synthetic-case", *documents, {"prediction": "a" * 64})


class DiagnosisTests(unittest.TestCase):
    def assert_type(self, documents, kind, basis, secondary=None):
        result = run_case(documents)
        self.assertEqual(result["status"], "diagnosed")
        self.assertEqual(result["root_cause"]["type"], kind)
        self.assertEqual(result["root_cause"]["type_basis"], basis)
        self.assertEqual(result["root_cause"]["secondary_types"], secondary or [])
        return result

    def test_profile_and_version(self):
        self.assertEqual(__version__, "1.0.0")
        raw = json.dumps(RULES_PROFILE, sort_keys=True, separators=(",", ":"),
                         ensure_ascii=False, allow_nan=False).encode("utf-8")
        self.assertEqual(profile_sha256(), hashlib.sha256(raw).hexdigest())

    def test_oom(self):
        evidence = {"terminations": [{"pod": "p", "container": "c", "reason": "OOMKilled", "exit_code": 137}]}
        result = self.assert_type(case(active={"K2": evidence}), "oom_killed", ["K2"])
        self.assertEqual(result["root_cause"]["findings"]["k8s"][0]["evidence"], evidence)
        self.assertIn("K2", result["statement"])

    def test_oom_memory(self):
        self.assert_type(case(signals=["mem"], active={"K2": {"terminations": [{"reason": "OOMKilled"}]}}),
                         "oom_killed", ["K2"], ["memory"])

    def test_crashloop_k3(self):
        self.assert_type(case(active={"K3": {"waiting": [{"reason": "CrashLoopBackOff"}]}}),
                         "crash_loop", ["K3"])

    def test_crashloop_k1(self):
        self.assert_type(case(active={"K1": {"restarts_pre": 0, "restarts_post": 2, "pods": ["p"]}}),
                         "crash_loop", ["K1"])

    def test_crashloop_k2_error(self):
        self.assert_type(case(active={"K2": {"terminations": [{"reason": "Error", "exit_code": 1}]}}),
                         "crash_loop", ["K2"])

    def test_all_crashloop_citations(self):
        self.assert_type(case(active={"K1": {}, "K2": {"terminations": [{"reason": "Error"}]}, "K3": {}}),
                         "crash_loop", ["K1", "K2", "K3"])

    def test_oom_restart_precedence(self):
        result = self.assert_type(case(active={"K1": {}, "K2": {"terminations": [{"reason": "OOMKilled"}]}}),
                                  "oom_killed", ["K2"], ["crash_loop"])
        self.assertEqual([r["rule"] for r in result["root_cause"]["findings"]["k8s"]], ["K1", "K2"])

    def test_memory(self):
        self.assert_type(case(signals=["mem"]), "memory", ["V2.LA.NATIVE_SHIFT[mem]"])

    def test_cpu(self):
        self.assert_type(case(signals=["cpu"]), "cpu", ["V2.LA.NATIVE_SHIFT[cpu]"])

    def test_memory_cpu_precedence(self):
        self.assert_type(case(signals=["cpu", "mem"]), "memory", ["V2.LA.NATIVE_SHIFT[mem]"], ["cpu"])

    def test_k4_only(self):
        evidence = {"unready_pre": 0, "unready_post": 3, "samples_pre": 4, "samples_post": 4}
        docs = case(active={"K4": evidence})
        self.assertEqual(docs[3]["variants"]["b0_k8s"]["bands"][0]["score"], 3)
        result = run_case(docs)
        self.assertEqual(result["status"], "localized_only")
        self.assertEqual(result["abstention_reason"], "NO_TYPE_EVIDENCE")
        self.assertIsNone(result["root_cause"]["type"])
        self.assertEqual(result["root_cause"]["findings"]["k8s"][0]["evidence"], evidence)

    def test_k5_only_and_non_triggered(self):
        docs = case(active={"K5": {"events": [{"reason": "Unhealthy", "count": 2}]}})
        docs[2]["services"]["svc-z"]["K4"]["status"] = "not_assessable"
        result = run_case(docs)
        self.assertEqual(result["status"], "localized_only")
        self.assertEqual(result["root_cause"]["findings"]["k8s_not_triggered"], [
            {"rule": "K1", "status": "not_triggered"}, {"rule": "K2", "status": "not_triggered"},
            {"rule": "K3", "status": "not_triggered"}, {"rule": "K4", "status": "not_assessable"}])

    def test_tie_never_selects(self):
        docs = case(services=("z-source", "a-symptom"), signals=["cpu"])
        docs[3]["variants"]["b0_k8s"]["selected_service"] = "a-symptom"
        result = run_case(docs)
        self.assertEqual(result["status"], "abstained")
        self.assertEqual(result["abstention_reason"], "TOP_BAND_TIE")
        self.assertIsNone(result["root_cause"])
        self.assertEqual(result["top_band_services"], ["z-source", "a-symptom"])
        self.assertEqual([c["service"] for c in result["candidates"]], ["z-source", "a-symptom"])
        self.assertTrue(all(c["findings"]["metrics"] for c in result["candidates"]))

    def test_no_bands(self):
        result = run_case(case(services=()))
        self.assertEqual(result["abstention_reason"], "NO_ELIGIBLE_CANDIDATE")
        self.assertEqual(result["status"], "abstained")
        self.assertIsNone(result["root_cause"])
        self.assertEqual(result["candidates"], [])

    def test_alternatives_and_unranked(self):
        docs = case(signals=["cpu"])
        variant = docs[3]["variants"]["b0_k8s"]
        variant["bands"].append({"rank_min": 2, "rank_max": 3, "score": 1, "services": ["s-b", "s-a"]})
        variant["unranked"] = ["s-c"]
        result = run_case(docs)
        self.assertEqual(result["alternatives"], [
            {"service": "s-b", "score": 1, "rank_min": 2, "rank_max": 3},
            {"service": "s-a", "score": 1, "rank_min": 2, "rank_max": 3}])
        self.assertEqual(result["unranked_services"], ["s-c"])

    def test_metric_join_rationals_sort_and_triggered(self):
        docs = case(signals=["mem", "cpu", "latency"])
        records = docs[1]["frozen_contract_view"]["findings"]
        records[0]["derived_values"]["mad_ratio"] = None
        records.append(finding("svc-z", "finding-v2-inactive", "not_triggered"))
        records.append(finding("other-service", "finding-v2-other"))
        result = run_case(docs)
        metrics = result["root_cause"]["findings"]["metrics"]
        self.assertEqual([m["signals"] for m in metrics], [["cpu"], ["latency"], ["mem"]])
        self.assertTrue(metrics[-1]["finding_id"].endswith("-0"))
        self.assertEqual(metrics[-1]["symmetric_effect"], 0.666667)
        self.assertEqual(metrics[-1]["reference"], 1.5)
        self.assertEqual(metrics[-1]["analysis"], 4.5)
        self.assertIsNone(metrics[-1]["mad_ratio"])
        self.assertEqual(metrics[0]["mad_ratio"], 7 / 3)
        self.assertEqual(metrics[0]["supporting_post_blocks"], 4)
        self.assertFalse(metrics[0]["zero_mad_fallback"])

    def test_unmapped_signal_is_finding_only(self):
        result = run_case(case(signals=["latency"]))
        self.assertEqual(result["status"], "localized_only")
        self.assertEqual(result["root_cause"]["findings"]["metrics"][0]["signals"], ["latency"])

    def test_input_inconsistent(self):
        docs = case()
        docs[3]["variants"]["b0_k8s"]["bands"][0]["services"] = ["unknown"]
        with self.assertRaisesRegex(DiagnoseError, "^INPUT_INCONSISTENT$"):
            run_case(docs)

    def test_known_in_either_source(self):
        docs = case(signals=["mem"])
        docs[2]["services"] = {}
        self.assert_type(docs, "memory", ["V2.LA.NATIVE_SHIFT[mem]"])
        docs = case(active={"K1": {}})
        docs[0]["frozen_contract_view"]["analytical"]["complete_observed_entities"] = []
        self.assert_type(docs, "crash_loop", ["K1"])

    def test_duplicate_metrics_logs_entity(self):
        docs = case(signals=["mem"])
        entities = docs[0]["frozen_contract_view"]["analytical"]["complete_observed_entities"]
        entities.insert(0, entity("svc-z", [observation("logs", "finding-v2-log")]))
        docs[1]["frozen_contract_view"]["findings"].append(finding("svc-z", "finding-v2-log"))
        self.assert_type(docs, "memory", ["V2.LA.NATIVE_SHIFT[mem]"])

    def test_ineligible_and_non_triggered_do_not_type(self):
        docs = case(signals=["mem"])
        docs[0]["frozen_contract_view"]["analytical"]["complete_observed_entities"][0]["eligible"] = False
        self.assertEqual(run_case(docs)["status"], "localized_only")
        docs = case(signals=["cpu"])
        docs[1]["frozen_contract_view"]["findings"][0]["status"] = "not_triggered"
        self.assertEqual(run_case(docs)["status"], "localized_only")

    def test_derived_refs_never_join(self):
        docs = case(signals=["mem"])
        obs = docs[0]["frozen_contract_view"]["analytical"]["complete_observed_entities"][0]["local_observations"][0]
        obs["derived_refs"] = obs["finding_refs"]
        obs["finding_refs"] = ["unrelated"]
        self.assertEqual(run_case(docs)["status"], "localized_only")

    def test_no_mutation_and_byte_determinism(self):
        docs = case(signals=["cpu", "mem"], active={"K1": {}})
        before = deepcopy(docs)
        first = canonical_json(run_case(docs)).encode("utf-8")
        second = canonical_json(run_case(docs)).encode("utf-8")
        self.assertEqual(first, second)
        self.assertEqual(docs, before)

    def test_no_messages_or_forbidden_fragments(self):
        docs = case(signals=["mem"], active={"K5": {"events": [
            {"reason": "Unhealthy", "count": 1, "message": "PRIVATE-EVENT-TEXT"}],
            "message": "PRIVATE-RULE-TEXT"}})
        docs[1]["frozen_contract_view"]["findings"][0]["explanation"] = "PRIVATE-LOG-TEXT"
        text = canonical_json(run_case(docs))
        for fragment in ["Chaos", "ground", "truth", "PRIVATE-EVENT-TEXT", "PRIVATE-RULE-TEXT", "PRIVATE-LOG-TEXT"]:
            self.assertNotIn(fragment.casefold(), text.casefold())

    def test_forbidden_dynamic_content_rejected(self):
        with self.assertRaisesRegex(DiagnoseError, "INPUT_INCONSISTENT"):
            run_case(case(services=("Chaos-service",)))

    def test_type_evidence_lists_all(self):
        docs = case(signals=["mem", "cpu"], active={"K1": {}, "K2": {"terminations": [{"reason": "OOMKilled"}]}})
        evidence = type_evidence("svc-z", *docs[:3])
        self.assertEqual(list(evidence["type_evidence"]), ["oom_killed", "crash_loop", "memory", "cpu"])


class ScoringTests(unittest.TestCase):
    def test_normalize_four_and_unknown(self):
        for given, expected in [("oom", "oom_killed"), ("crashloop", "crash_loop"),
                                ("cpu", "cpu"), ("memory", "memory")]:
            self.assertEqual(normalize_true_type(given), expected)
        with self.assertRaisesRegex(DiagnoseError, "^UNKNOWN_TRUE_TYPE$"):
            normalize_true_type("unknown")

    def test_service_type_and_strict(self):
        diagnosis = run_case(case(signals=["cpu"]))
        hit = score_diagnosis(diagnosis, "svc-z", "cpu")
        self.assertEqual(hit, {"status": "diagnosed", "service_hit": True, "type_hit": True,
                               "strict_hit": True, "abstained": False,
                               "candidate_hit": False, "candidate_type_hit": False})
        wrong_type = score_diagnosis(diagnosis, "svc-z", "memory")
        self.assertTrue(wrong_type["service_hit"])
        self.assertFalse(wrong_type["type_hit"])
        self.assertFalse(wrong_type["strict_hit"])
        wrong_service = score_diagnosis(diagnosis, "other", "cpu")
        self.assertFalse(wrong_service["service_hit"])
        self.assertFalse(wrong_service["type_hit"])

    def test_localized_only(self):
        score = score_diagnosis(run_case(case()), "svc-z", "memory")
        self.assertTrue(score["service_hit"])
        self.assertFalse(score["type_hit"])
        self.assertFalse(score["strict_hit"])

    def test_tie_candidate(self):
        diagnosis = run_case(case(services=("z-source", "a-symptom"), signals=["mem"]))
        score = score_diagnosis(diagnosis, "z-source", "memory")
        self.assertTrue(score["abstained"])
        self.assertTrue(score["candidate_hit"])
        self.assertTrue(score["candidate_type_hit"])
        self.assertFalse(score["strict_hit"])
        self.assertFalse(score["service_hit"])
        self.assertFalse(score_diagnosis(diagnosis, "z-source", "cpu")["candidate_type_hit"])
        self.assertFalse(score_diagnosis(diagnosis, "absent", "memory")["candidate_hit"])

    def test_empty_abstention(self):
        score = score_diagnosis(run_case(case(services=())), "svc-z", "cpu")
        self.assertTrue(score["abstained"])
        self.assertFalse(score["candidate_hit"])
        self.assertFalse(score["strict_hit"])
