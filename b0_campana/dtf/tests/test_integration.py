import ast
from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
import hashlib
import io
import json
from pathlib import Path
import runpy
import shutil
import sys
from unittest.mock import patch

from b0_dtf import DtfError
from b0_dtf import freeze
from b0_dtf.diagnose_dtf import diagnose_case_dtf, sibling_diagnose
from b0_dtf.freeze import canonical_json, create_freeze, file_sha256, read_json, verify_freeze
from b0_dtf.onset import finding_directions
from b0_dtf.profile import DTF_PROFILE
from b0_dtf.topology import topology_path
from tests.helpers import SyntheticTest


class DiagnosisTests(SyntheticTest):
    def test_real_sibling_called_unchanged_and_prediction_copied(self):
        run = self.case()
        source = Path(sibling_diagnose.__file__)
        before = file_sha256(source)
        prediction_path = run / "predictions/case1.prediction.json"
        input_bytes = prediction_path.read_bytes()
        with patch.object(sibling_diagnose, "diagnose_case", wraps=sibling_diagnose.diagnose_case) as called:
            result = diagnose_case_dtf(run, "case1")
        called.assert_called_once()
        passed_prediction = called.call_args.args[4]
        self.assertEqual(passed_prediction["variants"]["b0_core"], {"preserved": True})
        self.assertEqual(passed_prediction["variants"]["b0_k8s"]["selected_service"], "currencyservice")
        self.assertEqual(prediction_path.read_bytes(), input_bytes)
        self.assertEqual(file_sha256(source), before)
        self.assertEqual(result["diagnosis_variant"], "b0_dtf")
        self.assertEqual(result["status"], "diagnosed")
        self.assertEqual(result["root_cause"]["service"], "currencyservice")
        self.assertEqual(result["score_breakdown"]["currencyservice"]["total"], 13)
        self.assertEqual(result["statement_dtf"],
                         "Puntuación B0-DTF de currencyservice: 10×A(1) + 3×F(0) + 2×T(1) + 1×D(1) = 13.")
        self.assertEqual(result["score_breakdown"]["currencyservice"]["weights"], DTF_PROFILE["weights"])
        self.assertEqual(set(result["dtf_inputs_sha256"]), {
            "ranking_decision_v2", "heuristic_findings_v2", "k8s", "prediction",
            "metrics", "experiment_manifest", "topology"})
        self.assertEqual(result["dtf_inputs_sha256"]["prediction"], hashlib.sha256(input_bytes).hexdigest())
        self.assertEqual(called.call_args.args[5], result["inputs_sha256"])

    def test_tie_and_empty_diagnoses(self):
        run = self.case("tie", "tie")
        result = diagnose_case_dtf(run, "tie")
        self.assertEqual(result["status"], "abstained")
        self.assertIsNone(result["root_cause"])
        self.assertEqual(result["abstention_reason"], "TOP_BAND_TIE")
        self.assertEqual(result["statement_dtf"],
                         "Empate residual en la banda superior tras T y D: adservice, currencyservice (puntuación 10).")
        self.assertEqual(set(result["score_breakdown"]), {"adservice", "currencyservice"})
        self.case("empty", "empty", run)
        empty = diagnose_case_dtf(run, "empty")
        self.assertEqual(empty["statement_dtf"], "Sin candidatos: ninguna regla se activó.")
        self.assertEqual(empty["score_breakdown"], {})

    def test_localized_only_uses_fixed_score_template(self):
        run = self.case()
        path = run / "pilot/case1/heuristic_findings_v2.json"
        self.json_file(path, {"frozen_contract_view": {"findings": []}})
        result = diagnose_case_dtf(run, "case1")
        self.assertEqual(result["status"], "localized_only")
        self.assertEqual(result["score_breakdown"]["currencyservice"]["total"], 11)
        self.assertTrue(result["statement_dtf"].startswith("Puntuación B0-DTF de currencyservice:"))

    def test_observed_sibling_signal_projection_includes_ineligible_entities(self):
        run = self.case()
        path = run / "pilot/case1/ranking_decision_v2.json"
        ranking = read_json(path)
        entities = ranking["frozen_contract_view"]["analytical"]["complete_observed_entities"]
        ineligible = deepcopy(entities[1])
        ineligible["eligible"] = False
        ineligible["local_observations"][0]["signals"] = ["mem"]
        entities.append(ineligible)
        self.json_file(path, ranking)
        findings = read_json(run / "pilot/case1/heuristic_findings_v2.json")
        self.assertEqual(finding_directions("currencyservice", ranking, findings),
                         {"cpu": {"increase"}, "mem": set()})
        before = file_sha256(sibling_diagnose.__file__)
        result = diagnose_case_dtf(run, "case1")
        self.assertEqual(result["root_cause"]["findings"]["metrics"][0]["signals"], ["cpu", "mem"])
        self.assertEqual(file_sha256(sibling_diagnose.__file__), before)

    def test_determinism_canonical_bytes_and_forbidden_absent(self):
        run = self.case()
        out1, out2 = self.work / "one.json", self.work / "two.json"
        for out in (out1, out2):
            self.assertEqual(self.cli("diagnose", "--run-dir", run, "--case-id", "case1", "--out", out)[0], 0)
        raw = out1.read_bytes()
        self.assertEqual(raw, out2.read_bytes())
        self.assertTrue(raw.endswith(b"\n"))
        self.assertNotIn(b"\r\n", raw)
        self.assertIn("×".encode(), raw)
        self.assertEqual(raw.decode(), canonical_json(json.loads(raw)))
        for fragment in ("Chaos", "ground", "truth", str(self.work)):
            self.assertNotIn(fragment.casefold(), raw.decode().casefold())

    def test_only_declared_case_inputs_read(self):
        run = self.case()
        allowed = {
            run / "pilot/case1/ranking_decision_v2.json",
            run / "pilot/case1/heuristic_findings_v2.json",
            run / "k8s/case1.json", run / "predictions/case1.prediction.json",
            run / "convert/inputs/case1/case1_metrics.parquet",
            run / "convert/inputs/case1/case1_experiment_manifest.json", topology_path(),
        }
        reads = []
        original = Path.read_bytes

        def checked(path):
            self.assertIn(path, allowed)
            reads.append(path)
            return original(path)

        with patch.object(Path, "read_bytes", checked):
            diagnose_case_dtf(run, "case1")
        self.assertEqual(set(reads), allowed)

    def test_case_id_traversal_rejected(self):
        with self.assertRaisesRegex(DtfError, "CASE_ID_INVALID"):
            diagnose_case_dtf(self.work, "../escape")

    def test_output_content_and_nonfinite_rejected(self):
        for value in ({"message": "Chaos"}, {"message": "ground"}, {"message": "truth"}):
            with self.assertRaisesRegex(DtfError, "OUTPUT_CONTENT"):
                canonical_json(value)
        with self.assertRaises(ValueError):
            canonical_json({"number": float("nan")})


