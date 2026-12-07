"""All inputs are built here; no external datasets are consulted."""

import ast
import copy
import hashlib
import io
import json
from pathlib import Path
import runpy
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from unittest.mock import patch

from b0_combine import CombineError, RULES_PROFILE, canonical_json, profile_sha256
from b0_combine.bands import make_bands, unranked
from b0_combine.cli import main
from b0_combine.combine import build_prediction, combine
from b0_combine.scoring import score_variant


ROOT = Path(__file__).resolve().parents[1]


def ranking(rows):
    """rows: (raw name, score, eligible); build source-level bands independently."""
    entities = []
    for index, (name, score, eligible) in enumerate(rows):
        cid = "candidate-" + str(index)
        entity = {"candidate_id": cid,
                  "candidate_service": {"candidate_id": cid, "raw_names": [name]},
                  "eligible": eligible, "heuristic_score": score,
                  "rank_min": None, "rank_max": None,
                  "status": "rankable" if eligible else "no_trigger",
                  "components": {key: {"value": None, "contribution": 0,
                                       "status": "unavailable"} for key in "AFTD"},
                  "tie_group_id": None}
        entities.append(entity)
    groups = []
    start = 1
    for score in sorted({e["heuristic_score"] for e in entities if e["eligible"]}, reverse=True):
        members = [e for e in entities if e["eligible"] and e["heuristic_score"] == score]
        end = start + len(members) - 1
        gid = "group-" + str(start)
        groups.append({"anchor_score": score, "candidate_refs": [e["candidate_id"] for e in members],
                       "rank_min": start, "rank_max": end, "tie_group_id": gid})
        for entity in members:
            entity.update(rank_min=start, rank_max=end, tie_group_id=gid)
        start = end + 1
    analytical = {"complete_observed_entities": entities, "tie_groups": groups,
                  "ranked_candidates": [copy.deepcopy(e) for e in entities if e["eligible"]],
                  "selected_service": None, "abstention_reason": None, "top_k": 3}
    return {"frozen_contract_view": {"analytical": analytical}}


def k8s(flags):
    return {"rules_version": "synthetic-1", "profile_sha256": "0" * 64,
            "window": {}, "inputs_sha256": {}, "caveats": [],
            "services": {name: {"f_flag": flag,
                                "f_status": "evidence" if flag else "no_evidence",
                                "corroborated_by_events": False,
                                **{"K" + str(i): {} for i in range(1, 6)}}
                         for name, flag in flags.items()}}


class BandsTests(unittest.TestCase):
    def test_ties_and_zero(self):
        scores = {"z": 0, "b": 30, "a": 30, "c": 3, "d": 0}
        self.assertEqual(make_bands(scores), [
            {"rank_min": 1, "rank_max": 2, "score": 30, "services": ["a", "b"]},
            {"rank_min": 3, "rank_max": 3, "score": 3, "services": ["c"]}])
        self.assertEqual(unranked(scores), ["d", "z"])

    def test_empty(self):
        self.assertEqual(make_bands({}), [])
        self.assertEqual(make_bands({"a": 0}), [])


