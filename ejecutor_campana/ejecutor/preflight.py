"""Diagnostico independiente por comprobacion, sin cargar ningun plan."""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

from ejecutor.baseline import TARGET_SERVICES, baseline_from_live_json, load_all_baselines
from ejecutor.exporter import RealSubprocessRunner
from ejecutor.hygiene import all_pods_running_ready, no_residual_stresschaos
from ejecutor.kubeclient import CONTEXT, NAMESPACE
from ejecutor.monitoring import HttpClient, Prometheus
from ejecutor.runtime import get_json, kube, require_exporter, validate_pods, validate_rs


def writable_folder(path):
    if not os.path.isdir(path):
        raise ValueError("la carpeta no existe")
    with tempfile.NamedTemporaryFile(prefix=".preflight-", dir=path):
        pass


def outside_onedrive(path):
    resolved = Path(path).resolve()
    if any("onedrive" in part.lower() for part in resolved.parts):
        raise ValueError("AVISO: carpeta de salida dentro de OneDrive; use una ruta local fuera de OneDrive")
    for name in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
        root = os.environ.get(name)
        if root and (Path(root).resolve() == resolved or Path(root).resolve() in resolved.parents):
            raise ValueError("AVISO: carpeta de salida dentro de OneDrive")


def run_preflight(args):
    k = kube(args, readonly=True)
    http = HttpClient(args.http_timeout)
    prom = Prometheus(args.prometheus_url, http, diagnose_failures=True)
    results = []

    def check(label, fn):
        try:
            fn()
            print(f"PASS {label}")
            results.append(True)
        except Exception as exc:
            print(f"FAIL {label}: {exc}")
            results.append(False)

    def context():
        current = k.current_context().stdout.strip()
        if current != CONTEXT:
            raise ValueError(f"contexto actual {current!r}; esperado {CONTEXT}")

    def namespace():
        doc = get_json(k, "namespace", NAMESPACE, namespaced=False)
        if doc["metadata"]["name"] != NAMESPACE or doc["status"]["phase"] != "Active":
            raise ValueError("namespace incorrecto o no Active")

    def deployment(svc):
        base = load_all_baselines(args.campana_dir)[svc]
        diff = base.diff(baseline_from_live_json(svc, get_json(k, "deployment", svc)))
        if diff:
            raise ValueError("; ".join(diff))

    def ready():
        doc = validate_pods(get_json(k, "pods"))
        ok, problems = all_pods_running_ready(doc, TARGET_SERVICES + ("loadgenerator",))
        if not ok:
            raise ValueError("; ".join(problems))

    def loadgenerator():
        doc = get_json(k, "pods")
        if not any(p["metadata"].get("labels", {}).get("app") == "loadgenerator" for p in doc["items"]):
            raise ValueError("loadgenerator ausente")

    def chaos():
        doc = get_json(k, "stresschaos")
        if not isinstance(doc.get("items"), list):
            raise ValueError("StressChaos.items ausente")
        ok, names = no_residual_stresschaos(doc)
        if not ok:
            raise ValueError(f"StressChaos residual: {names}")

    def crd():
        doc = get_json(k, "crd", "stresschaos.chaos-mesh.org", namespaced=False)
        if doc["metadata"]["name"] != "stresschaos.chaos-mesh.org":
            raise ValueError("CRD StressChaos ausente")

    def exporter():
        require_exporter(args)
        result = RealSubprocessRunner()([sys.executable, "-B", "-m", "rca_exporter", "--help"], os.path.abspath(args.exporter_dir))
        if result.returncode or "--case-id" not in result.stdout:
            raise ValueError(f"rca_exporter --help fallo (codigo {result.returncode}): {result.stderr}")

    def topology():
        if not os.path.isfile(args.topology_file):
            raise ValueError("archivo de topologia no existe")

    check("contexto docker-desktop", context)
    check("namespace online-boutique", namespace)
    for svc in TARGET_SERVICES:
        check("Deployment base " + svc, lambda svc=svc: deployment(svc))
    check("pods JSON / Ready timestamps", lambda: validate_pods(get_json(k, "pods")))
    check("pods Running y Ready", ready)
    check("loadgenerator presente", loadgenerator)
    check("sin StressChaos residual", chaos)
    check("CRD Chaos Mesh", crd)
    for svc in TARGET_SERVICES:
        check("ReplicaSets JSON / RFC3339 UTC " + svc,
              lambda svc=svc: validate_rs(get_json(k, "rs", "-l", "app=" + svc)))
    check("Prometheus responde", lambda: http.get(args.prometheus_url.rstrip("/") + "/-/ready"))
    check("Loki responde", lambda: http.get(args.loki_url.rstrip("/") + "/ready"))
    check("Jaeger responde", lambda: http.get(args.jaeger_url.rstrip("/") + "/api/services"))
    check("memoria currencyservice numerica", prom.currency)
    check("memoria y limite Jaeger numericos", prom.jaeger_ratio)
    check("rca_exporter --help", exporter)
    check("salida existente y escribible", lambda: writable_folder(args.output_dir))
    check("privada existente y escribible", lambda: writable_folder(os.path.dirname(os.path.abspath(args.registro_privado))))
    check("topologia existe", topology)
    check("salida fuera de OneDrive", lambda: outside_onedrive(args.output_dir))
    return 0 if all(results) else 1