class CliTests(SyntheticTest):
    def test_create_only_and_missing_parent(self):
        run = self.case()
        out = self.work / "result.json"
        args = ("diagnose", "--run-dir", run, "--case-id", "case1", "--out", out)
        self.assertEqual(self.cli(*args)[0], 0)
        before = out.read_bytes()
        self.assertEqual(self.cli(*args)[0], 2)
        self.assertEqual(out.read_bytes(), before)
        absent = self.work / "absent/result.json"
        self.assertEqual(self.cli(*args[:-1], absent)[0], 2)
        self.assertFalse(absent.parent.exists())

    def test_module_entry_point(self):
        run = self.case()
        out = self.work / "module.json"
        argv = ["b0_dtf", "diagnose", "--run-dir", str(run), "--case-id", "case1", "--out", str(out)]
        with patch.object(sys, "argv", argv), redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as caught:
                runpy.run_module("b0_dtf", run_name="__main__")
        self.assertEqual(caught.exception.code, 0)
        self.assertTrue(out.is_file())

    def test_batch_three_cases_continues_and_audits_all(self):
        run = self.case("c_winner")
        self.case("a_tie", "tie", run)
        self.case("b_broken", run=run)
        (run / "k8s/b_broken.json").write_bytes(b"{corrupt")
        out = self.work / "batch"
        code, stdout, _ = self.cli("batch", "--run-dir", run, "--out-dir", out)
        self.assertEqual(code, 0)
        aggregate = read_json(out / "diagnoses_aggregate.json")
        self.assertEqual([d["case_id"] for d in aggregate["diagnoses"]], ["a_tie", "c_winner"])
        self.assertEqual(aggregate["counts"], {"diagnosed": 1, "localized_only": 0, "abstained": 1})
        self.assertEqual(aggregate["failed_cases"], [{"case_id": "b_broken", "error_code": "INPUT_INVALID"}])
        audit = read_json(out / "dtf_components.json")
        self.assertEqual(set(audit["cases"]), {"a_tie", "c_winner"})
        for detail in audit["cases"].values():
            self.assertEqual(set(detail), set(DTF_PROFILE["topology"]["candidate_services"]))
            for item in detail.values():
                self.assertEqual(10 * item["A"] + 3 * item["F"] + 2 * item["T"] + item["D"], item["total"])
        self.assertEqual(audit["failed_cases"], aggregate["failed_cases"])
        self.assertEqual(len(list((out / "diagnoses").glob("*.json"))), 2)
        self.assertNotIn("corrupt", stdout)
        before = (out / "diagnoses_aggregate.json").read_bytes()
        self.assertEqual(self.cli("batch", "--run-dir", run, "--out-dir", out)[0], 2)
        self.assertEqual((out / "diagnoses_aggregate.json").read_bytes(), before)

    def test_batch_missing_parent(self):
        run = self.case()
        self.assertEqual(self.cli("batch", "--run-dir", run, "--out-dir", self.work / "none/out")[0], 2)
        self.assertFalse((self.work / "none").exists())

    def test_batch_freeze_mismatch_before_output_and_missing_arguments(self):
        run = self.case()
        loc, diag = self.freeze_inputs(run)
        frozen = self.work / "freeze.json"
        create_freeze(frozen, loc, diag, run)
        loc.write_bytes(b"changed")
        out = self.work / "never-created"
        args = ("batch", "--run-dir", run, "--out-dir", out, "--freeze", frozen)
        self.assertEqual(self.cli(*args)[0], 2)
        self.assertFalse(out.exists())
        code, text, _ = self.cli(*args, "--localization-freeze", loc, "--diag-freeze", diag)
        self.assertEqual(code, 2)
        self.assertEqual(json.loads(text)["status"], "MISMATCH")
        self.assertFalse(out.exists())

    def test_batch_verified_freeze(self):
        run = self.case()
        loc, diag = self.freeze_inputs(run)
        frozen = self.work / "freeze.json"
        create_freeze(frozen, loc, diag, run)
        out = self.work / "batch"
        self.assertEqual(self.cli("batch", "--run-dir", run, "--out-dir", out, "--freeze", frozen,
                                  "--localization-freeze", loc, "--diag-freeze", diag)[0], 0)
        self.assertEqual(read_json(out / "diagnoses_aggregate.json")["freeze"]["sha256"], file_sha256(frozen))


