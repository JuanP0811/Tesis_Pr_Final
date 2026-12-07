"""Fixtures sinteticos; ninguna consulta a red/cluster ni lectura de datos reales."""
import copy
import datetime as dt
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from scripts import verificar_limpieza as verifier

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
FIXTURE = HERE / "fixtures/metrics_real_schema.json"


def load_metrics():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def baseline():
    return {service: {"cpu": [1, 1], "mem": [100, 100]}
            for service in load_metrics()["services"]}


def build_export(root):
    """Tres exportaciones inventadas con limpieza escrita sin usar recalculate."""
    truth = []
    for index in range(3):
        case_id = f"synthetic-{index + 1}"
        metrics = load_metrics()
        shift = index * 1200
        for key in ("start", "t_inject", "end"):
            value = dt.datetime.fromisoformat(metrics["window"][key].replace("Z", "+00:00"))
            metrics["window"][key] = (value + dt.timedelta(seconds=shift)).isoformat().replace("+00:00", "Z")
        for node in metrics["services"].values():
            for groups in node["series"].values():
                for group in groups:
                    for point in group["points"]:
                        point[0] += shift
        # Una fuga deliberada; el tercer caso ni siquiera tiene serie de memoria.
        currency = metrics["services"]["currencyservice"]["series"]
        if index == 1:
            for point in currency["memory_working_set_bytes"][0]["points"]:
                point[1] = 1e12
        if index == 2:
            del currency["memory_working_set_bytes"]
        injection = metrics["window"]["t_inject"]
        restored = (dt.datetime.fromisoformat(injection.replace("Z", "+00:00"))
                    + dt.timedelta(seconds=60)).isoformat().replace("+00:00", "Z")
        truth.append({"case_id": case_id, "service": "checkoutservice",
                      "t_inject": injection, "t_restaurado": restored,
                      "restore_result": "ok", "contaminado": False,
                      "b_cluster_ok": True, "export_result": "ok"})
        export = root / "export" / case_id
        private = root / "private" / case_id
        export.mkdir(parents=True, exist_ok=True)
        private.mkdir(parents=True, exist_ok=True)
        (export / "metrics.json").write_text(json.dumps(metrics, indent=2), encoding="utf-8")
        (export / "manifest.json").write_text("{}", encoding="utf-8")
        saved = {"a_temporal": {"ok": True, "separacion_s": None if index == 0 else 1140,
                                "minimo_s": 420},
                 "b_cluster": {"ok": True},
                 "c_senal": {"ok": True, "metricas_fuera_de_banda": []},
                 "parametros": {"pre_s": 300, "cola_s": 120}, "estado": "limpio"}
        (private / "limpieza.json").write_text(json.dumps(saved, indent=2), encoding="utf-8")
    (root / "truth.jsonl").write_text("\n".join(json.dumps(r) for r in truth) + "\n", encoding="utf-8")
    (root / "baseline.json").write_text(json.dumps(baseline(), indent=2), encoding="utf-8")
    return root


class MetricValuesTests(unittest.TestCase):
    def test_real_schema_uses_explicit_half_open_window_and_all_groups(self):
        self.assertEqual(verifier.metric_values(load_metrics(), "checkoutservice", "cpu"), [1, 1.05, 1])
        self.assertEqual(verifier.metric_values(load_metrics(), "checkoutservice", "mem"), [100, 105, 100])

    def test_legacy_pre_metric_and_metric_pre(self):
        for node in ({"PRE": {"cpu": [1, [123, 1.05]]}},
                     {"cpu": {"PRE": {"values": [1, [123, 1.05]]}}}):
            for metrics in ({"services": {"svc": node}}, {"svc": node}):
                with self.subTest(metrics=metrics):
                    self.assertEqual(verifier.metric_values(metrics, "svc", "cpu"), [1, 1.05])

    def test_legacy_timestamped_points_are_sorted(self):
        metrics = {"svc": {"PRE": {"cpu": [[30, 1.05], [10, 1], [20, 1.02]]}}}
        self.assertEqual(verifier.metric_values(metrics, "svc", "cpu"), [1, 1.02, 1.05])


