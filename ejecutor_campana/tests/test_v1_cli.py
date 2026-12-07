from __future__ import annotations

import datetime
import json
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from ejecutor.baseline import TARGET_SERVICES
from ejecutor.yamlmini import load_yaml

ROOT = Path(__file__).resolve().parents[1]


class TestRealCliWithDoubles(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="campaign-v1-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.fake = self.root / "kubectl.py"
        shutil.copyfile(ROOT / "tests" / "fake_kubectl.py", self.fake)
        self.exporter = self.root / "exporter"
        self.exporter.mkdir()
        shutil.copyfile(ROOT / "tests" / "fake_exporter.py", self.exporter / "rca_exporter.py")
        self.output = self.root / "cases"
        self.output.mkdir()
        self.private = self.root / "private"
        self.private.mkdir()
        self.truth = self.private / "truth.jsonl"
        self.topology = self.root / "topology.txt"
        self.topology.write_text("frontend -> checkoutservice:5050\n", encoding="utf-8")
        self.state = self.private / "state.json"
        self.signal_baseline = self.private / "signal_baseline.json"
        self.signal_baseline.write_text(json.dumps({svc: {"cpu": [10], "mem": [10]} for svc in TARGET_SERVICES}), encoding="utf-8")
        old = "2026-01-01T00:00:00Z"
        # Ya calentado (>=10 min), pero sin restart de higiene por edad (>90 min).
        # El calentamiento de pods nuevos se prueba con reloj virtual en test_fase4.
        created = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=20)).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.cluster = {
            "deployments": {svc: load_yaml((ROOT / "campana" / (svc + "_deployment.yaml")).read_text(encoding="utf-8")) for svc in TARGET_SERVICES},
            "pods": {"items": [{"metadata": {"name": svc + "-abc-1", "labels": {"app": svc}, "creationTimestamp": created},
                                 "status": {"phase": "Running", "conditions": [{"type": "Ready", "status": "True", "lastTransitionTime": old}],
                                            "containerStatuses": [{"restartCount": 0}]}} for svc in TARGET_SERVICES + ("loadgenerator",)]},
            "chaos": []}
        self.save_cluster()
        self.ratios = [0.1]
        self.fail_http = False
        self.invalid_prom = False
        self.currency_mib = 10
        self.queries = []
        self.prometheus_rows = None
        fixture = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                if fixture.fail_http:
                    self.send_error(503, "backend simulado caido")
                    return
                self.send_response(200)
                self.end_headers()
                if self.path.startswith("/api/v1/query"):
                    q = parse_qs(urlparse(self.path).query)["query"][0]
                    fixture.queries.append(q)
                    if urlparse(self.path).path == "/api/v1/query_range":
                        params = parse_qs(urlparse(self.path).query)
                        start, end = float(params["start"][0]), float(params["end"][0])
                        step = float(params["step"][0])
                        rows = [] if fixture.invalid_prom else [{"metric": {}, "values": [
                            [start + i * step, "10"] for i in range(int((end - start) / step) + 1)]}]
                        self.wfile.write(json.dumps({"status": "success", "data": {
                            "resultType": "matrix", "result": rows}}).encode())
                        return
                    if fixture.prometheus_rows is not None:
                        rows = fixture.prometheus_rows(q)
                        self.wfile.write(json.dumps({"status": "success", "data": {"resultType": "vector", "result": rows}}).encode())
                        return
                    if q.startswith("sum(") and ("container_cpu_usage_seconds_total" in q or "container_memory_working_set_bytes" in q):
                        value, metric = 10, {}
                    elif "currencyservice" in q:
                        value, metric = fixture.currency_mib, {}
                    elif "resource_limits" in q:
                        value, metric = 100, {"pod": "jaeger-abc"}
                    else:
                        ratio = fixture.ratios[0]
                        if len(fixture.ratios) > 1:
                            fixture.ratios.pop(0)
                        value, metric = 100 * ratio, {"pod": "jaeger-abc"}
                    rows = [] if fixture.invalid_prom else [{"metric": metric, "value": [0, str(value)]}]
                    self.wfile.write(json.dumps({"status": "success", "data": {"resultType": "vector", "result": rows}}).encode())
                else:
                    self.wfile.write(b'{}')

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.stop_server)
        self.url = "http://127.0.0.1:" + str(self.server.server_port)
        self.plan = self.private / "plan.json"
        self.entries = [
            {"order_index": 0, "case_id": "case-dev1001", "type": "cpu", "service": "checkoutservice", "var": None},
            {"order_index": 1, "case_id": "case-dev1002", "type": "memory", "service": "productcatalogservice", "var": None},
            {"order_index": 2, "case_id": "case-dev1003", "type": "oom", "service": "currencyservice", "var": None},
            {"order_index": 3, "case_id": "case-dev1004", "type": "crashloop", "service": "checkoutservice", "var": "SHIPPING_SERVICE_ADDR"}]
        self.plan.write_text(json.dumps({"cases": self.entries}), encoding="utf-8")

    def stop_server(self):
        self.server.shutdown()
        self.server.server_close()

    def save_cluster(self):
        (self.root / "cluster.json").write_text(json.dumps(self.cluster), encoding="utf-8")

    def read_cluster(self):
        return json.loads((self.root / "cluster.json").read_text(encoding="utf-8"))

    def records(self, path):
        return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines()]

    def cli(self, action, *extra):
        args = [sys.executable, "-B", "-m", "ejecutor", action,
                "--kubectl", str(self.fake), "--exporter-dir", str(self.exporter),
                "--campana-dir", str(ROOT / "campana"), "--registro-privado", str(self.truth),
                "--output-dir", str(self.output), "--topology-file", str(self.topology),
                "--estado-out", str(self.state), "--prometheus-url", self.url,
                "--loki-url", self.url, "--jaeger-url", self.url, "--http-timeout", "0.3"]
        if action in ("run", "restore"):
            args += ["--confirm-real"]
        if action == "run":
            args += ["--plan", str(self.plan), "--pre-seconds", "0", "--post-seconds", "0",
                     "--export-delay-seconds", "0", "--settle-after-ready-seconds", "0",
                     "--hygiene-wait-seconds", "0", "--jaeger-wait-seconds", "0"]
            args += ["--separation-margin-seconds", "0", "--same-service-cooldown-buffer-seconds", "0",
                     "--signal-baseline", str(self.signal_baseline), "--signal-step-seconds", "0.01"]
        # El proceso completo lanza muchos dobles Python (costosos en Windows).
        # El timeout de restauracion sigue acotado por rollout_timeout_s;
        # este limite global permite que el CLI termine y reporte sus errores.
        return subprocess.run(args + list(extra), cwd=str(ROOT), capture_output=True, text=True, timeout=180)

    def test_all_four_types_restore_and_private_truth(self):
        result = self.cli("run")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        records = self.records(self.truth)
        self.assertEqual([r["type"] for r in records], [e["type"] for e in self.entries])
        self.assertTrue(all(r["restore_result"] == "ok" and r["export_result"] == "ok" for r in records))
        calls = self.records(self.root / "calls.jsonl")
        for svc in ("currencyservice", "checkoutservice"):
            rollout = max(i for i, call in enumerate(calls)
                          if call[2:5] == ["rollout", "status", "deployment/" + svc])
            # Tras verificar el Deployment: un sondeo pods/RS, y luego la
            # lectura externa de contaminacion. Ninguna espera repetida.
            self.assertEqual([call[2:4] for call in calls[rollout + 1:rollout + 5]],
                             [["get", "deployment"], ["get", "pods"],
                              ["get", "rs"], ["get", "pods"]])
        for svc in TARGET_SERVICES:
            live = self.read_cluster()
            active = [rs for rs in live["replicasets"][svc] if rs["spec"]["replicas"] > 0]
            self.assertEqual(len(active), 1)
            template_hash = active[0]["metadata"]["labels"]["pod-template-hash"]
            self.assertTrue(all(p["metadata"]["labels"]["pod-template-hash"] == template_hash
                                for p in live["pods"]["items"] if p["metadata"]["labels"]["app"] == svc))
        from ejecutor.baseline import baseline_from_live_json, load_all_baselines
        for svc, base in load_all_baselines(str(ROOT / "campana")).items():
            self.assertEqual(base.diff(baseline_from_live_json(svc, self.read_cluster()["deployments"][svc])), [])
        self.assertEqual(self.read_cluster()["chaos"], [])
        exports = self.records(self.exporter / "exports.jsonl")
        self.assertEqual(len(exports), 4)
        self.assertTrue(all(Path(e["cwd"]) == self.exporter for e in exports))
        self.assertIn("--prometheus-url", exports[0]["argv"])
        self.assertIn("--other-injections", exports[1]["argv"])
        self.assertTrue(Path(str(self.truth) + ".comandos.log").is_file())
        public = (self.output / "ejecucion.log").read_text(encoding="utf-8")
        for word in [e["type"] for e in self.entries] + list(TARGET_SERVICES) + ["SHIPPING_SERVICE_ADDR"]:
            self.assertNotIn(word, public)
        for record in self.records(self.output / "ejecucion.log"):
            self.assertEqual(set(record), {"case_id", "fase", "ts_utc"})
        private = self.records(str(self.truth) + ".ejecucion.log")
        self.assertTrue(all("duration_seconds" in r and "type" in r and "service" in r for r in private))
        self.assertTrue(any(r.get("ratio") == 0.1 for r in private))

    def test_pilot_limit_and_resume_only_requested_private_location(self):
        result = self.cli("run", "--dev-run", "--limit", "2")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(self.records(self.truth)), 2)
        self.assertEqual(list(self.root.rglob("truth.jsonl")), [self.truth])
        self.assertEqual(sorted(p.name for p in self.output.iterdir()), ["case-dev1001", "case-dev1002", "ejecucion.log"])
        result = self.cli("run", "--resume")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(self.records(self.truth)), 4)
        self.assertEqual(len(json.loads(self.state.read_text())["completed_case_ids"]), 4)

    def test_restore_failure_stops_before_next_case(self):
        self.cluster["fail_restore"] = True
        self.save_cluster()
        result = self.cli("run")
        self.assertEqual(result.returncode, 1)
        records = self.records(self.truth)
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["restore_result"], "fallido")
        self.assertEqual(json.loads(self.state.read_text())["completed_case_ids"], [])
        self.assertIn("Restauracion fallida", result.stderr)

    def test_restore_command_returns_to_baseline(self):
        container = self.cluster["deployments"]["currencyservice"]["spec"]["template"]["spec"]["containers"][0]
        container["resources"]["limits"]["memory"] = "24Mi"
        self.cluster["deployments"]["checkoutservice"]["spec"]["template"]["spec"]["containers"][0]["env"] = []
        self.cluster["chaos"] = ["inj-orphan"]
        self.save_cluster()
        result = self.cli("restore")
        self.assertEqual(result.returncode, 0, result.stderr)
        from ejecutor.baseline import baseline_from_live_json, load_all_baselines
        live = self.read_cluster()
        for svc, base in load_all_baselines(str(ROOT / "campana")).items():
            self.assertEqual(base.diff(baseline_from_live_json(svc, live["deployments"][svc])), [])
        self.assertEqual(live["chaos"], [])

    def test_preflight_healthy_read_only(self):
        result = self.cli("preflight")
        # Los temporales pueden estar dentro del workspace OneDrive por custodia.
        in_onedrive = "onedrive" in str(self.output).lower()
        self.assertEqual(result.returncode, 1 if in_onedrive else 0, result.stdout + result.stderr)
        failures = [line for line in result.stdout.splitlines() if line.startswith("FAIL")]
        self.assertEqual(len(failures), 1 if in_onedrive else 0)
        if in_onedrive:
            self.assertTrue(failures[0].startswith("FAIL salida fuera de OneDrive:"))
        self.assertFalse(self.truth.exists())
        self.assertFalse(self.state.exists())
        self.assertEqual(list(self.output.iterdir()), [])
        calls = self.records(self.root / "calls.jsonl")
        self.assertTrue(all(c[2] in ("get", "config") for c in calls))
        self.assertNotIn("case-dev", result.stdout)

    def test_preflight_wrong_context(self):
        self.cluster["context"] = "wrong-context"
        self.save_cluster()
        result = self.cli("preflight")
        self.assertEqual(result.returncode, 1)
        self.assertIn("FAIL contexto", result.stdout)
        self.assertIn("wrong-context", result.stdout)

    def test_preflight_altered_deployment(self):
        self.cluster["deployments"]["currencyservice"]["spec"]["template"]["spec"]["containers"][0]["resources"]["limits"]["memory"] = "24Mi"
        self.save_cluster()
        result = self.cli("preflight")
        self.assertEqual(result.returncode, 1)
        self.assertIn("FAIL Deployment base currencyservice: limits_memory", result.stdout)

    def test_preflight_pod_not_ready(self):
        self.cluster["not_ready"] = True
        self.save_cluster()
        result = self.cli("preflight")
        self.assertEqual(result.returncode, 1)
        self.assertIn("FAIL pods Running y Ready", result.stdout)

    def test_preflight_request_memory_differs_from_snapshot(self):
        self.cluster["deployments"]["currencyservice"]["spec"]["template"]["spec"]["containers"][0]["resources"]["requests"]["memory"] = "48Mi"
        self.save_cluster()
        result = self.cli("preflight")
        self.assertEqual(result.returncode, 1)
        self.assertIn("FAIL Deployment base currencyservice: requests_memory: base='64Mi' vivo='48Mi'", result.stdout)

    def test_restore_command_restores_both_memory_fields(self):
        container = self.cluster["deployments"]["currencyservice"]["spec"]["template"]["spec"]["containers"][0]
        container["resources"]["limits"]["memory"] = "24Mi"
        container["resources"]["requests"]["memory"] = "24Mi"
        self.save_cluster()
        result = self.cli("restore")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        from ejecutor.baseline import load_all_baselines
        base = load_all_baselines(str(ROOT / "campana"))["currencyservice"]
        resources = self.read_cluster()["deployments"]["currencyservice"]["spec"]["template"]["spec"]["containers"][0]["resources"]
        self.assertEqual(resources["limits"]["memory"], base.limits_memory)
        self.assertEqual(resources["requests"]["memory"], base.requests_memory)

    def test_preflight_prometheus_down(self):
        self.fail_http = True
        result = self.cli("preflight")
        self.assertEqual(result.returncode, 1)
        self.assertIn("FAIL Prometheus responde", result.stdout)
        self.assertIn("HTTP no responde", result.stdout)

    def test_preflight_residual_chaos(self):
        self.cluster["chaos"] = ["inj-old"]
        self.save_cluster()
        result = self.cli("preflight")
        self.assertEqual(result.returncode, 1)
        self.assertIn("FAIL sin StressChaos residual: StressChaos residual", result.stdout)

    def test_preflight_onedrive_warning_is_failure(self):
        self.output = self.root / "OneDrive" / "cases"
        self.output.mkdir(parents=True)
        result = self.cli("preflight")
        self.assertEqual(result.returncode, 1)
        self.assertIn("FAIL salida fuera de OneDrive: AVISO", result.stdout)

    def test_preflight_invalid_rs_timestamp(self):
        self.cluster["rs_timestamp"] = "2026-01-01T00:00:00+03:00"
        self.save_cluster()
        result = self.cli("preflight")
        self.assertEqual(result.returncode, 1)
        self.assertIn("FAIL ReplicaSets JSON / RFC3339 UTC", result.stdout)

    def test_no_default_when_prometheus_has_no_series(self):
        self.invalid_prom = True
        result = self.cli("run", "--dev-run", "--limit", "1")
        self.assertEqual(result.returncode, 1)
        self.assertIn("consulta sin series", result.stderr)
        self.assertFalse(self.truth.exists())
        self.assertEqual(self.read_cluster()["chaos"], [])

    def test_jaeger_exhaustion_is_resumable(self):
        self.ratios = [0.9]
        result = self.cli("run", "--dev-run", "--limit", "1")
        self.assertEqual(result.returncode, 1)
        self.assertIn("Jaeger supera el umbral", result.stderr)
        self.assertEqual(json.loads(self.state.read_text())["phase"], "guarda_agotada")
        self.assertEqual(self.read_cluster()["chaos"], [])
        self.ratios = [0.1]
        result = self.cli("run", "--resume", "--dev-run", "--limit", "1")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_jaeger_wait_then_healthy(self):
        self.ratios = [0.9, 0.1]
        result = self.cli("run", "--dev-run", "--limit", "1", "--jaeger-wait-seconds", "1")
        self.assertEqual(result.returncode, 0, result.stderr)
        log = self.records(str(self.truth) + ".ejecucion.log")
        self.assertTrue(any(r.get("waited_seconds", 0) >= 1 and r.get("ratio") == 0.1 for r in log))

    def test_hygiene_cleans_during_wait(self):
        self.cluster["dirty_pod_reads"] = 1
        self.cluster["dirty_chaos_reads"] = 1
        self.save_cluster()
        result = self.cli("run", "--dev-run", "--limit", "1", "--hygiene-wait-seconds", "5")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertGreaterEqual(self.records(self.truth)[0]["hygiene_waited_seconds"], 1)

    def test_hygiene_exhaustion(self):
        self.cluster["not_ready"] = True
        self.save_cluster()
        result = self.cli("run", "--hygiene-wait-seconds", "1")
        self.assertEqual(result.returncode, 1)
        self.assertTrue(all(r.get("estado") in ("reintento", "excluido") for r in self.records(self.truth)))
        self.assertEqual(len(json.loads(self.state.read_text())["excluded_case_ids"]), len(self.entries))
        self.assertEqual(self.read_cluster()["chaos"], [])

    def test_settle_uses_ready_time_already_elapsed(self):
        result = self.cli("run", "--dev-run", "--limit", "1", "--settle-after-ready-seconds", "600")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.records(self.truth)[0]["settle_waited_seconds"], 0)

    def test_exporter_dir_required_in_real_path(self):
        result = self.cli("run", "--exporter-dir", "")
        self.assertEqual(result.returncode, 1)
        self.assertIn("--exporter-dir es obligatorio", result.stderr)

    def test_currency_memory_http_triggers_one_restart(self):
        self.currency_mib = 78
        result = self.cli("run", "--dev-run", "--limit", "1")
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = self.records(self.root / "calls.jsonl")
        restarts = [c for c in calls if c[2:4] == ["rollout", "restart"]]
        self.assertEqual(len(restarts), 1)
        self.assertIn("deployment/currencyservice", restarts[0])
        self.assertTrue(any("container_memory_working_set_bytes" in q and "currencyservice" in q for q in self.queries))

    def test_network_types_through_cli_and_manual_cleanup(self):
        entries = [{"order_index": i, "case_id": f"case-dev{1001+i}", "type": kind,
                    "service": "checkoutservice", "var": None} for i, kind in enumerate(("delay", "loss"))]
        self.plan.write_text(json.dumps({"cases": entries}), encoding="utf-8")
        result = self.cli("run", "--require-clean-window")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([r["t_inject_source"] for r in self.records(self.truth)],
                         ["networkchaos_creationTimestamp"] * 2)
        self.assertEqual(self.read_cluster()["networkchaos"], [])
        self.cluster = self.read_cluster()
        self.cluster["networkchaos"] = ["inj-orphan", "keep-unrelated"]
        self.save_cluster()
        result = self.cli("restore")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.read_cluster()["networkchaos"], ["keep-unrelated"])

    def test_podchaos_discovered_and_blocks_cli_injection(self):
        self.cluster["extra_chaos"] = {"podchaos.chaos-mesh.org": ["foreign-chaos"]}
        self.save_cluster()
        result = self.cli("run", "--dev-run", "--limit", "1")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(self.records(self.truth)[-1]["estado"], "excluido")
        calls = self.records(self.root / "calls.jsonl")
        self.assertFalse(any(c[2] in ("apply", "patch", "set") for c in calls))
        self.assertTrue(any("podchaos.chaos-mesh.org" in c for c in calls))

    def test_retry_plan_two_identical_oom_cases_end_to_end(self):
        from ejecutor.kubeclient import ATTEMPT_ANNOTATION, CASE_ANNOTATION
        result = subprocess.run([sys.executable, "-B", "-m", "ejecutor", "plan", "--seed", "42",
                                 "--plan-spec", str(ROOT / "campana" / "plan_retry_spec.json"),
                                 "--dev-run", "--plan-out", str(self.plan)],
                                cwd=str(ROOT), capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        cases = json.loads(self.plan.read_text())["cases"]
        self.assertEqual(len(cases), 2)
        self.assertEqual([(c["type"], c["service"], c["var"]) for c in cases],
                         [("oom", "currencyservice", None)] * 2)
        result = self.cli("run", "--dev-run")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        records = self.records(self.truth)
        self.assertEqual(len(records), 2)
        self.assertTrue(all(r["error"] is None and r["export_result"] == "ok" and
                            r["restore_result"] == "ok" for r in records))
        live = self.read_cluster()
        events = [e for e in live["template_events"] if ATTEMPT_ANNOTATION in
                  e["template"].get("metadata", {}).get("annotations", {})]
        self.assertEqual(len(events), 2)
        self.assertFalse(any(e["reused"] for e in events))
        self.assertNotEqual(events[0]["metadata"]["uid"], events[1]["metadata"]["uid"])
        self.assertEqual([e["template"]["metadata"]["annotations"][ATTEMPT_ANNOTATION] for e in events], ["1", "1"])
        self.assertEqual([e["template"]["metadata"]["annotations"][CASE_ANNOTATION] for e in events], [c["case_id"] for c in cases])
        self.assertEqual(len(self.records(self.exporter / "exports.jsonl")), 2)
        self.assertEqual(json.loads(self.state.read_text())["case_attempts"], {c["case_id"]: 1 for c in cases})
        annotations = live["deployments"]["currencyservice"]["spec"]["template"]["metadata"].get("annotations", {})
        self.assertNotIn(ATTEMPT_ANNOTATION, annotations)
        self.assertNotIn(CASE_ANNOTATION, annotations)

    def test_manual_restore_removes_attempt_annotations_preserves_unrelated(self):
        from ejecutor.kubeclient import ATTEMPT_ANNOTATION, CASE_ANNOTATION
        for svc in TARGET_SERVICES:
            self.cluster["deployments"][svc]["spec"]["template"]["metadata"]["annotations"] = {
                ATTEMPT_ANNOTATION: "9", CASE_ANNOTATION: "case-2001", "example.org/note": "keep"}
        self.save_cluster()
        result = self.cli("restore")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        for deployment in self.read_cluster()["deployments"].values():
            self.assertEqual(deployment["spec"]["template"]["metadata"]["annotations"], {"example.org/note": "keep"})