class FreezeTests(SyntheticTest):
    def setUp(self):
        super().setUp()
        # All mutations occur on copies below tests/_tmp, including source and topology.
        source = Path(freeze.__file__).parent
        self.copy = self.work / "copy"
        package = self.copy / "b0_dtf"
        package.mkdir(parents=True)
        for path in source.glob("*.py"):
            shutil.copyfile(path, package / path.name)
        topo = self.copy / "topology/topologia.txt"
        topo.parent.mkdir()
        shutil.copyfile(topology_path(), topo)
        self.enterContext(patch.object(freeze, "__file__", str(package / "freeze.py")))
        self.enterContext(patch.object(freeze, "topology_path", return_value=topo))
        self.run = self.case()
        self.loc, self.diag = self.freeze_inputs(self.run)
        self.frozen = self.work / "frozen.json"

    def create(self):
        return self.cli("freeze", "create", "--out", self.frozen, "--localization-freeze", self.loc,
                        "--diag-freeze", self.diag, "--run-dir", self.run)

    def verify(self):
        return self.cli("freeze", "verify", "--freeze", self.frozen, "--localization-freeze", self.loc,
                        "--diag-freeze", self.diag, "--run-dir", self.run)

    def test_create_verify_canonical_create_only(self):
        self.assertEqual(self.create()[0], 0)
        code, text, _ = self.verify()
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(text), {"status": "OK"})
        value = read_json(self.frozen)
        self.assertEqual(len(value["sources"]), 10)
        self.assertNotIn(str(self.work), self.frozen.read_text(encoding="utf-8"))
        self.assertEqual(self.frozen.read_bytes(), canonical_json(value).encode())
        self.assertEqual(self.create()[0], 2)

    def test_detects_source_modification_and_addition(self):
        self.assertEqual(self.create()[0], 0)
        source = self.copy / "b0_dtf/onset.py"
        source.write_bytes(source.read_bytes() + b"\n# synthetic change\n")
        code, text, _ = self.verify()
        self.assertEqual(code, 2)
        self.assertIn("sources.onset.py", json.loads(text)["differences"])
        (self.copy / "b0_dtf/extra.py").write_bytes(b"# synthetic\n")
        self.assertIn("sources.extra.py", json.loads(self.verify()[1])["differences"])

    def test_detects_topology_change(self):
        self.assertEqual(self.create()[0], 0)
        (self.copy / "topology/topologia.txt").write_bytes(b"modified\r\n")
        code, text, _ = self.verify()
        self.assertEqual(code, 2)
        self.assertIn("topology_sha256", json.loads(text)["differences"])

    def test_detects_both_upstream_freezes(self):
        self.assertEqual(self.create()[0], 0)
        for path, key in ((self.loc, "localization_freeze_sha256"), (self.diag, "diag_freeze_sha256")):
            path.write_bytes(b"synthetic changed")
            code, text, _ = self.verify()
            self.assertEqual(code, 2)
            self.assertIn(key, json.loads(text)["differences"])

    def test_detects_run_aggregate_and_profile_change(self):
        self.assertEqual(self.create()[0], 0)
        (self.run / "summary.json").write_bytes(b"changed")
        (self.run / "predictions_aggregate.json").write_bytes(b"changed")
        with patch.dict(DTF_PROFILE["onset"], consecutive_samples=3):
            code, text, _ = self.verify()
        self.assertEqual(code, 2)
        self.assertEqual(set(json.loads(text)["differences"]),
                         {"profile_sha256", "run.summary.json", "run.predictions_aggregate.json"})

    def test_missing_input_is_mismatch(self):
        self.assertEqual(self.create()[0], 0)
        self.loc.unlink()
        code, text, _ = self.verify()
        self.assertEqual(code, 2)
        self.assertEqual(json.loads(text)["status"], "MISMATCH")

    def test_corrupt_freeze_is_mismatch(self):
        self.frozen.write_bytes(b"{broken")
        code, text, _ = self.verify()
        self.assertEqual(code, 2)
        self.assertEqual(json.loads(text), {"status": "MISMATCH", "differences": ["FREEZE_UNREADABLE"]})


