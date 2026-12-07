"""Fixtures creados en código bajo tests/; nunca se descubren casos externos."""

from contextlib import redirect_stderr, redirect_stdout
import copy
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import pyarrow as pa
import pyarrow.parquet as pq
from rca_b0.v2.pilot_transport import PilotPermit, project_manifest

from case_to_pilot_rcaeval import convert as converter
from case_to_pilot_rcaeval.cli import main


class ConversionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).parent, prefix="synthetic-")
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.case = self.base / "case-0001"
        self.case.mkdir()
        self.root = self.base / "out"
        self.root.mkdir()
        self.start = 1700000000
        self.sources = {kind: f"case-0001_{kind}.parquet" for kind in ("metrics", "logs", "traces")}
        self.manifest_name = "case-0001_experiment_manifest.json"
        self.doc = {
            "case_id": "case-0001", "manifest_version": "0.1.0", "sources": self.sources.copy(),
            "task": "discard-this-synthetic-extra", "evaluation_methods": ["discard"],
            "temporal_policy": {"interval_convention": "[start,end)",
                                "reference": {"start": self.start, "end": self.start + 120},
                                "analysis": {"start": self.start + 120, "end": self.start + 240},
                                "strategy": "discard", "anchor_time_unix_seconds": self.start + 120},
        }
        self.save_manifest()
        tables = {
            "metrics": pa.table({"time": pa.array([self.start, self.start + 120], type=pa.int64()),
                                 "svc_cpu": [0.2, 0.3], "svc_mem": [100.0, 110.0],
                                 "svc_latency-90": [2.0, 3.0], "svc_diskio": [4.0, 5.0]}),
            "logs": pa.table({"timestamp": pa.array([self.start, self.start + 120], type=pa.int64()),
                              "container_name": ["svc", "svc"],
                              "message": ["synthetic-message-PRIVATE-SENTINEL", "synthetic-ok"]}),
            "traces": pa.table({"time": [self.start, self.start + 120], "traceID": ["t1", "t2"],
                                "spanID": ["s1", "s2"], "serviceName": ["svc", "svc"],
                                "methodName": ["GET", "GET"], "operationName": ["op", "op"],
                                "parentSpanID": ["", ""],
                                "startTimeMillis": [self.start * 1000, (self.start + 120) * 1000],
                                "startTime": [self.start * 1000000 + 123, (self.start + 120) * 1000000 + 456],
                                "duration": [100, 200], "statusCode": [200, 200]}),
        }
        for kind, table in tables.items():
            pq.write_table(table, self.case / self.sources[kind])

    def save_manifest(self):
        (self.case / self.manifest_name).write_bytes(converter.canonical(self.doc))

    def run_case(self, **kwargs):
        args = dict(case_dir=self.case, out_root=self.root, purpose="development_integration",
                    authorization_basis="  Autorización sintética explícita  ")
        args.update(kwargs)
        return converter.convert_case(**args)

    def rejected(self, code, **kwargs):
        with self.assertRaisesRegex(converter.ConversionError, f"^CONVERT_RCAEVAL_{code}:"):
            self.run_case(**kwargs)
        self.assertEqual(list(self.root.iterdir()), [])

    def permit_doc(self, root=None):
        return json.loads(((root or self.root) / "permits/case-0001.permit.json").read_bytes())

    def assert_accepted(self):
        permit_bytes = (self.root / "permits/case-0001.permit.json").read_bytes()
        # Aceptación literal del contrato instalado: no adaptadores ni mocks.
        permit = PilotPermit.from_document(json.loads(permit_bytes))
        windows = project_manifest(permit)
        self.assertEqual(windows, {key: {"start": self.doc["temporal_policy"][key]["start"],
                                         "end_exclusive": self.doc["temporal_policy"][key]["end"]}
                                   for key in ("reference", "analysis")})
        return permit.document

    def test_development_bytes_hashes_projection_and_acceptance(self):
        result = self.run_case()
        self.assertEqual(result, f"inputs/case-0001/{self.manifest_name}")
        permit = self.assert_accepted()
        self.assertTrue(permit["excluded_from_reserved"])
        self.assertNotIn("campaign_scope", permit)
        self.assertEqual(permit["authorization_basis"], "  Autorización sintética explícita  ")
        self.assertEqual(permit["limits"], converter.LIMITS)
        self.assertEqual(permit["data_kind"], "historical")
        self.assertEqual(permit["approved_root"], str((self.root / "inputs/case-0001").resolve()))
        output = json.loads((self.root / result).read_bytes())
        self.assertEqual(set(output), {"case_id", "manifest_version", "sources", "temporal_policy"})
        self.assertEqual(set(output["temporal_policy"]), {"interval_convention", "reference", "analysis"})
        audit = json.loads((self.root / "audit/case-0001.conversion_audit.json").read_bytes())
        self.assertEqual(len(audit["input_sha256"]), 4)
        self.assertEqual(len(audit["output_sha256"]), 5)
        for name, digest in audit["input_sha256"].items():
            self.assertEqual(digest, converter.sha((self.case / name).read_bytes()))
        for name, digest in audit["output_sha256"].items():
            self.assertFalse(Path(name).is_absolute())
            self.assertEqual(digest, converter.sha((self.root / name).read_bytes()))
        self.assertEqual(permit["manifest_sha256"], converter.sha((self.root / result).read_bytes()))
        for kind, name in self.sources.items():
            raw = (self.root / "inputs/case-0001" / name).read_bytes()
            self.assertEqual(raw, (self.case / name).read_bytes())
            self.assertEqual(permit["sources"][kind]["sha256"], converter.sha(raw))
        for path in self.root.rglob("*.json"):
            self.assertEqual(path.read_bytes(), converter.canonical(json.loads(path.read_bytes())))
        audit_raw = (self.root / "audit/case-0001.conversion_audit.json").read_text(encoding="utf-8")
        self.assertNotIn(str(self.root), audit_raw)
        self.assertNotIn("PRIVATE-SENTINEL", audit_raw)
        self.assertNotIn("discard-this", (self.root / result).read_text(encoding="utf-8"))

    def test_campaign_acceptance(self):
        self.run_case(purpose="campaign_evaluation", campaign_scope="case-0001,case-0002")
        permit = self.assert_accepted()
        self.assertFalse(permit["excluded_from_reserved"])
        self.assertEqual(permit["campaign_scope"], ["case-0001", "case-0002"])

    def test_timestamp_units_match_realistic_synthetic_magnitudes(self):
        self.run_case()
        self.assertEqual(self.permit_doc()["timestamp_units"], {"metrics": "s", "logs": "s", "traces": "us"})
        for kind, column, digits in (("metrics", "time", 10), ("logs", "timestamp", 10),
                                      ("traces", "startTime", 16)):
            table = pq.read_table(self.case / self.sources[kind])
            self.assertTrue(all(len(str(v)) == digits for v in table[column].to_pylist()))
        trace = pq.read_table(self.case / self.sources["traces"]).to_pydict()
        self.assertEqual([a // 1000 for a in trace["startTime"]], trace["startTimeMillis"])

    def test_invalid_and_consumer_incompatible_case_id(self):
        for name in ("bad", "case-ABCD", "case-abc1", "case-123456789"):
            with self.subTest(name=name):
                self.rejected("CASE_ID", case_dir=self.base / name)

    def test_invalid_purpose_authorization_and_scope(self):
        self.rejected("PURPOSE", purpose="unknown")
        for auth in ("", " \t\n", None):
            with self.subTest(auth=auth):
                self.rejected("AUTHORIZATION", authorization_basis=auth)
        for scope in (None, "", "case-0002", "case-0001,case-0001", "case-0002,case-0001",
                      "case-0001, BAD", "case-0001,case-abcd",
                      ",".join(f"case-{n:04d}" for n in range(1, 66))):
            with self.subTest(scope=scope):
                self.rejected("SCOPE", purpose="campaign_evaluation", campaign_scope=scope)
        for scope in ("", "case-0001"):
            self.rejected("SCOPE", campaign_scope=scope)

    def test_missing_or_non_directory_output(self):
        self.rejected("OUTPUT", out_root=self.base / "missing")
        path = self.base / "file"
        path.write_bytes(b"untouched")
        self.rejected("OUTPUT", out_root=path)
        self.assertEqual(path.read_bytes(), b"untouched")

    def test_manifest_identity_version_and_structure(self):
        original = copy.deepcopy(self.doc)
        for key, value in (("manifest_version", "0.2.0"), ("case_id", "case-0002")):
            self.doc = copy.deepcopy(original)
            self.doc[key] = value
            self.save_manifest()
            self.rejected("MANIFEST")
        for raw in (b"not-json PRIVATE-SENTINEL", b"[]", b'{"a":1,"a":2}', b'{"a":NaN}'):
            (self.case / self.manifest_name).write_bytes(raw)
            self.rejected("MANIFEST")

    def test_invalid_windows(self):
        original = copy.deepcopy(self.doc)
        mutations = [lambda t: t.update(interval_convention="[start,end]"),
                     lambda t: t["analysis"].update(start=self.start + 121),
                     lambda t: t.update(reference=None)]
        for key in ("reference", "analysis"):
            for duration in (59, 3601, 0, -60):
                mutations.append(lambda t, k=key, d=duration: t[k].update(end=t[k]["start"] + d))
            for value in (True, 1700000000.0, "1700000000", None):
                mutations.append(lambda t, k=key, v=value: t[k].update(start=v))
        for index, mutate in enumerate(mutations):
            with self.subTest(index=index):
                self.doc = copy.deepcopy(original)
                mutate(self.doc["temporal_policy"])
                self.save_manifest()
                self.rejected("WINDOW")

    def test_window_inclusive_duration_boundaries(self):
        for duration in (60, 3600):
            with self.subTest(duration=duration):
                root = self.base / str(duration)
                root.mkdir()
                self.doc["temporal_policy"]["reference"] = {"start": self.start, "end": self.start + duration}
                self.doc["temporal_policy"]["analysis"] = {"start": self.start + duration, "end": self.start + 2 * duration}
                self.save_manifest()
                self.run_case(out_root=root)
                project_manifest(PilotPermit.from_document(self.permit_doc(root)))

    def test_invalid_sources(self):
        for sources in ({"metrics": self.sources["metrics"]},
                        {**self.sources, "logs": "other.parquet"},
                        {**self.sources, "extra": "extra.parquet"}, None):
            self.doc["sources"] = sources
            self.save_manifest()
            self.rejected("SOURCES")

    def test_symlinks_each_input_and_case_directory(self):
        for path in (self.case, *(self.case / name for name in (self.manifest_name, *self.sources.values()))):
            with self.subTest(path=path.name):
                target = path.with_name(path.name + "-target")
                path.rename(target)
                try:
                    try:
                        path.symlink_to(target, target_is_directory=target.is_dir())
                    except OSError:
                        # Windows puede carecer del privilegio de crear symlinks.
                        # Se comprueba la misma rama con is_symlink simulado, sin skips.
                        original = Path.is_symlink
                        with patch.object(Path, "is_symlink", lambda p: p == path or original(p)):
                            self.rejected("SYMLINK")
                    else:
                        try:
                            self.rejected("SYMLINK")
                        finally:
                            path.unlink()
                finally:
                    target.rename(path)

    def test_output_symlink_and_non_directory_containers(self):
        original = Path.is_symlink
        for path in (self.root, *(self.root / name for name in ("inputs", "permits", "audit"))):
            with patch.object(Path, "is_symlink", lambda p: p == path or original(p)):
                self.rejected("SYMLINK")
        for name in ("inputs", "permits", "audit"):
            path = self.root / name
            path.write_bytes(b"sentinel")
            with self.assertRaisesRegex(converter.ConversionError, "CONVERT_RCAEVAL_OUTPUT"):
                self.run_case()
            self.assertEqual(path.read_bytes(), b"sentinel")
            path.unlink()

    def test_input_size_limits_each_parquet(self):
        # Reducir el umbral evita construir archivos de 128 MiB en disco.
        for kind, name in self.sources.items():
            with self.subTest(kind=kind):
                original = (self.case / name).read_bytes()
                try:
                    (self.case / name).write_bytes(original + b"x" * 10000)
                    with patch.dict(converter.LIMITS, max_input_bytes=10000):
                        self.rejected("INPUT_LIMIT")
                finally:
                    (self.case / name).write_bytes(original)

    def test_row_limits_each_parquet_metadata_only(self):
        # Umbral 1 en lugar de 1M: los fixtures tienen dos filas.
        original = converter.validate_parquet
        for target in self.sources:
            def limited(raw, kind):
                if kind == target:
                    with patch.dict(converter.LIMITS, max_rows_per_source=1):
                        return original(raw, kind)
                return original(raw, kind)
            with self.subTest(kind=target), patch.object(converter, "validate_parquet", limited):
                self.rejected("ROW_LIMIT")

    def test_unreadable_parquet_and_invalid_schema(self):
        for kind, name in self.sources.items():
            original = (self.case / name).read_bytes()
            try:
                (self.case / name).write_bytes(b"PRIVATE-SENTINEL invalid parquet")
                self.rejected("PARQUET")
            finally:
                (self.case / name).write_bytes(original)
        for kind, table in (("metrics", pa.table({"time": ["wrong"]})),
                            ("logs", pa.table({"timestamp": [1], "message": ["wrong"]}))):
            path = self.case / self.sources[kind]
            original = path.read_bytes()
            try:
                pq.write_table(table, path)
                self.rejected("SCHEMA")
            finally:
                path.write_bytes(original)

    def test_traces_open_schema_is_preserved(self):
        path = self.case / self.sources["traces"]
        pq.write_table(pa.table({"arbitrary_auxiliary_column": [1, 2]}), path)
        self.run_case()
        self.assertEqual(path.read_bytes(), (self.root / "inputs/case-0001" / path.name).read_bytes())

    def test_existing_destinations_prevent_all_source_reads(self):
        for relative in ("inputs/case-0001", "permits/case-0001.permit.json",
                         "audit/case-0001.conversion_audit.json"):
            path = self.root / relative
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(b"existing-unchanged")
            try:
                with patch.object(converter, "read_input", side_effect=AssertionError("source read")), \
                     patch.object(Path, "read_bytes", side_effect=AssertionError("source read")), \
                     patch.object(pq, "ParquetFile", side_effect=AssertionError("source read")):
                    with self.assertRaisesRegex(converter.ConversionError, "CONVERT_RCAEVAL_EXISTS"):
                        self.run_case()
                self.assertEqual(path.read_bytes(), b"existing-unchanged")
            finally:
                path.unlink()
                path.parent.rmdir()

    def test_rollback_every_write_including_partial_file(self):
        original = converter.write_new
        for fail_at in range(1, 7):
            count = 0
            def interrupted(path, raw, created):
                nonlocal count
                count += 1
                if count == fail_at:
                    original(path, raw[:3], created)
                    raise OSError("PRIVATE-SENTINEL injected failure")
                original(path, raw, created)
            with self.subTest(fail_at=fail_at), patch.object(converter, "write_new", interrupted):
                self.rejected("IO")

    def test_rollback_preserves_shared_containers_and_other_cases(self):
        for name in ("inputs", "permits", "audit"):
            (self.root / name).mkdir()
            (self.root / name / "other-case-sentinel").write_bytes(b"keep")
        original = converter.write_new
        def interrupted(path, raw, created):
            original(path, raw, created)
            if path.suffix == ".parquet":
                raise OSError("injected")
        with patch.object(converter, "write_new", interrupted):
            with self.assertRaises(converter.ConversionError):
                self.run_case()
        for name in ("inputs", "permits", "audit"):
            self.assertEqual(list((self.root / name).iterdir()), [self.root / name / "other-case-sentinel"])
            self.assertEqual((self.root / name / "other-case-sentinel").read_bytes(), b"keep")

    def test_create_only_race_preserves_foreign_destination(self):
        original = converter.write_new
        def raced(path, raw, created):
            if path.name.endswith(".permit.json"):
                path.write_bytes(b"foreign-reservation")
            original(path, raw, created)
        with patch.object(converter, "write_new", raced):
            with self.assertRaisesRegex(converter.ConversionError, "CONVERT_RCAEVAL_EXISTS"):
                self.run_case()
        self.assertEqual((self.root / "permits/case-0001.permit.json").read_bytes(), b"foreign-reservation")
        self.assertFalse((self.root / "inputs").exists())
        self.assertFalse((self.root / "audit").exists())

    def test_determinism_across_roots(self):
        other = self.base / "out2"
        other.mkdir()
        self.run_case()
        self.run_case(out_root=other)
        for name in (self.manifest_name, *self.sources.values()):
            relative = Path("inputs/case-0001") / name
            self.assertEqual((self.root / relative).read_bytes(), (other / relative).read_bytes())
        one, two = self.permit_doc(), self.permit_doc(other)
        self.assertNotEqual(one.pop("approved_root"), two.pop("approved_root"))
        self.assertEqual(one, two)
        relative = "audit/case-0001.conversion_audit.json"
        one, two = (json.loads((root / relative).read_bytes()) for root in (self.root, other))
        key = "permits/case-0001.permit.json"
        self.assertNotEqual(one["output_sha256"].pop(key), two["output_sha256"].pop(key))
        self.assertEqual(one, two)

    def cli(self, *extra):
        argv = ["convert", "--case-dir", str(self.case), "--out-root", str(self.root),
                "--purpose", "development_integration", "--authorization-basis", "synthetic"]
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            code = main(argv + list(extra))
        return code, stdout.getvalue(), stderr.getvalue()

    def test_cli_success_and_existing_output(self):
        self.assertEqual(self.cli(), (0, f"inputs/case-0001/{self.manifest_name}\n", ""))
        code, stdout, stderr = self.cli()
        self.assertEqual((code, stdout), (2, ""))
        self.assertTrue(stderr.startswith("CONVERT_RCAEVAL_EXISTS:"))

    def test_cli_campaign(self):
        code, stdout, stderr = self.cli("--purpose", "campaign_evaluation", "--campaign-scope", "case-0001,case-0002")
        self.assertEqual(code, 0)
        self.assertEqual(stderr, "")
        self.assertEqual(stdout, f"inputs/case-0001/{self.manifest_name}\n")
        self.assert_accepted()

    def test_cli_rejections_and_private_error_redaction(self):
        for flags in (("--authorization-basis", " "), ("--campaign-scope", ""),
                      ("--purpose", "campaign_evaluation"), ("--purpose", "invalid"),
                      ("--out-root", str(self.base / "missing"))):
            with self.subTest(flags=flags):
                code, stdout, stderr = self.cli(*flags)
                self.assertEqual((code, stdout), (2, ""))
                self.assertTrue(stderr)
                self.assertEqual(list(self.root.iterdir()), [])
        (self.case / self.sources["logs"]).write_bytes(b"PRIVATE-SENTINEL invalid parquet")
        code, stdout, stderr = self.cli()
        self.assertEqual((code, stdout), (2, ""))
        self.assertNotIn("PRIVATE-SENTINEL", stderr)
        self.assertTrue(stderr.startswith("CONVERT_RCAEVAL_PARQUET:"))
        with patch.object(converter, "read_input", side_effect=OSError("PRIVATE-SENTINEL")):
            code, stdout, stderr = self.cli()
        self.assertEqual((code, stdout), (2, ""))
        self.assertNotIn("PRIVATE-SENTINEL", stderr)


if __name__ == "__main__":
    unittest.main()
