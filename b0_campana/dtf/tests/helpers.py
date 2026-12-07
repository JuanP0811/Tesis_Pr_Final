"""Fixtures exclusively below dtf/tests/_tmp."""

from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import shutil
import tempfile
import unittest

import pyarrow as pa
import pyarrow.parquet as pq

from b0_dtf.cli import main


class SyntheticTest(unittest.TestCase):
    def setUp(self):
        parent = Path(__file__).resolve().parent / "_tmp"
        self.work = Path(tempfile.mkdtemp(dir=parent))
        self.addCleanup(shutil.rmtree, self.work)

    def json_file(self, path, value):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")

    def cli(self, *args):
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            code = main([str(a) for a in args])
        return code, stdout.getvalue(), stderr.getvalue()

    def case(self, name="case1", mode="winner", run=None):
        run = run or self.work / "run"
        services = ["checkoutservice", "currencyservice"]
        if mode == "empty":
            grades = [0, 0]
        else:
            grades = [1, 1]
        entities, findings = [], []
        for service, grade in zip(services, grades):
            ref = service + "-cpu"
            entities.append({
                "candidate_service": {"raw_names": [service]}, "eligible": True,
                "components": {"A": {"value": grade}},
                "local_observations": [{"finding_refs": [ref], "grade": grade, "signals": ["cpu"]}],
            })
            findings.append({"finding_id": ref, "entity": service,
                             "rule_id": "V2.LA.NATIVE_SHIFT[cpu]",
                             "status": "triggered" if grade else "not_triggered",
                             "derived_values": {"direction": "increase", "grade": grade}})
        ranking = {"frozen_contract_view": {"analytical": {"complete_observed_entities": entities}}}
        findings_doc = {"frozen_contract_view": {"findings": findings}}
        k8s = {"services": {s: {"f_flag": 0} for s in services},
               "rules_version": "synthetic", "profile_sha256": "synthetic"}
        if mode == "tie":
            # Equal A/F/T/D: two independent siblings, same callers without evidence.
            def rename(value):
                return json.loads(json.dumps(value).replace("checkoutservice", "adservice"))
            ranking, findings_doc, k8s = map(rename, (ranking, findings_doc, k8s))
            services = ["adservice", "currencyservice"]
        prediction = {"profile_sha256": "synthetic", "k8s_rules_version": "synthetic",
                      "k8s_profile_sha256": "synthetic", "variants": {
                          "b0_core": {"preserved": True}, "b0_k8s": {
                              "bands": ([{"rank_min": 1, "rank_max": 2, "score": 10,
                                          "services": services}] if mode != "empty" else []),
                              "unranked": services if mode == "empty" else [],
                              "n_services": 2, "n_ranked": 0 if mode == "empty" else 2,
                              "selected_service": None, "abstention_reason": "TOP_PRIORITY_TIE"}}}
        self.json_file(run / "pilot" / name / "ranking_decision_v2.json", ranking)
        self.json_file(run / "pilot" / name / "heuristic_findings_v2.json", findings_doc)
        self.json_file(run / "k8s" / (name + ".json"), k8s)
        self.json_file(run / "predictions" / (name + ".prediction.json"), prediction)
        inputs = run / "convert" / "inputs" / name
        self.json_file(inputs / (name + "_experiment_manifest.json"), {
            "temporal_policy": {"reference": {"start": 0, "end": 45},
                                "analysis": {"start": 45, "end": 120}}})
        columns = {"time": pa.array(list(range(0, 120, 15)), type=pa.int64())}
        for s in services:
            post = [1., 1., 3., 3., 3.] if s == "checkoutservice" else [3.] * 5
            columns[s + "_cpu"] = pa.array([1., 1., 1.] + post, type=pa.float64())
            columns[s + "_mem"] = pa.array([None] * 8, type=pa.float64())
        pq.write_table(pa.table(columns), inputs / (name + "_metrics.parquet"))
        return run

    def freeze_inputs(self, run):
        loc, diag = self.work / "localization.json", self.work / "diagnosis.json"
        self.json_file(loc, {"synthetic": "localization"})
        self.json_file(diag, {"synthetic": "diagnosis"})
        self.json_file(run / "summary.json", {"synthetic": "summary"})
        self.json_file(run / "predictions_aggregate.json", {"synthetic": "aggregate"})
        return loc, diag
