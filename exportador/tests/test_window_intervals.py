"""Contrato v2 y bloqueo CLI, solo con dobles y temporales locales."""

import json
from datetime import timedelta
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from rca_exporter.cli import build_parser, config_from_args
from rca_exporter.exporter import PreflightError
from rca_exporter.jaeger import JaegerApiError
from rca_exporter.timeutil import Window, iso, parse_utc
from rca_exporter.window_check import evaluate, evaluate_intervals, WindowCleanlinessUnknown
from tests import test_dry_run as helpers

T0 = parse_utc("2030-01-01T00:20:00Z")
W = Window(T0, 300, 300)


def at(seconds):
    return T0 + timedelta(seconds=seconds)


class IntervalTest(unittest.TestCase):
    def check(self, start, restored, **kwargs):
        return evaluate_intervals(W, [(at(start), at(restored) if restored is not None else None)],
                                  False, **kwargs)

    def test_one_second_overlap_at_both_edges(self):
        for start, restored in ((-600, -419), (299, 400)):
            with self.subTest(start=start):
                r = self.check(start, restored)
                self.assertEqual(r["estado"], "solapada")
                self.assertEqual(r["otras_inyecciones"][0]["solape_s"], 1)

    def test_touching_without_crossing_is_clean_literal_equality(self):
        # fin_A == inicio_B: tocar no cuenta como solape, en ambos bordes.
        for start, restored in ((-600, -420), (300, 400)):
            with self.subTest(start=start):
                r = self.check(start, restored)
                self.assertEqual(r["estado"], "limpia")
                self.assertEqual(r["otras_inyecciones"][0]["solape_s"], 0)

    def test_distant_injection_restores_inside_pre_v1_misses_it(self):
        self.assertTrue(evaluate(W, [at(-738)], False)["ventana_limpia"])
        r = self.check(-738, -200)
        self.assertFalse(r["ventana_limpia"])
        self.assertEqual(r["otras_inyecciones"][0]["solape_s"], 220)

    def test_case_2002_relative_369_seconds_is_already_dirty_in_v1(self):
        # El dato -369 no supera 600: no puede ser un falso limpio de v1.
        self.assertFalse(evaluate(W, [at(-369)], False)["ventana_limpia"])
        self.assertFalse(self.check(-369, -200)["ventana_limpia"])

    def test_unknown_restore_exact_conservative_default(self):
        r = self.check(-899, None)
        d = r["otras_inyecciones"][0]
        self.assertIsNone(d["t_restaurado"])
        self.assertTrue(d["restauracion_asumida"])
        self.assertEqual(d["t_restaurado_efectivo"], iso(at(-539)))
        self.assertEqual(d["cola_seconds"], 240)
        self.assertEqual(d["fin_falla_con_cola"], iso(at(-299)))
        self.assertEqual(d["solape_s"], 1)
        self.assertTrue(self.check(-900, None)["ventana_limpia"])

    def test_custom_duration_and_margin(self):
        d = self.check(-400, None, window_margin_seconds=25,
                       assumed_fault_duration_seconds=51)["otras_inyecciones"][0]
        self.assertEqual(d["fin_falla_con_cola"], iso(at(-299)))
        self.assertEqual(d["solape_s"], 1)

    def test_overlap_spanning_pre_post_is_not_double_counted(self):
        d = self.check(-500, 400)["otras_inyecciones"][0]
        self.assertEqual((d["solape_pre_s"], d["solape_post_s"], d["solape_s"]), (300, 300, 600))

    def test_simultaneous_other_case_is_not_silently_ignored(self):
        self.assertFalse(self.check(0, 1)["ventana_limpia"])

    def test_empty_and_unknown_inputs_and_versioning(self):
        self.assertTrue(evaluate_intervals(W, [], False)["ventana_limpia"])
        with self.assertRaises(WindowCleanlinessUnknown):
            evaluate_intervals(W, None, False)
        r = evaluate_intervals(W, None, True)
        self.assertFalse(r["ventana_limpia"])
        self.assertEqual(r["criterio_version"], "v2-intervalos")
        for others in ([], None, [at(-1)]):
            self.assertEqual(evaluate(W, others, True)["criterio_version"], "v1-instantes")

    def test_invalid_interval_and_negative_parameters(self):
        with self.assertRaises(ValueError):
            self.check(0, -1)
        for kwargs in ({"window_margin_seconds": -1}, {"assumed_fault_duration_seconds": -1}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                self.check(-400, None, **kwargs)


class IntervalCliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1])
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.topo = self.root / "topo.txt"
        self.topo.write_text(helpers.TOPO, encoding="utf-8")
        self.args = ["--dry-run", "--case-id", "case-2002", "--t-inject", iso(T0),
                     "--pre-seconds", "300", "--post-seconds", "300",
                     "--topology-file", str(self.topo), "--output-dir", str(self.root / "out")]
        self.path = self.root / "out" / "case-2002" / "manifest.json"

    def run_case(self, extra):
        return helpers.run_cli(self.args + extra)

    def manifest(self):
        return json.loads(self.path.read_text(encoding="utf-8"))

    def test_dirty_required_writes_manifest_before_code_4_v2_and_v1(self):
        for flag, value, version in (("--other-intervals", f"{iso(at(-738))}/{iso(at(-200))}", "v2-intervalos"),
                                     ("--other-injections", iso(at(-369)), "v1-instantes")):
            with self.subTest(flag=flag):
                code, out, err = self.run_case([flag, value, "--require-clean-window", "--overwrite"])
                self.assertEqual(code, 4, err)
                m = self.manifest()
                self.assertFalse(m["ventana_limpia"])
                self.assertEqual(m["criterio_version"], version)
                self.assertEqual(m["ventana_limpia_detalle"]["criterio_version"], version)
                self.assertIn("solapada", err)
                self.assertIn("manifiesto escrito", err)
                self.assertFalse(json.loads(out)["ventana_limpia"])

    def test_clean_required_and_interval_priority(self):
        code, _, err = self.run_case(["--other-intervals", f"{iso(at(300))}/{iso(at(400))}",
                                      "--other-injections", iso(at(-1)), "--require-clean-window"])
        self.assertEqual(code, 0, err)
        m = self.manifest()
        self.assertTrue(m["ventana_limpia"])
        self.assertEqual(m["exporter"]["version"], "0.3.1")
        self.assertEqual(m["parameters"]["other_intervals"], [[iso(at(300)), iso(at(400))]])

    def test_dirty_without_requirement_keeps_code_zero(self):
        code, _, err = self.run_case(["--other-intervals", f"{iso(at(-1))}/"])
        self.assertEqual(code, 0, err)
        self.assertFalse(self.manifest()["ventana_limpia"])

    def test_missing_inputs_preserves_code_three(self):
        code, _, _ = self.run_case(["--require-clean-window"])
        self.assertEqual(code, 3)
        self.assertFalse(self.path.exists())

    def test_allowed_unknown_still_fails_requirement_after_writing(self):
        code, _, err = self.run_case(["--allow-unknown-window-cleanliness", "--require-clean-window"])
        self.assertEqual(code, 4, err)
        self.assertEqual(self.manifest()["ventana_limpia_detalle"]["estado"], "no_comprobada")

    def test_empty_intervals_override_dirty_instants(self):
        code, _, err = self.run_case(["--other-intervals", "", "--other-injections", iso(at(-1)),
                                      "--require-clean-window"])
        self.assertEqual(code, 0, err)
        self.assertEqual(self.manifest()["criterio_version"], "v2-intervalos")

    def test_cli_parsing_repeated_pairs_unknown_and_custom_parameters(self):
        cfg = config_from_args(build_parser().parse_args(self.args + [
            "--other-intervals", f"{iso(at(-900))}/,{iso(at(300))}/{iso(at(400))}",
            "--other-intervals", f"{iso(at(500))}/", "--window-margin-seconds", "25",
            "--assumed-fault-duration-seconds", "51"]))
        self.assertEqual(cfg.other_intervals, [(at(-900), None), (at(300), at(400)), (at(500), None)])
        self.assertEqual((cfg.window_margin_seconds, cfg.assumed_fault_duration_seconds), (25, 51))

    def test_invalid_interval_cli_returns_two_without_manifest(self):
        for value in (iso(T0), "bad/", f"{iso(T0)}/{iso(at(-1))}", f"{iso(T0)}/bad/extra"):
            with self.subTest(value=value):
                self.assertEqual(self.run_case(["--other-intervals", value])[0], 2)
                self.assertFalse(self.path.exists())

    def test_negative_cli_parameters_rejected(self):
        for flag in ("--window-margin-seconds", "--assumed-fault-duration-seconds"):
            with self.subTest(flag=flag):
                self.assertEqual(self.run_case(["--other-intervals", "", flag, "-1"])[0], 2)

    def test_preflight_and_jaeger_exit_codes_are_distinct(self):
        for error, code in ((PreflightError("synthetic preflight"), 6), (JaegerApiError("synthetic API"), 5)):
            with self.subTest(code=code), patch("rca_exporter.cli.run_export", side_effect=error):
                self.assertEqual(self.run_case(["--other-intervals", ""])[0], code)

    def test_help_documents_all_exit_codes_and_flags(self):
        text = " ".join(build_parser().format_help().split())
        for phrase in ("0 exportado", "2 parametros", "3 limpieza", "4 ventana", "5 API", "6 preflight",
                       "--other-intervals", "--window-margin-seconds", "--require-clean-window"):
            self.assertIn(phrase, text)
