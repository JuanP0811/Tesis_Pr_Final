"""Regresiones con el servidor HTTP local existente, sin Prometheus real."""
import re
import unittest

from ejecutor.monitoring import (CURRENCY_QUERY, JAEGER_LIMIT_QUERY,
                                 JAEGER_MEMORY_QUERY, DIAGNOSTIC_QUERIES, Prometheus)
from tests import test_v1_cli


def row(metric, value):
    return {"metric": metric, "value": [0, str(value)]}


class TestPrometheusQueries(unittest.TestCase):
    def setUp(self):
        self.fixture = test_v1_cli.TestRealCliWithDoubles()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()

    def test_memory_with_and_without_container_has_same_values(self):
        for with_container in (False, True):
            with self.subTest(container=with_container):
                samples = [
                    ("container_memory_working_set_bytes", {"namespace": "online-boutique", "pod": "currencyservice-a"}, 10 * 1048576),
                    ("container_memory_working_set_bytes", {"namespace": "monitoring", "pod": "jaeger-a"}, 20),
                    ("container_memory_working_set_bytes", {"namespace": "other", "pod": "jaeger-a"}, 60),
                    ("kube_pod_container_resource_limits", {"namespace": "monitoring", "pod": "jaeger-a", "resource": "memory", "unit": "byte", "container": "jaeger"}, 100),
                    ("kube_pod_container_resource_limits", {"namespace": "other", "pod": "jaeger-a", "resource": "memory", "unit": "byte", "container": "jaeger"}, 200),
                ]
                if with_container:
                    for name, labels, value in samples:
                        if name == "container_memory_working_set_bytes":
                            labels["container"] = "server"

                def evaluate(query):
                    name = "kube_pod_container_resource_limits" if "resource_limits" in query else "container_memory_working_set_bytes"
                    selected = [(labels, value) for metric, labels, value in samples if metric == name]
                    for label, op, expected in re.findall(r'(\w+)(=~|!=|=)"([^"]*)"', query):
                        selected = [(labels, value) for labels, value in selected
                                    if (bool(re.fullmatch(expected, labels.get(label, ""))) if op == "=~"
                                        else labels.get(label, "") != expected if op == "!="
                                        else labels.get(label, "") == expected)]
                    if query.startswith("max("):
                        return [row({}, max(value for _, value in selected) / 1048576)] if selected else []
                    totals = {}
                    for labels, value in selected:
                        key = (labels["namespace"], labels["pod"])
                        totals[key] = totals.get(key, 0) + value
                    return [row({"namespace": ns, "pod": pod}, value) for (ns, pod), value in totals.items()]

                self.fixture.prometheus_rows = evaluate
                self.fixture.queries.clear()
                prom = Prometheus(self.fixture.url, diagnose_failures=True)
                self.assertEqual(prom.currency(), 10)
                self.assertEqual(prom.jaeger_ratio(), 0.3)
                self.assertEqual(self.fixture.queries, [CURRENCY_QUERY, JAEGER_MEMORY_QUERY, JAEGER_LIMIT_QUERY])
        self.assertEqual(JAEGER_LIMIT_QUERY, 'sum by (namespace,pod) (kube_pod_container_resource_limits{pod=~"jaeger.*",resource="memory",unit="byte"})')

    def preflight_failure(self, failed_query, diagnostic_count):
        diagnostic = DIAGNOSTIC_QUERIES[failed_query]

        def respond(query):
            if query == failed_query:
                return []
            if query == diagnostic:
                return [row({"pod": "sample"}, 100)] * diagnostic_count
            if "{" not in query:
                return []
            return [row({"namespace": "monitoring", "pod": "jaeger-a"}, 100)]

        self.fixture.prometheus_rows = respond
        result = self.fixture.cli("preflight")
        self.assertEqual(result.returncode, 1)
        label = "memoria currencyservice numerica" if failed_query == CURRENCY_QUERY else "memoria y limite Jaeger numericos"
        failure = next(line for line in result.stdout.splitlines() if line.startswith("FAIL " + label))
        self.assertIn(f"{diagnostic_count} series sin filtros adicionales", failure)
        self.assertIn("consulta=" + diagnostic, failure)
        return failure

    def test_preflight_empty_currency_with_relaxed_series(self):
        failure = self.preflight_failure(CURRENCY_QUERY, 2)
        self.assertNotIn("ni siquiera", failure)

    def test_preflight_empty_memory_with_relaxed_series(self):
        self.preflight_failure(JAEGER_MEMORY_QUERY, 3)

    def test_preflight_empty_limit_with_relaxed_series(self):
        self.preflight_failure(JAEGER_LIMIT_QUERY, 4)

    def test_preflight_no_series_even_without_selectors(self):
        for query in (CURRENCY_QUERY, JAEGER_MEMORY_QUERY, JAEGER_LIMIT_QUERY):
            with self.subTest(query=query):
                self.assertIn("0 series ni siquiera sin ese filtro", self.preflight_failure(query, 0))

    def test_ambiguous_currency_reports_diagnostic(self):
        self.fixture.prometheus_rows = lambda query: [row({}, 10), row({}, 20)]
        result = self.fixture.cli("preflight")
        self.assertIn("mas de una serie ambigua", result.stdout)
        self.assertIn("2 series sin filtros adicionales", result.stdout)

    def test_duplicate_jaeger_series_report_diagnostic(self):
        for ambiguous in (JAEGER_MEMORY_QUERY, JAEGER_LIMIT_QUERY):
            with self.subTest(query=ambiguous):
                self.fixture.prometheus_rows = lambda query: [row({"pod": "jaeger-a"}, 100)] * (2 if query == ambiguous else 1)
                result = self.fixture.cli("preflight")
                self.assertIn("series ambiguas", result.stdout)
                self.assertIn("1 series sin filtros adicionales", result.stdout)

    def test_diagnostic_failure_preserves_original_error(self):
        self.fixture.prometheus_rows = lambda query: [] if query == CURRENCY_QUERY else None
        # Un result=null es una respuesta invalida, no equivale a cero series.
        result = self.fixture.cli("preflight")
        self.assertIn("consulta sin series", result.stdout)
        self.assertIn("diagnostico no disponible", result.stdout)

    def test_run_failure_does_not_add_diagnostic_queries(self):
        self.fixture.prometheus_rows = lambda query: []
        with self.assertRaisesRegex(RuntimeError, "consulta sin series"):
            Prometheus(self.fixture.url).currency()
        self.assertEqual(self.fixture.queries, [CURRENCY_QUERY])