class SignalTests(unittest.TestCase):
    def setUp(self):
        self.metrics = load_metrics()
        self.baseline = baseline()

    def calculate(self, **kwargs):
        record = {"case_id": "synthetic", "t_inject": self.metrics["window"]["t_inject"]}
        return verifier.recalculate("synthetic", record, [record], self.baseline, self.metrics, 300, 120, **kwargs)

    def test_all_three_services_in_band(self):
        result = self.calculate()
        self.assertTrue(result["c_senal_ok"])
        self.assertEqual(result["metricas_fuera_de_banda"], [])

    def test_checkout_memory_outside_in_second_group(self):
        self.metrics["services"]["checkoutservice"]["series"]["memory_working_set_bytes"].append(
            {"labels": {"pod": "synthetic-other"}, "points": [[946685085, 1000]]})
        result = self.calculate()
        self.assertFalse(result["c_senal_ok"])
        self.assertEqual(result["metricas_fuera_de_banda"], ["checkoutservice/mem"])

    def test_currency_memory_never_evaluated(self):
        for memory in ([{"points": [[946684800, 1e12]]}], None):
            with self.subTest(memory=memory):
                self.metrics["services"]["currencyservice"]["series"]["memory_working_set_bytes"] = memory
                self.baseline["currencyservice"].pop("mem", None)
                result = self.calculate()
                self.assertTrue(result["c_senal_ok"], result)
                self.assertEqual(result["metricas_fuera_de_banda"], [])

    def test_currency_cpu_is_required(self):
        del self.metrics["services"]["currencyservice"]["series"]["cpu_usage_cores"]
        self.assertEqual(self.calculate()["metricas_fuera_de_banda"], ["currencyservice/cpu:sin_datos"])

    def test_required_metric_missing_empty_or_without_pre_fails_closed(self):
        original = copy.deepcopy(self.metrics)
        for groups in (None, [], [{"points": []}], [{"points": [[946685100, 100]]}]):
            with self.subTest(groups=groups):
                self.metrics = copy.deepcopy(original)
                series = self.metrics["services"]["checkoutservice"]["series"]
                if groups is None:
                    del series["memory_working_set_bytes"]
                else:
                    series["memory_working_set_bytes"] = groups
                result = self.calculate()
                self.assertFalse(result["c_senal_ok"])
                self.assertEqual(result["metricas_fuera_de_banda"], ["checkoutservice/mem:sin_datos"])

    def test_invalid_window_fails_closed_without_legacy_fallback(self):
        for window in ({}, {"start": None, "t_inject": "2000-01-01T00:05:00Z"},
                       {"start": "2000-01-01T00:05:00Z", "t_inject": "2000-01-01T00:00:00Z"}):
            with self.subTest(window=window):
                self.metrics["window"] = window
                # calculate's record must not depend on a malformed export window.
                record = {"t_inject": "2000-01-01T00:05:00Z"}
                result = verifier.recalculate("synthetic", record, [record], self.baseline, self.metrics, 300, 120)
                self.assertFalse(result["c_senal_ok"])
                self.assertTrue(all(item.endswith(":sin_datos") for item in result["metricas_fuera_de_banda"]))

    def test_nonfinite_pre_value_fails_closed(self):
        for value in (float("nan"), float("inf"), "not-a-number"):
            with self.subTest(value=value):
                self.metrics["services"]["checkoutservice"]["series"]["cpu_usage_cores"][0]["points"][1][1] = value
                self.assertFalse(self.calculate()["c_senal_ok"])

    def test_uses_shared_band_and_policy(self):
        with patch.object(verifier, "band_from_baseline", wraps=verifier.band_from_baseline) as band, \
             patch.object(verifier, "in_band", wraps=verifier.in_band) as check:
            self.assertTrue(self.calculate()["c_senal_ok"])
            self.assertEqual(band.call_count, 5)
            self.assertEqual(check.call_count, 15)

    def test_initial_outside_streak_then_clean_tail_is_ok(self):
        fixture = json.loads((HERE / "fixtures/pre_recovery.json").read_text(encoding="utf-8"))
        self.metrics["services"]["productcatalogservice"]["series"]["memory_working_set_bytes"] = fixture["groups"]
        result = self.calculate()
        self.assertTrue(result["c_senal_ok"], result)
        self.assertEqual(result["metricas_fuera_de_banda"], [])

    def test_each_position_in_final_three_must_be_in_band(self):
        for index in range(3):
            with self.subTest(index=index):
                points = [[946684800 + i * 30, 100] for i in range(7)]
                points[-3 + index][1] = 1000
                self.metrics["services"]["productcatalogservice"]["series"]["memory_working_set_bytes"] = [{"points": points}]
                result = self.calculate()
                self.assertFalse(result["c_senal_ok"])
                self.assertEqual(result["metricas_fuera_de_banda"], ["productcatalogservice/mem"])

    def test_insufficient_required_points_fail_closed(self):
        for count in (1, 2):
            with self.subTest(count=count):
                self.metrics["services"]["productcatalogservice"]["series"]["memory_working_set_bytes"] = [
                    {"points": [[946684800 + i * 30, 100] for i in range(count)]}]
                result = self.calculate()
                self.assertFalse(result["c_senal_ok"])
                self.assertEqual(result["metricas_fuera_de_banda"], ["productcatalogservice/mem:sin_datos"])

    def test_consecutive_required_matches_runner_and_is_configurable(self):
        self.assertEqual(verifier.DEFAULT_CONSECUTIVE_REQUIRED, 3)
        self.metrics["services"]["productcatalogservice"]["series"]["memory_working_set_bytes"] = [
            {"points": [[946684800, 1000], [946684830, 100], [946684860, 100]]}]
        self.assertFalse(self.calculate()["c_senal_ok"])
        self.assertTrue(self.calculate(consecutive_required=2)["c_senal_ok"])
        self.assertFalse(self.calculate(consecutive_required=4)["c_senal_ok"])

    def test_invalid_consecutive_required_is_rejected(self):
        for count in (0, -1, 1.5, True):
            with self.subTest(count=count), self.assertRaises(ValueError):
                self.calculate(consecutive_required=count)


class ExportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.demo = build_export(HERE / "artifacts/export_demo")

    def verify(self, root):
        return verifier.verify(root / "export", root / "truth.jsonl", None,
                               root / "baseline.json", root / "private")

    def test_three_case_cli_export_has_zero_discrepancies(self):
        root = self.demo
        result = subprocess.run([sys.executable, "-B", str(ROOT / "scripts/verificar_limpieza.py"),
            str(root / "export"), "--truth-log", str(root / "truth.jsonl"),
            "--baseline", str(root / "baseline.json"), "--private-dir", str(root / "private"),
            "--report-dir", str(root / "reports")], cwd=ROOT, capture_output=True, text=True,
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        report = json.loads((root / "reports/informe_limpieza_v2.json").read_text(encoding="utf-8"))
        self.assertTrue(report["ok"], report)
        self.assertEqual(len(report["casos"]), 3)
        self.assertTrue(all(r["c_senal_ok"] and r["errores"] == [] for r in report["casos"]))
        self.assertTrue((root / "reports/informe_limpieza_v2.md").is_file())

    def test_bad_or_missing_required_metric_causes_discrepancy(self):
        for absent in (False, True):
            with self.subTest(absent=absent), tempfile.TemporaryDirectory(dir=HERE) as tmp:
                root = build_export(Path(tmp))
                path = root / "export/synthetic-1/metrics.json"
                metrics = json.loads(path.read_text(encoding="utf-8"))
                series = metrics["services"]["checkoutservice"]["series"]
                if absent:
                    del series["memory_working_set_bytes"]
                else:
                    series["memory_working_set_bytes"][0]["points"][0][1] = 1000
                path.write_text(json.dumps(metrics), encoding="utf-8")
                report = self.verify(root)
                self.assertFalse(report["ok"])
                self.assertIn("discrepancia c_senal", report["casos"][0]["errores"])
                self.assertIn("discrepancia metricas_fuera_de_banda", report["casos"][0]["errores"])

    def test_recovery_export_and_cli_consecutive_parameter(self):
        with tempfile.TemporaryDirectory(dir=HERE) as tmp:
            root = build_export(Path(tmp))
            path = root / "export/synthetic-1/metrics.json"
            metrics = json.loads(path.read_text(encoding="utf-8"))
            recovery = json.loads((HERE / "fixtures/pre_recovery.json").read_text(encoding="utf-8"))
            metrics["services"]["productcatalogservice"]["series"]["memory_working_set_bytes"] = recovery["groups"]
            path.write_text(json.dumps(metrics), encoding="utf-8")
            report = self.verify(root)
            self.assertTrue(report["ok"], report)
            self.assertTrue(report["casos"][0]["c_senal_ok"])
            # N=4 exige una muestra adicional en todas las metricas: falla cerrado.
            result = subprocess.run([sys.executable, "-B", str(ROOT / "scripts/verificar_limpieza.py"),
                str(root / "export"), "--truth-log", str(root / "truth.jsonl"),
                "--baseline", str(root / "baseline.json"), "--private-dir", str(root / "private"),
                "--report-dir", str(root / "reports"), "--consecutive-required", "4"],
                cwd=ROOT, capture_output=True, text=True,
                env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}, timeout=30)
            self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
            report = json.loads((root / "reports/informe_limpieza_v2.json").read_text(encoding="utf-8"))
            self.assertFalse(report["casos"][0]["c_senal_ok"])
            self.assertIn("discrepancia c_senal", report["casos"][0]["errores"])


if __name__ == "__main__":
    unittest.main()
