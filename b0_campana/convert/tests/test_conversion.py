import ast
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import pyarrow as pa
import pyarrow.parquet as pq

from case_to_b0 import __version__
from case_to_b0.cli import main
from case_to_b0.convert import ConversionError, LIMITS, convert_case, logs_table


BASE = Path(__file__).resolve().parent
PROJECT = BASE.parent
T = 1800000000


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat().replace("+00:00", "Z")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def log(service="frontend", ts="1800000000000000001", message="normal"):
    return {"service": service, "ts_ns": ts, "container": "server", "line": message,
            "ts": iso(T), "phase": "POST", "pod": "pod-synthetic", "level": "debug"}


class ConversionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="synthetic-", dir=BASE)
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.case = self.base / "case-dev0001"
        self.case.mkdir()
        self.root = self.base / "out"
        self.root.mkdir()
        self.data = {
            "window": {"start": iso(T - 120), "t_inject": iso(T), "end": iso(T + 240),
                       "pre_seconds": 120, "post_seconds": 240},
            "services": {
                "frontend": {"series": {
                    "cpu_usage_cores": [
                        {"labels": {"pod": "old"}, "points": [[T - 120, 1], [T, 2], [T + 240, 99]]},
                        {"labels": {"pod": "new"}, "points": [[T, 3], [T + 15, float("nan")]]}],
                    "memory_working_set_bytes": [
                        {"labels": {"pod": "old"}, "points": [[T - 120, 100], [T, 200]]},
                        {"labels": {"pod": "new"}, "points": [[T, 300], [T + 15, float("inf")]]}],
                    "restarts_total": [{"points": [[T, 1000]]}],
                    "container_ready": [{"points": [[T, 1]]}]}},
                "backend": {"series": {
                    "cpu_usage_cores": [{"labels": {"pod": "only"}, "points": [[T - 120, 0.5], [T + 30, 0.75]]}],
                    "memory_working_set_bytes": [{"labels": {"pod": "only"}, "points": [[T, 400], [T + 30, 500]]}]}}
            },
        }
        self.entries = [log("frontend", str(T * 10**9 + 2), "second"),
                        log("frontend", str(T * 10**9 + 1), "first"),
                        log("backend", str(T * 10**9 + 1), "backend first"),
                        log("frontend", str(T * 10**9 + 1), "first stable")]
        self.write_input()

    def write_input(self):
        (self.case / "metrics.json").write_text(json.dumps(self.data), encoding="utf-8")
        (self.case / "logs.jsonl").write_text(
            "".join(json.dumps(row) + "\n" for row in self.entries), encoding="utf-8")

    def run_conversion(self, purpose="development_integration", scope=None):
        return convert_case(self.case, self.root, purpose, "Autorización sintética", scope)

    @property
    def folder(self):
        return self.root / "inputs" / self.case.name

    def artifact(self, suffix):
        return self.folder / f"{self.case.name}_{suffix}"

    def audit(self):
        return json.loads((self.root / "audit" / f"{self.case.name}.conversion_audit.json").read_bytes())

    def permit(self):
        return json.loads((self.root / "permits" / f"{self.case.name}.permit.json").read_bytes())

    def snapshot(self):
        return {p.relative_to(self.root).as_posix(): p.read_bytes()
                for p in self.root.rglob("*") if p.is_file()}

    def test_sum_overlap_null_and_order(self):
        self.run_conversion()
        table = pq.read_table(self.artifact("metrics.parquet"))
        self.assertEqual(table.column_names, ["time", "backend_cpu", "frontend_cpu", "backend_mem", "frontend_mem"])
        self.assertEqual(table["time"].to_pylist(), [T - 120, T, T + 15, T + 30])
        self.assertEqual(table["frontend_cpu"].to_pylist(), [1.0, 5.0, None, None])
        self.assertEqual(table["frontend_mem"].to_pylist(), [100.0, 500.0, None, None])
        self.assertEqual(table["backend_cpu"].to_pylist(), [0.5, None, None, 0.75])
        self.assertEqual(table["backend_mem"].to_pylist(), [None, 400.0, None, 500.0])
        self.assertEqual(self.audit()["metrics"]["null_cells_by_column"], {
            "backend_cpu": 2, "frontend_cpu": 2, "backend_mem": 2, "frontend_mem": 2})

    def test_end_excluded_and_audit_counts(self):
        self.run_conversion()
        audit = self.audit()
        self.assertEqual(audit["window"], {"ref_start": T - 120, "t_inject": T,
            "analysis_end_exclusive": T + 240, "pre_seconds": 120, "post_seconds": 240})
        self.assertEqual(audit["metrics"]["out_of_range_timestamps_discarded"], 1)
        self.assertEqual(audit["metrics"]["out_of_range_samples_discarded"], 1)
        self.assertEqual(audit["metrics"]["nonfinite_values_to_null"], 2)
        self.assertEqual(audit["metrics"]["rows"], 4)
        self.assertEqual(audit["detected_step_seconds"], 67.5)
        self.assertEqual(audit["pod_collapse_rule"], "sum_per_timestamp")

    def test_service_underscore_rejected(self):
        self.data["services"]["bad_name"] = self.data["services"].pop("backend")
        self.write_input()
        with self.assertRaisesRegex(ConversionError, "CONVERT_SERVICE_NAME"):
            self.run_conversion()
        self.assertEqual(self.snapshot(), {})

    def test_private_and_invalid_logs_discarded_without_content(self):
        secrets = ["DROP_NO_SERVICE_7251", "DROP_NO_TS_7251", "DROP_PRIVATE_7251"]
        self.entries.extend([log(None, message=secrets[0]), log(ts=None, message=secrets[1]),
                             log(message='{"fault": "x"} ' + secrets[2]),
                             log(service='{"fault": "x"}', message="DROP_PRIVATE_SERVICE_7251")])
        self.write_input()
        self.run_conversion()
        self.assertEqual(self.audit()["logs"], {"read": 8, "written": 4,
            "discarded_missing_service": 1, "discarded_invalid_ts": 1, "discarded_private_pattern": 2})
        for content in self.snapshot().values():
            for secret in secrets + ["DROP_PRIVATE_SERVICE_7251"]:
                self.assertNotIn(secret.encode(), content)
        decoded = pq.read_table(self.artifact("logs.parquet")).to_pydict()
        self.assertEqual(decoded["message"], ["backend first", "first", "first stable", "second"])
        self.assertEqual(decoded["container_name"], ["backend", "frontend", "frontend", "frontend"])

    def test_log_timestamp_validation(self):
        self.entries = [log(ts=value) for value in (None, 1, 1.5, "", "1.0", "1e9", " 1", str(2**63), "9" * 5000)]
        self.entries += [log(ts=str(-(2**63))), log(ts=str(2**63 - 1))]
        self.write_input()
        self.run_conversion()
        table = pq.read_table(self.artifact("logs.parquet"))
        self.assertEqual(table["timestamp"].to_pylist(), [-(2**63), 2**63 - 1])
        self.assertEqual(self.audit()["logs"]["discarded_invalid_ts"], 9)

    def test_exact_arrow_types_and_no_pandas_metadata(self):
        self.run_conversion()
        metrics = pq.read_table(self.artifact("metrics.parquet"))
        logs = pq.read_table(self.artifact("logs.parquet"))
        self.assertEqual(metrics.schema.field("time"), pa.field("time", pa.int64(), nullable=False))
        for field in list(metrics.schema)[1:]:
            self.assertEqual(field.type, pa.float64())
            self.assertTrue(field.nullable)
        self.assertEqual(logs.schema, pa.schema([("timestamp", pa.int64()), ("container_name", pa.string()), ("message", pa.string())]))
        for suffix in ("metrics.parquet", "logs.parquet"):
            self.assertNotIn(b"pandas", pq.read_metadata(self.artifact(suffix)).metadata or {})
            meta = pq.read_metadata(self.artifact(suffix))
            self.assertEqual(meta.row_group(0).column(0).compression, "SNAPPY")

    def test_manifest_exact_asymmetric_and_canonical(self):
        self.run_conversion()
        path = self.artifact("experiment_manifest.json")
        manifest = json.loads(path.read_bytes())
        case_id = self.case.name
        self.assertEqual(manifest, {"case_id": case_id, "manifest_version": "0.1.0",
            "sources": {"metrics": f"{case_id}_metrics.parquet", "logs": f"{case_id}_logs.parquet"},
            "temporal_policy": {"interval_convention": "[start,end)",
                "reference": {"start": T - 120, "end": T}, "analysis": {"start": T, "end": T + 240}}})
        self.assertEqual(path.read_bytes(), (json.dumps(manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode())

    def check_permit(self, purpose):
        permit = self.permit()
        keys = {"version", "case_id", "approved_root", "manifest_file", "manifest_sha256", "sources",
                "excluded_from_reserved", "authorization_basis", "timestamp_units", "limits", "data_kind", "purpose"}
        if purpose == "campaign_evaluation":
            keys.add("campaign_scope")
            self.assertEqual(permit["campaign_scope"], ["case-2001", "case-dev0001"])
        self.assertEqual(set(permit), keys)
        self.assertEqual(permit["version"], "2.0.0-i5a")
        self.assertEqual(permit["case_id"], self.case.name)
        self.assertEqual(permit["approved_root"], str(self.folder.resolve()))
        self.assertEqual(permit["manifest_file"], self.artifact("experiment_manifest.json").name)
        self.assertEqual(permit["manifest_sha256"], digest(self.folder / permit["manifest_file"]))
        self.assertEqual(set(permit["sources"]), {"metrics", "logs"})
        for kind, source in permit["sources"].items():
            self.assertEqual(set(source), {"file", "sha256"})
            self.assertEqual(source["file"], f"{self.case.name}_{kind}.parquet")
            self.assertEqual(source["sha256"], digest(self.folder / source["file"]))
        self.assertEqual(permit["excluded_from_reserved"], purpose == "development_integration")
        self.assertEqual(permit["authorization_basis"], "Autorización sintética")
        self.assertEqual(permit["purpose"], purpose)
        self.assertEqual(permit["timestamp_units"], {"metrics": "s", "logs": "ns"})
        self.assertEqual(permit["data_kind"], "historical")
        self.assertEqual(permit["limits"], {"max_input_bytes": 134217728, "max_rows_per_source": 1000000,
            "max_decoded_bytes": 536870912, "max_artifact_bytes": 268435456,
            "max_output_bytes": 805306368, "max_wall_seconds": 900})

    def test_permit_development_exact_keys_and_hashes(self):
        self.run_conversion()
        self.check_permit("development_integration")

    def test_permit_campaign_exact_keys_and_hashes(self):
        self.run_conversion("campaign_evaluation", "case-dev0001,case-2001,case-dev0001")
        self.check_permit("campaign_evaluation")

    def test_scope_required_prohibited_and_membership(self):
        for purpose, scope in (("campaign_evaluation", None), ("campaign_evaluation", ""),
                               ("campaign_evaluation", "case-2001"),
                               ("campaign_evaluation", "case-dev0001,invalid"),
                               ("development_integration", "case-dev0001"),
                               ("development_integration", "")):
            with self.subTest(purpose=purpose, scope=scope):
                with self.assertRaisesRegex(ConversionError, "CONVERT_SCOPE"):
                    self.run_conversion(purpose, scope)
        self.assertEqual(self.snapshot(), {})

    def cli_args(self):
        return ["convert", "--case-dir", str(self.case), "--out-root", str(self.root),
                "--purpose", "development_integration", "--authorization-basis", "sintético"]

    def test_cli_module_success_overwrite_exit_2_and_no_changes(self):
        command = [sys.executable, "-B", "-m", "case_to_b0"] + self.cli_args()
        first = subprocess.run(command, cwd=PROJECT, capture_output=True, text=True)
        self.assertEqual(first.returncode, 0, first.stderr)
        before = self.snapshot()
        mtimes = {p: p.stat().st_mtime_ns for p in self.root.rglob("*")}
        second = subprocess.run(command, cwd=PROJECT, capture_output=True, text=True)
        self.assertEqual(second.returncode, 2, second.stderr)
        self.assertIn("CONVERT_EXISTS", second.stderr)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual({p: p.stat().st_mtime_ns for p in self.root.rglob("*")}, mtimes)

    def test_any_existing_case_destination_prevents_all_writes(self):
        for relative in (f"inputs/{self.case.name}", f"permits/{self.case.name}.permit.json",
                         f"audit/{self.case.name}.conversion_audit.json"):
            with self.subTest(relative=relative):
                path = self.root / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                if relative.startswith("inputs"):
                    path.mkdir()
                    (path / "sentinel").write_bytes(b"keep")
                else:
                    path.write_bytes(b"keep")
                before = self.snapshot()
                with self.assertRaisesRegex(ConversionError, "CONVERT_EXISTS"):
                    self.run_conversion()
                self.assertEqual(before, self.snapshot())
                if path.is_dir():
                    shutil.rmtree(path)
                else:
                    path.unlink()

    def test_byte_determinism_all_five_outputs_both_purposes(self):
        for purpose, scope in (("development_integration", None),
                               ("campaign_evaluation", "case-dev0001,case-2001")):
            with self.subTest(purpose=purpose):
                self.run_conversion(purpose, scope)
                first = self.snapshot()
                self.assertEqual(len(first), 5)
                shutil.rmtree(self.root)
                self.root.mkdir()
                self.run_conversion(purpose, scope)
                self.assertEqual(first, self.snapshot())
                shutil.rmtree(self.root)
                self.root.mkdir()

    def test_inconsistent_start_end_and_fractional_window_rejected(self):
        for key, value in (("start", iso(T - 121)), ("end", iso(T + 241)),
                           ("t_inject", iso(T + 0.5)), ("pre_seconds", 0)):
            with self.subTest(key=key):
                original = self.data["window"][key]
                self.data["window"][key] = value
                self.write_input()
                with self.assertRaisesRegex(ConversionError, "CONVERT_WINDOW"):
                    self.run_conversion()
                self.data["window"][key] = original
        self.assertEqual(self.snapshot(), {})

    def test_empty_logs_and_missing_signal_have_typed_nulls(self):
        self.entries = []
        del self.data["services"]["frontend"]["series"]["memory_working_set_bytes"]
        self.write_input()
        self.run_conversion()
        metrics = pq.read_table(self.artifact("metrics.parquet"))
        self.assertEqual(metrics["frontend_mem"].null_count, metrics.num_rows)
        logs = pq.read_table(self.artifact("logs.parquet"))
        self.assertEqual(logs.num_rows, 0)
        self.assertEqual(logs.schema.field("timestamp").type, pa.int64())

    def test_row_limit_real_million_boundary(self):
        row = b'{"service":"s","ts_ns":"1","line":"x"}\n'
        # Se ejercita el umbral real: un millón es válido; un millón + 1 falla.
        table, counts = logs_table(row * 1000000)
        self.assertEqual(table.num_rows, 1000000)
        self.assertEqual(counts["written"], 1000000)
        del table
        with self.assertRaisesRegex(ConversionError, "CONVERT_ROW_LIMIT"):
            logs_table(row * 1000001)

    def test_row_limit_failure_publishes_nothing(self):
        with patch.dict(LIMITS, max_rows_per_source=3):
            with self.assertRaisesRegex(ConversionError, "CONVERT_ROW_LIMIT"):
                self.run_conversion()
        self.assertEqual(self.snapshot(), {})

    def test_invalid_json_logs_error_does_not_echo_content(self):
        (self.case / "logs.jsonl").write_bytes(b"INVALID_SECRET_LOG_4521\n")
        with self.assertRaises(ConversionError) as raised:
            self.run_conversion()
        self.assertNotIn("INVALID_SECRET", str(raised.exception))
        self.assertEqual(self.snapshot(), {})

    def test_audit_hashes_relative_paths_and_canonical_json(self):
        self.run_conversion()
        audit = self.audit()
        self.assertEqual(audit["converter_version"], "1.0.0")
        self.assertEqual(__version__, "1.0.0")
        self.assertEqual(audit["input_sha256"], {name: digest(self.case / name) for name in ("metrics.json", "logs.jsonl")})
        self.assertEqual(len(audit["output_sha256"]), 4)
        for relative, expected in audit["output_sha256"].items():
            self.assertFalse(Path(relative).is_absolute())
            self.assertEqual(expected, digest(self.root / relative))
        for name, content in self.snapshot().items():
            if name.endswith(".json"):
                parsed = json.loads(content)
                self.assertEqual(content, (json.dumps(parsed, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode())
        audit_bytes = (self.root / "audit" / f"{self.case.name}.conversion_audit.json").read_bytes()
        self.assertNotIn(str(self.root).encode(), audit_bytes)
        self.assertNotIn(b"message", audit_bytes)

    def test_case_id_authorization_and_existing_root(self):
        for name in ("case-abc", "case-UPPER", "case-" + "a" * 33):
            with self.assertRaisesRegex(ConversionError, "CONVERT_CASE_ID"):
                convert_case(self.base / name, self.root, "development_integration", "test")
        for basis in ("", "   "):
            with self.assertRaisesRegex(ConversionError, "CONVERT_AUTHORIZATION"):
                convert_case(self.case, self.root, "development_integration", basis)
        with self.assertRaisesRegex(ConversionError, "CONVERT_OUTPUT"):
            convert_case(self.case, self.base / "absent", "development_integration", "test")
        self.assertFalse((self.base / "absent").exists())

    def test_a7_source_inspection_and_input_read_allowlist(self):
        forbidden_imports = {"socket", "urllib", "http", "subprocess"}
        forbidden_files = {"k8s_state.json", "traces_agg.json", "manifest.json",
                           "missing_signals.json", "ip_to_service.json", ".env"}
        allowed_imports = {"datetime", "hashlib", "json", "math", "pathlib", "re", "statistics",
                           "argparse", "sys", "pyarrow", "rca_b0"}
        for path in (PROJECT / "case_to_b0").glob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            case_names = []
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    names = [item.name for item in node.names]
                elif isinstance(node, ast.ImportFrom) and not node.level:
                    names = [node.module]
                    if node.module.startswith("rca_b0"):
                        self.assertEqual(node.module, "rca_b0.contracts")
                        self.assertTrue({item.name for item in node.names} <= {"PRIVATE_TEXT", "reject_private_metadata"})
                else:
                    names = []
                for name in names:
                    self.assertNotIn(name.split(".")[0], forbidden_imports)
                    self.assertIn(name.split(".")[0], allowed_imports)
                if isinstance(node, ast.Constant) and isinstance(node.value, str):
                    self.assertNotIn(node.value, forbidden_files)
                if (isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div)
                        and isinstance(node.left, ast.Name) and node.left.id == "case_dir"):
                    self.assertIsInstance(node.right, ast.Constant)
                    case_names.append(node.right.value)
            if path.name == "convert.py":
                self.assertEqual(sorted(case_names), ["logs.jsonl", "metrics.json"])
        original = Path.read_bytes
        opened = []

        def tracked(path):
            if path.parent == self.case:
                opened.append(path.name)
                self.assertIn(path.name, {"metrics.json", "logs.jsonl"})
            return original(path)

        with patch.object(Path, "read_bytes", tracked):
            self.run_conversion()
        self.assertEqual(opened, ["metrics.json", "logs.jsonl"])


if __name__ == "__main__":
    unittest.main()