class CombineTests(unittest.TestCase):
    def test_max_eligible_and_duplicate_notice(self):
        result = combine(ranking([("a", 10, True), ("a", 30, True),
                                  ("a", 36, False)]), k8s({}))
        self.assertEqual(result["b0_core"]["bands"][0]["score"], 30)
        self.assertEqual(result["b0_core"]["n_services"], 1)
        self.assertEqual(result["duplicate_eligible_names"], ["a"])

    def test_zero_core_becomes_three(self):
        result = combine(ranking([("a", 0, False)]), k8s({"a": 1, "b": 0}))
        self.assertEqual(result["b0_core"]["bands"], [])
        self.assertEqual(result["b0_k8s"]["bands"], [
            {"rank_min": 1, "rank_max": 1, "score": 3, "services": ["a"]}])
        self.assertEqual(result["b0_k8s"]["unranked"], ["b"])

    def test_thirty_becomes_thirty_three(self):
        result = combine(ranking([("a", 30, True)]), k8s({"a": 1}))
        self.assertEqual(result["b0_core"]["bands"][0]["score"], 30)
        self.assertEqual(result["b0_k8s"]["bands"][0]["score"], 33)
        self.assertEqual(RULES_PROFILE["f_cap"], 1)

    def test_corrupt_flags_rejected(self):
        for flag in (2, -1, True, 1.0, "1", None):
            with self.subTest(flag=flag), self.assertRaisesRegex(CombineError, "INVALID_F_FLAG"):
                combine(ranking([]), k8s({"a": flag}))

    def test_consistent_source_bands(self):
        result = combine(ranking([("b", 30, True), ("a", 30, True),
                                  ("c", 3, True), ("d", 0, False)]), k8s({}))
        self.assertEqual(result["b0_core"]["bands"], [
            {"rank_min": 1, "rank_max": 2, "score": 30, "services": ["a", "b"]},
            {"rank_min": 3, "rank_max": 3, "score": 3, "services": ["c"]}])
        self.assertEqual(result["duplicate_eligible_names"], [])

    def test_inconsistent_source_bands(self):
        source = ranking([("a", 30, True)])
        source["frozen_contract_view"]["analytical"]["tie_groups"][0]["rank_max"] = 2
        with self.assertRaisesRegex(CombineError, "^CORE_CONSISTENCY$"):
            combine(source, k8s({}))

    def test_ranked_candidates_fallback(self):
        source = ranking([("a", 30, True), ("b", 3, True)])
        analytical = source["frozen_contract_view"]["analytical"]
        del analytical["tie_groups"]
        self.assertEqual(combine(analytical, k8s({}))["b0_core"]["n_ranked"], 2)
        analytical["ranked_candidates"][0]["rank_min"] = 2
        with self.assertRaisesRegex(CombineError, "CORE_CONSISTENCY"):
            combine({"analytical": analytical}, k8s({}))

    def test_complete_tie_groups_beyond_top_k(self):
        source = ranking([(name, score, True) for name, score in
                          [("a", 30), ("b", 20), ("c", 10), ("d", 3)]])
        source["frozen_contract_view"]["analytical"]["ranked_candidates"] = []
        self.assertEqual(combine(source, k8s({}))["b0_core"]["n_ranked"], 4)

    def test_duplicate_skips_strict_consistency(self):
        source = ranking([("a", 30, True), ("a", 10, True)])
        source["frozen_contract_view"]["analytical"]["tie_groups"] = []
        source["frozen_contract_view"]["analytical"]["ranked_candidates"] = []
        self.assertEqual(combine(source, k8s({}))["duplicate_eligible_names"], ["a"])

    def test_selection_and_abstention(self):
        for rows, selected, reason in [([], None, "NO_ELIGIBLE_CANDIDATE"),
                                      ([("a", 3, True)], "a", None),
                                      ([("a", 3, True), ("b", 3, True)], None, "TOP_PRIORITY_TIE")]:
            with self.subTest(rows=rows):
                result = combine(ranking(rows), k8s({}))
                for key in ("b0_core", "b0_k8s"):
                    self.assertEqual(result[key]["selected_service"], selected)
                    self.assertEqual(result[key]["abstention_reason"], reason)

    def test_prediction_deterministic_and_restricted(self):
        source = ranking([("a", 30, True), ("b", 0, False)])
        rules = k8s({"c": 1, "a": 0})
        before = copy.deepcopy((source, rules))
        prediction = build_prediction("case-1", source, rules, {"input": "f" * 64})
        first = canonical_json(prediction).encode("utf-8")
        rules["services"] = dict(reversed(list(rules["services"].items())))
        source["frozen_contract_view"]["analytical"]["complete_observed_entities"].reverse()
        second = canonical_json(build_prediction("case-1", source, rules, {"input": "f" * 64})).encode("utf-8")
        self.assertEqual(first, second)
        self.assertEqual(prediction["prediction_version"], "1.0.0")
        self.assertEqual(prediction["inputs_sha256"], {"input": "f" * 64})
        self.assertEqual(prediction["f_flags"]["b"], {"f_flag": 0, "f_status": "not_assessable"})
        self.assertEqual(prediction["fault_family_hypothesis"], "unknown")
        self.assertEqual(prediction["mechanism_claim_status"], "not_established")
        for forbidden in ("Chaos", "ground", "truth"):
            self.assertNotIn(forbidden, first.decode("utf-8"))
        self.assertEqual(before[0]["frozen_contract_view"]["analytical"]["complete_observed_entities"][0]["candidate_id"], "candidate-0")

    def test_inputs_not_mutated(self):
        source, rules = ranking([("a", 30, True)]), k8s({"a": 1})
        original = copy.deepcopy((source, rules))
        build_prediction("case-1", source, rules, {})
        self.assertEqual((source, rules), original)

    def test_profile_hash(self):
        canonical = b'{"f_cap":1,"tie_margin":0,"weights":{"A":10,"D":1,"F":3,"T":2}}'
        self.assertEqual(profile_sha256(), hashlib.sha256(canonical).hexdigest())


