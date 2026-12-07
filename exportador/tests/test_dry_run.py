"""Pruebas de extremo a extremo en --dry-run (backends sinteticos, sin red ni cluster)."""

import contextlib
import hashlib
import io
import json
import os
import pathlib
import tempfile
import unittest

from rca_exporter.cli import main
from rca_exporter.constants import MANIFEST_FILE, OUTPUT_FILES
from rca_exporter.exporter import Config, PreflightError, run_export
from rca_exporter.http import HttpError
from rca_exporter.kube import ReadOnlyKubectl
from rca_exporter.timeutil import parse_utc

TOPO = "x -> frontend:80\nfrontend -> currencyservice:7000\nfrontend -> shoppingassistantservice:80\n"


def run_cli(args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(args)
    return code, out.getvalue(), err.getvalue()


class DryRunTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=pathlib.Path(__file__).resolve().parents[1])
        self.d = pathlib.Path(self.tmp.name)
        self.topo = self.d / "topo.txt"
        self.topo.write_text(TOPO, encoding="utf-8")
        self.out = self.d / "out"

    def tearDown(self):
        self.tmp.cleanup()

    def base_args(self, case="case-t001", extra=()):
        return ["--dry-run", "--case-id", case, "--t-inject", "2030-01-01T00:10:00Z",
                "--pre-seconds", "120", "--post-seconds", "240", "--topology-file", str(self.topo),
                "--output-dir", str(self.out), *extra]

    def test_full_dry_run_produces_all_files_with_valid_hashes(self):
        code, out, err = run_cli(self.base_args(extra=["--other-injections", "2030-01-01T02:00:00Z"]))
        self.assertEqual(code, 0, err)
        case = self.out / "case-t001"
        names = sorted(os.listdir(case))
        self.assertEqual(names, sorted(list(OUTPUT_FILES) + [MANIFEST_FILE]))
        m = json.loads((case / MANIFEST_FILE).read_text(encoding="utf-8"))
        self.assertIs(m["ventana_limpia"], True)
        self.assertTrue(m["dry_run"])
        for name, info in m["files"].items():
            data = (case / name).read_bytes()
            self.assertEqual(hashlib.sha256(data).hexdigest(), info["sha256"], name)
            self.assertEqual(len(data), info["bytes"])
        # No quedan carpetas temporales
        self.assertEqual([p for p in os.listdir(self.out) if p.startswith(".tmp")], [])

    def test_outputs_content(self):
        code, _, err = run_cli(self.base_args(extra=["--other-injections", "2030-01-01T02:00:00Z"]))
        self.assertEqual(code, 0, err)
        case = self.out / "case-t001"
        tr = json.loads((case / "traces_agg.json").read_text(encoding="utf-8"))
        self.assertFalse(tr["raw_spans_included"])
        self.assertNotIn("spanID", json.dumps(tr))
        for s in ("cartservice", "adservice", "shippingservice"):
            self.assertEqual(tr["service_trace_status"][s]["status"], "unavailable")
        self.assertEqual(tr["topology"]["excluded_edges"][0]["target"], "shoppingassistantservice")
        logs = [json.loads(line) for line in (case / "logs.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertTrue(logs)
        self.assertTrue(all(r["phase"] in ("PRE", "POST") for r in logs))
        met = json.loads((case / "metrics.json").read_text(encoding="utf-8"))
        multi = [s for s, v in met["services"].items() if len(v["pods"]) > 1]
        self.assertTrue(multi, "el backend sintetico tiene un servicio con dos pods")
        for s in multi:
            self.assertEqual(sum(p["most_recent"] for p in met["services"][s]["pods"]), 1)
        ips = json.loads((case / "ip_to_service.json").read_text(encoding="utf-8"))
        self.assertTrue(ips["cluster_ip"])
        ms = json.loads((case / "missing_signals.json").read_text(encoding="utf-8"))
        self.assertIn("jaeger", ms["summary"])

    def test_fails_without_other_injections(self):
        code, _, err = run_cli(self.base_args())
        self.assertEqual(code, 3)
        self.assertIn("--other-injections", err)
        self.assertFalse((self.out / "case-t001").exists())

    def test_allow_unknown_flag(self):
        code, _, err = run_cli(self.base_args(extra=["--allow-unknown-window-cleanliness"]))
        self.assertEqual(code, 0, err)
        m = json.loads((self.out / "case-t001" / MANIFEST_FILE).read_text(encoding="utf-8"))
        self.assertIs(m["ventana_limpia"], False)
        self.assertEqual(m["ventana_limpia_detalle"]["estado"], "no_comprobada")

    def test_overlapping_window_reported(self):
        code, _, err = run_cli(self.base_args(extra=["--other-injections", "2030-01-01T00:13:00Z"]))
        self.assertEqual(code, 0, err)
        m = json.loads((self.out / "case-t001" / MANIFEST_FILE).read_text(encoding="utf-8"))
        self.assertIs(m["ventana_limpia"], False)

    def test_existing_case_requires_overwrite(self):
        extra = ["--other-injections", "2030-01-01T02:00:00Z"]
        self.assertEqual(run_cli(self.base_args(extra=extra))[0], 0)
        code, _, err = run_cli(self.base_args(extra=extra))
        self.assertEqual(code, 2)
        self.assertIn("--overwrite", err)
        self.assertEqual(run_cli(self.base_args(extra=extra + ["--overwrite"]))[0], 0)

    def test_invalid_case_id_rejected(self):
        code, _, _ = run_cli(self.base_args(case="Caso_1", extra=["--allow-unknown-window-cleanliness"]))
        self.assertEqual(code, 2)

    def test_excluded_services_never_candidates(self):
        code, _, err = run_cli(self.base_args(extra=["--allow-unknown-window-cleanliness", "--candidates",
                                                     "frontend,loadgenerator,redis-cart,jaeger"]))
        self.assertEqual(code, 0, err)
        m = json.loads((self.out / "case-t001" / MANIFEST_FILE).read_text(encoding="utf-8"))
        self.assertEqual(m["parameters"]["candidates_effective"], ["frontend"])

    def test_dry_run_never_calls_real_kubectl(self):
        code, _, err = run_cli(self.base_args(extra=["--allow-unknown-window-cleanliness", "--kubectl",
                                                     "binario-que-no-existe"]))
        self.assertEqual(code, 0, err)


class PreflightTest(unittest.TestCase):
    def test_preflight_fails_with_instructions_when_endpoints_down(self):
        with tempfile.TemporaryDirectory(dir=pathlib.Path(__file__).resolve().parents[1]) as d:
            topo = pathlib.Path(d) / "t.txt"
            topo.write_text(TOPO, encoding="utf-8")
            cfg = Config(case_id="case-t002", t_inject=parse_utc("2030-01-01T00:00:00Z"), topology_file=str(topo),
                         output_dir=str(pathlib.Path(d) / "o"), prometheus_url="http://127.0.0.1:9",
                         loki_url="http://127.0.0.1:9", jaeger_url="http://127.0.0.1:9", other_injections=[],
                         http_timeout=2)
            k = ReadOnlyKubectl(runner=lambda *a, **k: self.fail("kubectl no debe llamarse"))
            class UnavailableHttp:
                def get_text(self, *args, **kwargs):
                    raise HttpError("synthetic: endpoint unavailable", 503)
            with self.assertRaises(PreflightError) as ctx:
                run_export(cfg, UnavailableHttp(), k)
            msg = str(ctx.exception)
            for word in ("prometheus", "loki", "port-forward"):
                self.assertIn(word, msg)
            self.assertFalse((pathlib.Path(d) / "o" / "case-t002").exists())


if __name__ == "__main__":
    unittest.main()
