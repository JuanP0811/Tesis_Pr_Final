"""All input data is generated here, inside temporary package-local folders."""

from contextlib import redirect_stderr
import io
import json
from pathlib import Path
import runpy
import sys
import tempfile
import unittest
from unittest.mock import patch

import pyarrow as pa
import pyarrow.parquet as pq

# Support the prescribed discovery command from inside rcaeval_to_case/.
PACKAGE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PACKAGE.parent))
from rcaeval_to_case import build_case
from rcaeval_to_case import builder
from rcaeval_to_case.cli import main


CANDIDATES = ["adservice", "cartservice", "checkoutservice", "currencyservice",
              "emailservice", "frontend", "paymentservice", "productcatalogservice",
              "recommendationservice", "shippingservice"]
NON_EMITTERS = ["shippingservice", "cartservice", "adservice"]
UNAVAILABLE = "El servicio no emite spans (no instrumentado). No interpretar como 'normal'."
NO_DATA = "Sin trazas recuperadas; no demuestra ausencia de actividad."
EMPTY = {"count": 0, "error_count": 0, "p50_ms": None, "p90_ms": None}
FILES = {"manifest.json", "metrics.json", "logs.jsonl", "k8s_state.json",
         "traces_agg.json", "missing_signals.json"}
START = 1705353840
INJECT = START + 10
END = START + 20
WINDOW = {
    "start": "2024-01-15T21:24:00Z", "t_inject": "2024-01-15T21:24:10Z",
    "end": "2024-01-15T21:24:20Z", "pre_seconds": 10, "post_seconds": 10,
    "phase_convention": "PRE=[start, t_inject) ; POST=[t_inject, end]",
}
TRACE_SCHEMA = pa.schema([
    ("traceID", pa.string()), ("spanID", pa.string()), ("serviceName", pa.string()),
    ("operationName", pa.string()), ("parentSpanID", pa.string()),
    ("startTime", pa.int64()), ("duration", pa.int64()), ("statusCode", pa.int64()),
])


def span(span_id, service="frontendservice", parent=None, trace="t1", second=START,
         duration=1000, status=0, operation="request", microsecond=0):
    return {"traceID": trace, "spanID": span_id, "serviceName": service,
            "operationName": operation, "parentSpanID": parent,
            "startTime": second * 1_000_000 + microsecond,
            "duration": duration, "statusCode": status}


def summary(count, errors, p50, p90):
    return {"count": count, "error_count": errors, "p50_ms": p50, "p90_ms": p90}


class BuildTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="synthetic-test-", dir=PACKAGE)
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / "arbitrary-input-name"
        self.source.mkdir()
        self.output = self.root / "output"
        self.case_id = "case-0001"
        self.manifest = {"temporal_policy": {
            "reference": {"start": START, "end": INJECT},
            "analysis": {"start": INJECT, "end": END}}}
        self.write_manifest()
        self.metrics = pa.table({
            "time": pa.array([START + 1, START], type=pa.int64()),
            "frontend_cpu": pa.array([0.5, float("nan")], type=pa.float64()),
            "frontend_mem": pa.array([None, 2048.0], type=pa.float64()),
            "checkoutservice_cpu": [0.25, 0.75], "checkoutservice_mem": [100.0, 200.0],
            "redis_cpu": [99.0, 99.0], "frontend_diskio": [7.0, 7.0],
            "frontend_socket": [7.0, 7.0], "frontend_workload": [7.0, 7.0],
            "frontend_error": [7.0, 7.0], "frontend_latency-50": [7.0, 7.0],
            "frontend_latency-90": [7.0, 7.0], "frontendservice_cpu": [9.0, 9.0],
        })
        pq.write_table(self.metrics, self.path("metrics.parquet"))
        self.logs = pa.table({
            "timestamp": pa.array([1705353846, START, END], type=pa.int64()),
            "container_name": ["redis", "frontend", "frontendservice"],
            "message": ["caché\nsecond line", "hello", "unchanged alias"],
        })
        pq.write_table(self.logs, self.path("logs.parquet"))
        self.rows = [span("f1"), span("c1", "checkoutservice", "f1", operation="charge"),
                     span("f2", second=INJECT, duration=5000, status=1),
                     span("c2", "checkoutservice", "f2", second=INJECT,
                          duration=3000, operation="charge")]
        self.write_traces(self.rows)

    def path(self, suffix):
        return self.source / f"{self.case_id}_{suffix}"

    def write_manifest(self):
        self.path("experiment_manifest.json").write_text(json.dumps(self.manifest), encoding="utf-8")

    def write_traces(self, rows):
        pq.write_table(pa.Table.from_pylist(rows, schema=TRACE_SCHEMA), self.path("traces.parquet"))

    def build(self):
        build_case(self.source, self.output, self.case_id)

    def read_json(self, name):
        # Reject nonstandard JSON numeric constants, including NaN and Infinity.
        def reject(value):
            raise AssertionError(f"Non-JSON constant: {value}")
        return json.loads((self.output / name).read_text(encoding="utf-8"), parse_constant=reject)

    def traces(self, rows):
        self.write_traces(rows)
        self.build()
        return self.read_json("traces_agg.json")

    def test_complete_case_exact_schemas_and_all_six_files(self):
        self.build()
        self.assertEqual({p.name for p in self.output.iterdir()}, FILES)
        self.assertEqual(self.read_json("manifest.json"), {
            "case_id": "case-0001",
            "topology_file_sha256": "8da1876131a9080b2d7f2e31125989169c72a6fadc6a349ee5872c624829d71d"})
        expected_services = {}
        for service in CANDIDATES:
            cpu, memory = [], []
            if service == "frontend":
                cpu, memory = [[START + 1, 0.5], [START, None]], [[START + 1, None], [START, 2048.0]]
            elif service == "checkoutservice":
                cpu, memory = [[START + 1, 0.25], [START, 0.75]], [[START + 1, 100.0], [START, 200.0]]
            expected_services[service] = {"series": {
                "cpu_usage_cores": [{"labels": {"pod": service}, "points": cpu}],
                "memory_working_set_bytes": [{"labels": {"pod": service}, "points": memory}],
                "container_ready": []}, "over_time": {}}
        self.assertEqual(self.read_json("metrics.json"), {"window": WINDOW, "services": expected_services})
        expected_status = {}
        for service in CANDIDATES:
            if service in NON_EMITTERS:
                expected_status[service] = {"status": "unavailable", "reason": UNAVAILABLE}
            elif service in ("frontend", "checkoutservice"):
                expected_status[service] = {"status": "available", "traces_fetched": 2}
            else:
                expected_status[service] = {"status": "no_data", "reason": NO_DATA}
        self.assertEqual(self.read_json("traces_agg.json"), {
            "window": WINDOW,
            "aggregation": "por (origen, destino, operacion) y fase; duracion en ms; percentiles con interpolacion lineal",
            "raw_spans_included": False, "available": True, "partial": False, "reliable": True,
            "unique_traces": 1, "traces_returned_per_service": {"frontend": 2, "checkoutservice": 2},
            "service_trace_status": expected_status,
            # Al cruzar de servicio se usa la medición del PADRE (f1/f2), no la del hijo
            # (c1/c2): por eso "operation"/duración/error en ambas aristas provienen de
            # f1 (PRE) y f2 (POST), no de "charge" ni de la duración propia de c1/c2.
            "edges": [
                {"source": "__root__", "target": "frontend", "operation": "request",
                 "PRE": summary(1, 0, 1.0, 1.0), "POST": summary(1, 1, 5.0, 5.0)},
                {"source": "frontend", "target": "checkoutservice", "operation": "request",
                 "PRE": summary(1, 0, 1.0, 1.0), "POST": summary(1, 1, 5.0, 5.0)}]})
        self.assertEqual(self.read_json("missing_signals.json"), {
            "case_id": self.case_id, "window": WINDOW,
            "missing": [{"source": "jaeger", "signal": "traces", "reason": "unavailable",
                         "service": service, "detail": UNAVAILABLE} for service in NON_EMITTERS],
            "caveats": [{"source": "kubectl", "signal": "pods",
                         "note": "Fuente histórica (RCAEval): no hay snapshot de pods ni telemetría de Kubernetes para este caso."}],
            "summary": {"jaeger": {"unavailable": 3}}})
        self.assertEqual(self.read_json("k8s_state.json"), {"events_grouped": []})
        # "redis" y "frontendservice" no son servicios candidatos: quedan fuera de
        # logs.jsonl (el universo de entidades se restringe a los 10 candidatos,
        # igual que en metrics.json/traces_agg.json), aunque sí existan en el parquet.
        logs = [json.loads(line) for line in (self.output / "logs.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual(logs, [
            {"service": "frontend", "ts_ns": str(START * 1_000_000_000), "line": "hello"}])

    def test_frontend_alias_normalized_in_traces_only(self):
        self.build()
        text = (self.output / "traces_agg.json").read_text(encoding="utf-8")
        self.assertNotIn("frontendservice", text)
        self.assertIn('"frontend"', text)
        self.assertNotIn("frontendservice", (self.output / "logs.jsonl").read_text(encoding="utf-8"))
        self.assertEqual(self.read_json("metrics.json")["services"]["frontend"]["series"]["cpu_usage_cores"][0]["points"][0][1], 0.5)

    def test_roots_null_empty_and_missing_parent_and_cross_trace_id(self):
        rows = [span("parent", "checkoutservice", trace="other", second=END),
                span("null", operation="null"), span("empty", parent="", operation="empty"),
                span("absent", parent="not-found", operation="absent"),
                span("cross", parent="parent", operation="cross")]
        edges = self.traces(rows)["edges"]
        self.assertEqual({e["operation"] for e in edges}, {"null", "empty", "absent", "cross"})
        self.assertTrue(all(e["source"] == "__root__" for e in edges))

    def test_parent_index_scoped_by_trace_and_independent_of_row_order(self):
        # Al cruzar de servicio, "operation" viene del PADRE (p), no del hijo: por eso
        # las etiquetas distintivas ("opA"/"opB") que prueban el aislamiento por traza
        # se ponen en los "p" de cada traza, no en los dos "child" (idénticos a propósito).
        result = self.traces([
            span("child", "paymentservice", "p", trace="a"),
            span("child", "paymentservice", "p", trace="b"),
            span("p", "frontendservice", trace="a", second=INJECT, operation="opA"),
            span("p", "checkoutservice", trace="b", second=INJECT, operation="opB")])
        edges = [(e["source"], e["target"], e["operation"]) for e in result["edges"]
                 if e["target"] == "paymentservice"]
        self.assertEqual(sorted(edges),
                         [("checkoutservice", "paymentservice", "opB"), ("frontend", "paymentservice", "opA")])

    def test_cross_service_edge_uses_parent_measurement_not_child(self):
        # RCAEval no trae span.kind: el lado que llama y el lado que atiende quedan
        # como dos filas separadas de la misma llamada, con su propia duración/estado/
        # marca de tiempo. La arista debe usar la medición del PADRE (percibida por
        # quien llama, incluye red+cola), nunca la del hijo (solo su procesamiento
        # interno), igual que el exportador real usa el span CLIENT, no el SERVER.
        result = self.traces([
            span("caller", "frontendservice", operation="client-side-op",
                 duration=4133, status=0, second=INJECT),
            span("callee", "currencyservice", "caller", operation="grpc.server-side-op",
                 duration=186, status=1, second=INJECT)])
        # "caller" también genera su propia arista raíz (no tiene padre), con sus
        # mismos campos; lo que importa aquí es la arista hacia currencyservice.
        by_target = {e["target"]: e for e in result["edges"]}
        self.assertEqual(set(by_target), {"frontend", "currencyservice"})
        edge = by_target["currencyservice"]
        self.assertEqual((edge["source"], edge["operation"]), ("frontend", "client-side-op"))
        self.assertEqual(edge["POST"], summary(1, 0, 4.133, 4.133))

    def test_same_service_nested_spans_do_not_generate_edges(self):
        result = self.traces([span("p"), span("child", "frontend", "p"),
                              span("grandchild", "frontendservice", "child")])
        self.assertEqual(len(result["edges"]), 1)
        self.assertFalse(any(e["source"] == e["target"] for e in result["edges"]))
        self.assertEqual(result["traces_returned_per_service"], {"frontend": 3})

    def test_all_always_excluded_services_in_either_direction(self):
        rows = []
        for service in ("loadgenerator", "redis-cart", "jaeger", "redis"):
            rows.extend([span("x", service, trace=service),
                         span("f", parent="x", trace=service),
                         span("x2", service, "f", trace=service)])
        result = self.traces(rows)
        self.assertEqual(result["edges"], [])
        self.assertEqual(result["unique_traces"], 4)

    def test_non_candidate_filter_preserves_one_candidate_or_root(self):
        result = self.traces([span("outside", "external-a"),
                              span("drop", "external-b", "outside"),
                              span("keep", "frontend", "outside"),
                              span("keep2", "external-c", "keep")])
        self.assertEqual([(e["source"], e["target"]) for e in result["edges"]],
                         [("__root__", "external-a"), ("external-a", "frontend"), ("frontend", "external-c")])

    def test_phase_boundaries_microseconds_and_outside_calls(self):
        result = self.traces([
            span("before", second=START - 1, microsecond=999999, duration=999000),
            span("start", second=START, duration=1000),
            span("pre-end", second=INJECT - 1, microsecond=999999, duration=3000),
            span("inject", second=INJECT, duration=5000, status=2),
            span("post-end", second=END - 1, microsecond=999999, duration=7000, status=-1),
            span("end", second=END, duration=999000),
            span("after", second=END + 1, operation="outside-only")])
        self.assertEqual(len(result["edges"]), 1)
        self.assertEqual(result["edges"][0]["PRE"], summary(2, 0, 2.0, 2.8))
        self.assertEqual(result["edges"][0]["POST"], summary(2, 2, 6.0, 6.8))
        self.assertEqual(result["traces_returned_per_service"], {"frontend": 7})

    def test_linear_percentiles_conversion_rounding_and_per_span_counts(self):
        rows = [span(str(i), duration=duration, status=i % 2)
                for i, duration in enumerate([1001, 2002, 3004, 9009])]
        edge = self.traces(rows)["edges"][0]
        self.assertEqual(edge["PRE"], summary(4, 2, 2.503, 7.208))
        self.assertEqual(edge["POST"], EMPTY)

    def test_both_empty_phase_directions_are_present(self):
        edges = self.traces([span("pre", operation="pre"),
                             span("post", second=INJECT, operation="post")])["edges"]
        by_op = {e["operation"]: e for e in edges}
        self.assertEqual(by_op["pre"]["POST"], EMPTY)
        self.assertEqual(by_op["post"]["PRE"], EMPTY)
        self.assertEqual(set(by_op["pre"]), {"source", "target", "operation", "PRE", "POST"})

    def test_empty_traces_and_logs(self):
        pq.write_table(self.logs.slice(0, 0), self.path("logs.parquet"))
        result = self.traces([])
        self.assertEqual(result["unique_traces"], 0)
        self.assertEqual(result["edges"], [])
        self.assertEqual(result["traces_returned_per_service"], {})
        self.assertTrue(result["available"] and result["reliable"])
        self.assertFalse(result["partial"])
        self.assertEqual((self.output / "logs.jsonl").read_bytes(), b"")
        for service, status in result["service_trace_status"].items():
            self.assertEqual(status["status"], "unavailable" if service in NON_EMITTERS else "no_data")

    def test_non_emitter_status_is_always_unavailable_even_with_span(self):
        result = self.traces([span("s", "shippingservice")])
        self.assertEqual(result["service_trace_status"]["shippingservice"],
                         {"status": "unavailable", "reason": UNAVAILABLE})
        self.assertEqual(result["traces_returned_per_service"], {})

    def test_kubernetes_fields_always_empty_despite_extra_input_columns(self):
        table = self.metrics.append_column("frontend_restarts", pa.array([10, 20]))
        table = table.append_column("frontend_container_ready", pa.array([1, 0]))
        pq.write_table(table, self.path("metrics.parquet"))
        self.build()
        self.assertEqual(self.read_json("k8s_state.json"), {"events_grouped": []})
        for data in self.read_json("metrics.json")["services"].values():
            self.assertEqual(data["over_time"], {})
            self.assertEqual(data["series"]["container_ready"], [])
            self.assertEqual(set(data["series"]), {"cpu_usage_cores", "memory_working_set_bytes", "container_ready"})

    def test_individually_missing_metric_column_and_empty_metrics(self):
        pq.write_table(self.metrics.select(["time", "frontend_cpu"]).slice(0, 0), self.path("metrics.parquet"))
        self.build()
        services = self.read_json("metrics.json")["services"]
        self.assertEqual(set(services), set(CANDIDATES))
        for data in services.values():
            for signal in ("cpu_usage_cores", "memory_working_set_bytes"):
                self.assertEqual(data["series"][signal][0]["points"], [])

    def test_create_only_existing_directory_untouched(self):
        self.output.mkdir()
        sentinel = self.output / "sentinel.txt"
        sentinel.write_bytes(b"user-owned-content")
        with patch.object(builder.pq, "read_table", side_effect=AssertionError("must not read input")):
            with self.assertRaises(FileExistsError):
                self.build()
        self.assertEqual({p.name for p in self.output.iterdir()}, {"sentinel.txt"})
        self.assertEqual(sentinel.read_bytes(), b"user-owned-content")

    def test_create_only_existing_file_untouched(self):
        self.output.write_bytes(b"existing file")
        with self.assertRaises(FileExistsError):
            self.build()
        self.assertEqual(self.output.read_bytes(), b"existing file")

    def test_rollback_corrupt_traces_after_other_three_inputs(self):
        self.path("traces.parquet").write_bytes(b"deliberately corrupt synthetic parquet")
        original = builder.pq.read_table
        seen = []

        def read_table(path):
            seen.append(Path(path).name)
            if Path(path).name.endswith("_traces.parquet"):
                self.assertEqual({p.name for p in self.output.iterdir()},
                                 {"manifest.json", "metrics.json", "logs.jsonl", "k8s_state.json"})
            return original(path)

        before = {p.name: p.read_bytes() for p in self.source.iterdir()}
        with patch.object(builder.pq, "read_table", side_effect=read_table):
            with self.assertRaises(pa.ArrowInvalid):
                self.build()
        self.assertEqual(seen, [f"{self.case_id}_{name}.parquet" for name in ("metrics", "logs", "traces")])
        self.assertFalse(self.output.exists())
        self.assertEqual({p.name: p.read_bytes() for p in self.source.iterdir()}, before)

    def test_rollback_failure_during_final_json_write(self):
        original = builder._write_json

        def fail_last(path, value):
            if path.name == "missing_signals.json":
                path.write_text('{"partial":', encoding="utf-8")
                raise OSError("injected write failure")
            return original(path, value)

        with patch.object(builder, "_write_json", side_effect=fail_last):
            with self.assertRaisesRegex(OSError, "injected write failure"):
                self.build()
        self.assertFalse(self.output.exists())

    def test_rollback_missing_input(self):
        self.path("logs.parquet").unlink()
        with self.assertRaises(FileNotFoundError):
            self.build()
        self.assertFalse(self.output.exists())

    def test_invalid_windows_roll_back(self):
        invalid = [
            {"reference": {"start": START, "end": INJECT}, "analysis": {"start": INJECT + 1, "end": END}},
            {"reference": {"start": INJECT + 1, "end": INJECT}, "analysis": {"start": INJECT, "end": END}},
            {"reference": {"start": START, "end": INJECT}, "analysis": {"start": INJECT, "end": START}},
            {"reference": {"start": float(START), "end": INJECT}, "analysis": {"start": INJECT, "end": END}},
        ]
        for policy in invalid:
            with self.subTest(policy=policy):
                self.manifest = {"temporal_policy": policy}
                self.write_manifest()
                with self.assertRaises(ValueError):
                    self.build()
                self.assertFalse(self.output.exists())

    def test_deterministic_byte_for_byte(self):
        self.build()
        second = self.root / "second-output"
        build_case(str(self.source), str(second), self.case_id)
        self.assertEqual({p.name: p.read_bytes() for p in self.output.iterdir()},
                         {p.name: p.read_bytes() for p in second.iterdir()})

    def test_cli_main_build(self):
        self.assertEqual(main(["build", "--case-dir", str(self.source), "--case-id", self.case_id,
                               "--out-dir", str(self.output)]), 0)
        self.assertEqual({p.name for p in self.output.iterdir()}, FILES)

    def test_cli_module_entrypoint(self):
        args = ["rcaeval_to_case", "build", "--case-dir", str(self.source), "--case-id", self.case_id,
                "--out-dir", str(self.output)]
        with patch.object(sys, "argv", args):
            with self.assertRaises(SystemExit) as result:
                runpy.run_module("rcaeval_to_case", run_name="__main__")
        self.assertEqual(result.exception.code, 0)
        self.assertEqual({p.name for p in self.output.iterdir()}, FILES)

    def test_cli_errors_are_nonzero_and_create_only(self):
        self.output.mkdir()
        error = io.StringIO()
        with redirect_stderr(error):
            code = main(["build", "--case-dir", str(self.source), "--case-id", self.case_id,
                         "--out-dir", str(self.output)])
        self.assertEqual(code, 1)
        self.assertIn("rcaeval_to_case:", error.getvalue())
        self.assertEqual(list(self.output.iterdir()), [])

    def test_invalid_case_id_cannot_escape_input_folder(self):
        for case_id in ("", "..", "../other", "x/y", "x\\y", "x\x00y"):
            with self.subTest(case_id=case_id):
                with self.assertRaises(ValueError):
                    build_case(self.source, self.output, case_id)
                self.assertFalse(self.output.exists())


if __name__ == "__main__":
    unittest.main()