class ScoringTests(unittest.TestCase):
    def variant(self, rows):
        return combine(ranking(rows), k8s({}))["b0_core"]

    def test_unique_first(self):
        scores = score_variant(self.variant([("a", 30, True)]), "a")
        self.assertEqual(scores, {"top_band_hit": True, "top_band_size": 1,
                                  "top1_strict": True, "top3_optimistic": True,
                                  "top3_pessimistic": True, "expected_rank": 1.0,
                                  "mrr_expected": 1.0, "abstained": False})

    def test_three_way_first(self):
        result = score_variant(self.variant([(n, 30, True) for n in "abc"]), "b")
        self.assertEqual(result["top_band_size"], 3)
        self.assertTrue(result["top_band_hit"])
        self.assertFalse(result["top1_strict"])
        self.assertTrue(result["top3_pessimistic"])
        self.assertEqual(result["expected_rank"], 2)
        self.assertEqual(result["mrr_expected"], 0.5)
        self.assertTrue(result["abstained"])

    def test_second_band_straddles_third_place(self):
        rows = [("a", 30, True)] + [(n, 3, True) for n in "bcd"]
        result = score_variant(self.variant(rows), "b")
        self.assertFalse(result["top_band_hit"])
        self.assertFalse(result["top1_strict"])
        self.assertTrue(result["top3_optimistic"])
        self.assertFalse(result["top3_pessimistic"])
        self.assertEqual(result["expected_rank"], 3)
        self.assertEqual(result["mrr_expected"], 1 / 3)
        self.assertFalse(result["abstained"])

    def test_unranked(self):
        rows = [("a", 30, True), ("b", 3, True), ("c", 0, False), ("d", 0, False)]
        result = score_variant(self.variant(rows), "c")
        self.assertEqual(result["expected_rank"], 3.5)
        self.assertEqual(result["mrr_expected"], 2 / 7)
        self.assertFalse(result["top_band_hit"])
        self.assertFalse(result["top3_optimistic"])
        self.assertFalse(result["top3_pessimistic"])

    def test_no_bands(self):
        result = score_variant(self.variant([("a", 0, False), ("b", 0, False)]), "a")
        self.assertEqual(result["expected_rank"], 1.5)
        self.assertEqual(result["mrr_expected"], 2 / 3)
        self.assertEqual(result["top_band_size"], 0)
        self.assertTrue(result["abstained"])

    def test_unknown(self):
        with self.assertRaisesRegex(CombineError, "^TRUE_SERVICE_NOT_IN_UNIVERSE$"):
            score_variant(self.variant([("a", 3, True)]), "missing")


class CliTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(dir=ROOT, prefix="synthetic-")
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name)

    def write(self, name, data):
        path = self.directory / name
        path.write_bytes(canonical_json(data).encode("utf-8"))
        return path

    def args(self, output):
        return ["combine", "--pilot-dir", str(self.directory), "--k8s-json",
                str(self.directory / "k8s.json"), "--case-id", "case-1", "--out", str(output)]

    def test_combine_create_only_and_hashes(self):
        source = self.write("ranking_decision_v2.json", ranking([("a", 30, True)]))
        rules = self.write("k8s.json", k8s({"a": 1}))
        output = self.directory / "case-1.prediction.json"
        self.assertEqual(main(self.args(output)), 0)
        first = output.read_bytes()
        document = json.loads(first)
        self.assertEqual(document["inputs_sha256"], {
            "ranking_decision_v2": hashlib.sha256(source.read_bytes()).hexdigest(),
            "k8s": hashlib.sha256(rules.read_bytes()).hexdigest()})
        with redirect_stderr(io.StringIO()), patch("b0_combine.cli._load", side_effect=AssertionError("unexpected read")):
            self.assertEqual(main(self.args(output)), 2)
        self.assertEqual(output.read_bytes(), first)
        second = self.directory / "second.prediction.json"
        self.assertEqual(main(self.args(second)), 0)
        self.assertEqual(first, second.read_bytes())

    def test_missing_parent_is_not_created(self):
        output = self.directory / "missing" / "out.json"
        with redirect_stderr(io.StringIO()):
            self.assertEqual(main(self.args(output)), 2)
        self.assertFalse(output.parent.exists())

    def test_module_entrypoint_create_only(self):
        self.write("ranking_decision_v2.json", ranking([("a", 30, True)]))
        self.write("k8s.json", k8s({"a": 1}))
        output = self.directory / "case-1.prediction.json"
        for expected in (0, 2):
            with self.subTest(exit_code=expected), patch.object(sys, "argv", ["b0_combine"] + self.args(output)):
                with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as raised:
                    runpy.run_module("b0_combine", run_name="__main__")
                self.assertEqual(raised.exception.code, expected)

    def test_aggregate_missing_extra_order_and_only_prediction_files(self):
        for case in ("case-z", "case-a"):
            self.write(case + ".prediction.json", build_prediction(case, ranking([]), k8s({}), {}))
        self.write("ignored.json", {"invalid": "not a prediction"})
        output = self.directory / "aggregate.json"
        args = ["aggregate", "--predictions-dir", str(self.directory),
                "--expected-cases", "case-a,case-b", "--out", str(output)]
        self.assertEqual(main(args), 0)
        data = json.loads(output.read_bytes())
        self.assertEqual([p["case_id"] for p in data["predictions"]], ["case-a", "case-z"])
        self.assertEqual(data["missing_cases"], ["case-b"])
        self.assertEqual(data["extra_cases"], ["case-z"])
        with redirect_stderr(io.StringIO()):
            self.assertEqual(main(args), 2)

    def test_duplicate_case_id_rejected(self):
        prediction = build_prediction("same", ranking([]), k8s({}), {})
        self.write("one.prediction.json", prediction)
        self.write("two.prediction.json", prediction)
        output = self.directory / "aggregate.json"
        with redirect_stderr(io.StringIO()):
            self.assertEqual(main(["aggregate", "--predictions-dir", str(self.directory),
                                   "--expected-cases", "same", "--out", str(output)]), 2)
        self.assertFalse(output.exists())

    def test_invalid_json_has_no_output(self):
        self.write("ranking_decision_v2.json", ranking([]))
        (self.directory / "k8s.json").write_bytes(b"{")
        output = self.directory / "out.prediction.json"
        with redirect_stderr(io.StringIO()):
            self.assertEqual(main(self.args(output)), 2)
        self.assertFalse(output.exists())

    def test_exclusive_open_race_is_not_overwritten(self):
        self.write("ranking_decision_v2.json", ranking([]))
        self.write("k8s.json", k8s({}))
        output = self.directory / "out.prediction.json"
        def competing_writer(value):
            output.write_bytes(b"competitor")
            return canonical_json(value)
        with patch("b0_combine.cli.canonical_json", side_effect=competing_writer), redirect_stderr(io.StringIO()):
            self.assertEqual(main(self.args(output)), 2)
        self.assertEqual(output.read_bytes(), b"competitor")


class SourceInspectionTests(unittest.TestCase):
    def test_a6_imports_and_io_sites(self):
        forbidden = {"socket", "urllib", "http", "subprocess"}
        io_sites = []
        for path in sorted((ROOT / "b0_combine").glob("*.py")):
            source = path.read_text(encoding="utf-8")
            tree = ast.parse(source)
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        self.assertNotIn(alias.name.split(".")[0], forbidden)
                        self.assertIn(alias.name.split(".")[0], sys.stdlib_module_names)
                elif isinstance(node, ast.ImportFrom):
                    self.assertNotIn((node.module or "").split(".")[0], forbidden)
                    if node.level == 0:
                        self.assertIn(node.module.split(".")[0], sys.stdlib_module_names)
                if isinstance(node, ast.Call):
                    name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
                    if name in {"open", "read_bytes", "read_text", "write_bytes", "write_text"}:
                        io_sites.append((path.name, name))
            if path.name == "cli.py":
                self.assertIn('"ranking_decision_v2.json"', source)
                self.assertIn('"*.prediction.json"', source)
        self.assertEqual(sorted(io_sites), [("cli.py", "open"), ("cli.py", "read_bytes")])

    def test_only_designated_input_files_are_read(self):
        with tempfile.TemporaryDirectory(dir=ROOT, prefix="synthetic-") as name:
            directory = Path(name)
            source = directory / "ranking_decision_v2.json"
            rules = directory / "k8s.json"
            source.write_text(canonical_json(ranking([])), encoding="utf-8")
            rules.write_text(canonical_json(k8s({})), encoding="utf-8")
            reads = []
            original = Path.read_bytes
            def tracked(path):
                reads.append(path)
                return original(path)
            with patch.object(Path, "read_bytes", tracked):
                self.assertEqual(main(["combine", "--pilot-dir", str(directory), "--k8s-json", str(rules),
                                       "--case-id", "case-1", "--out", str(directory / "out.prediction.json")]), 0)
            self.assertEqual(reads, [source, rules])


if __name__ == "__main__":
    unittest.main()