class SourceInspectionTests(SyntheticTest):
    def test_a8_imports_and_io_sites(self):
        package = Path(freeze.__file__).parent
        imports, reads, writes = [], [], []
        for source in sorted(package.glob("*.py")):
            tree = ast.parse(source.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    imports.extend(alias.name.split(".")[0] for alias in node.names)
                elif isinstance(node, ast.ImportFrom) and node.module:
                    imports.append(node.module.split(".")[0])
                elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                    if node.func.attr in ("read_bytes", "read_text"):
                        reads.append((source.name, node.func.attr))
                    if node.func.attr in ("write_bytes", "write_text", "open", "mkdir", "unlink", "rmdir"):
                        writes.append((source.name, node.func.attr))
        self.assertFalse(set(imports) & {"socket", "urllib", "http", "subprocess"})
        self.assertEqual(sorted(reads), sorted([
            ("diagnose_dtf.py", "read_bytes"), ("freeze.py", "read_bytes"),
            ("freeze.py", "read_bytes"), ("topology.py", "read_bytes")]))
        self.assertEqual(sorted(writes), sorted([("cli.py", "mkdir"), ("cli.py", "mkdir"),
                                                ("freeze.py", "open")]))
        # No hidden imports of forbidden project areas or environment inputs.
        self.assertFalse(set(imports) & {"core", "convert", "drive"})
        for source in package.glob("*.py"):
            text = source.read_text(encoding="utf-8")
            self.assertNotIn(".env", text)
            self.assertNotIn("os.environ", text)

    def test_all_outputs_reject_forbidden_fragments(self):
        run = self.case()
        out = self.work / "batch"
        self.assertEqual(self.cli("batch", "--run-dir", run, "--out-dir", out)[0], 0)
        for path in out.rglob("*.json"):
            text = path.read_text(encoding="utf-8").casefold()
            for word in ("chaos", "ground", "truth"):
                self.assertNotIn(word, text)
