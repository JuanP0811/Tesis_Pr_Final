"""Composicion de las dependencias reales; sin efectos al importar."""
from __future__ import annotations

import datetime
import json
import os
import re
import sys
from pathlib import Path

from ejecutor.baseline import TARGET_SERVICES, baseline_from_live_json, load_all_baselines
from ejecutor.clock import RealClock
from ejecutor.commandlog import CommandLog
from ejecutor.exporter import ExporterClient, RealSubprocessRunner
from ejecutor.hygiene import HygieneChecker
from ejecutor.kubeclient import (CONTEXT, NAMESPACE, ATTEMPT_ANNOTATION, CASE_ANNOTATION,
                                ForbiddenKubectlCommand, KubectlRunner, SubprocessExecutor)
from ejecutor.monitoring import HttpClient, Prometheus
from ejecutor.privatelog import PrivateTruthLog
from ejecutor.runner import Campaign, SIGNAL_METRICS_BY_SERVICE
from ejecutor.state import CampaignState


def parse_utc(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z", value):
        raise ValueError(f"timestamp no RFC3339 UTC: {value!r}")
    return datetime.datetime.fromisoformat(value[:-1] + "+00:00")


class ReadOnlyExecutor:
    """Puerta adicional: incluso un metodo mutante llamado por error se rechaza."""
    def __init__(self, executor):
        self.executor = executor

    def __call__(self, argv):
        tail = list(argv[3:])
        if not tail or not (tail[0] in ("get", "describe", "logs") or tail == ["config", "current-context"]):
            raise ForbiddenKubectlCommand("preflight acepta SOLO comandos de lectura")
        return self.executor(argv)


def kube(args, readonly=False, command_log=None):
    executor = SubprocessExecutor()
    if readonly:
        executor = ReadOnlyExecutor(executor)
    return KubectlRunner(kubectl_bin=args.kubectl, executor=executor, command_log=command_log)


def get_json(kubectl, resource, *args, namespaced=True):
    tail = [resource] + list(args)
    if namespaced:
        tail += ["-n", NAMESPACE]
    result = kubectl.get(tail + ["-o", "json"])
    try:
        doc = json.loads(result.stdout)
        if not isinstance(doc, dict):
            raise ValueError("se esperaba objeto JSON")
        return doc
    except ValueError as exc:
        raise RuntimeError(f"kubectl get {resource}: JSON invalido: {exc}") from exc


def validate_pods(doc):
    if not isinstance(doc.get("items"), list) or not doc["items"]:
        raise ValueError("pods.items debe ser una lista no vacia")
    for pod in doc["items"]:
        if not pod["metadata"]["name"]:
            raise ValueError("pod sin nombre")
        parse_utc(pod["metadata"]["creationTimestamp"])
        status = pod["status"]
        if not isinstance(status["containerStatuses"], list) or not status["containerStatuses"]:
            raise ValueError("containerStatuses ausente/vacio")
        for container in status["containerStatuses"]:
            if not isinstance(container["restartCount"], int):
                raise ValueError("restartCount no entero")
        ready = next(c for c in status["conditions"] if c["type"] == "Ready")
        parse_utc(ready["lastTransitionTime"])
    return doc


def validate_rs(doc):
    if not isinstance(doc.get("items"), list) or not doc["items"]:
        raise ValueError("rs.items debe ser una lista no vacia")
    for rs in doc["items"]:
        if not rs["metadata"].get("uid") and not rs["metadata"].get("name"):
            raise ValueError("ReplicaSet sin nombre ni uid")
        parse_utc(rs["metadata"]["creationTimestamp"])
    return doc


def validate_chaos_list(doc):
    if not isinstance(doc.get("items"), list):
        raise ValueError("StressChaos.items debe ser lista")
    for obj in doc["items"]:
        if not obj["metadata"]["name"]:
            raise ValueError("StressChaos sin nombre")
    return doc


def validate_networkchaos_list(doc):
    if not isinstance(doc.get("items"), list):
        raise ValueError("NetworkChaos.items debe ser lista")
    for obj in doc["items"]:
        if not obj["metadata"]["name"]:
            raise ValueError("NetworkChaos sin nombre")
    return doc


def other_chaos_objects(kubectl):
    """Descubre todos los otros CRD *Chaos, sin mutarlos ni asumir lista vacia.

    StressChaos/NetworkChaos se consultan por sus proveedores dedicados. Ante
    permisos insuficientes, CRD malformado o fallo de lectura se propaga el error.
    """
    crds = get_json(kubectl, "crd", namespaced=False)
    if not isinstance(crds.get("items"), list):
        raise ValueError("CRD.items debe ser lista para descubrir otros Chaos")
    items = []
    for crd in crds["items"]:
        kind = crd["spec"]["names"]["kind"]
        if not kind.endswith("Chaos") or kind in ("StressChaos", "NetworkChaos"):
            continue
        namespaced = crd["spec"]["scope"] == "Namespaced"
        name = crd["metadata"]["name"]
        objects = validate_chaos_list(get_json(kubectl, name, namespaced=namespaced))
        items.extend(dict(obj, kind=obj.get("kind") or kind) for obj in objects["items"])
    return {"items": items}


def require_exporter(args):
    if not args.exporter_dir:
        raise ValueError("--exporter-dir es obligatorio para la ejecucion real")
    if not os.path.isdir(args.exporter_dir):
        raise ValueError("--exporter-dir no es una carpeta existente")


def load_signal_bands(path, services):
    """Validar cobertura y muestras antes de crear dependencias del cluster."""
    from ejecutor.signal_check import band_from_baseline
    if not path:
        raise ValueError("--signal-baseline es obligatorio para run --confirm-real")
    try:
        with open(path, encoding="utf-8") as fh:
            baseline = json.load(fh)
    except (OSError, ValueError) as exc:
        raise ValueError(f"--signal-baseline: no se puede leer JSON valido: {exc}") from exc
    bands = {}
    for service in services:
        bands[service] = {}
        for metric in SIGNAL_METRICS_BY_SERVICE.get(service, ("cpu", "mem")):
            values = baseline.get(service) if isinstance(baseline, dict) else None
            if not isinstance(values, dict) or metric not in values:
                raise ValueError(f"--signal-baseline: falta {service}/{metric}")
            try:
                if not isinstance(values[metric], list):
                    raise ValueError("se esperaba lista de muestras")
                bands[service][metric] = band_from_baseline(values[metric])
            except (TypeError, ValueError, OverflowError) as exc:
                raise ValueError(f"--signal-baseline: {service}/{metric} invalida: {exc}") from exc
    return bands


def build_campaign(args):
    require_exporter(args)
    output = Path(args.output_dir).resolve()
    for name, path in (("registro privado", args.registro_privado), ("estado", args.estado_out)):
        resolved = Path(path).resolve()
        if resolved == output or output in resolved.parents:
            raise ValueError(f"{name} debe quedar fuera de la carpeta de casos")
    baselines = load_all_baselines(args.campana_dir)
    # restore no inyecta ni usa (c); la prueba en seco no llega a esta funcion.
    signal_bands = (load_signal_bands(getattr(args, "signal_baseline", None), baselines)
                    if args.subcommand == "run" else {})
    clock = RealClock()
    private = os.path.abspath(args.registro_privado)
    commands = CommandLog(private + ".comandos.log")
    kubectl = kube(args, command_log=commands)
    prom = Prometheus(args.prometheus_url, HttpClient(args.http_timeout))
    exporter = ExporterClient(os.path.abspath(args.exporter_dir), python_bin=sys.executable)
    original_runner = exporter.runner

    def export_runner(argv, cwd):
        argv = list(argv) + ["--prometheus-url", args.prometheus_url, "--loki-url", args.loki_url,
                            "--jaeger-url", args.jaeger_url, "--kubectl", os.path.abspath(args.kubectl) if os.path.isfile(args.kubectl) else args.kubectl,
                            "--namespace", NAMESPACE, "--jaeger-memory-guard", str(args.jaeger_memory_guard),
                            "--http-timeout", str(args.http_timeout)]
        result = original_runner(argv, cwd)
        commands.record(argv, result.returncode)
        return result

    exporter.runner = export_runner
    state = CampaignState.load_or_new(args.estado_out)
    params = vars(args).copy()
    params["strict_ready_time"] = True

    def verify_restore(entry):
        doc = get_json(kubectl, "deployment", entry.service)
        diff = baselines[entry.service].diff(baseline_from_live_json(entry.service, doc))
        if entry.type in ("oom", "crashloop", "restore"):
            annotations = doc["spec"]["template"].get("metadata", {}).get("annotations", {})
            if any(key in annotations for key in (ATTEMPT_ANNOTATION, CASE_ANNOTATION)):
                diff.append("anotaciones de intento persistentes")
        if diff:
            raise RuntimeError("Deployment no restaurado: " + "; ".join(diff))
        if entry.type in ("cpu", "memory"):
            if any(obj["metadata"]["name"] == "inj-" + entry.case_id for obj in get_json(kubectl, "stresschaos")["items"]):
                raise RuntimeError("StressChaos persiste despues de restaurar")
        if entry.type in ("delay", "loss"):
            if any(obj["metadata"]["name"] == "inj-" + entry.case_id for obj in get_json(kubectl, "networkchaos")["items"]):
                raise RuntimeError("NetworkChaos persiste despues de restaurar")

    return Campaign(
        kubectl=kubectl, exporter=exporter,
        hygiene_checker=HygieneChecker(kubectl, prom.currency, clock), clock=clock,
        truth_log=PrivateTruthLog(private), state=state, params=params,
        output_dir_cases=str(output), topology_file=os.path.abspath(args.topology_file),
        manifests_dir=private + ".manifiestos",
        stresschaos_template_cpu=os.path.join(os.path.dirname(__file__), "..", "infra", "smoke-cpu-checkout.yaml"),
        stresschaos_template_mem=os.path.join(os.path.dirname(__file__), "..", "infra", "smoke-mem-checkout.yaml"),
        networkchaos_template_delay=os.path.join(os.path.dirname(__file__), "..", "infra", "smoke-delay-checkout.yaml"),
        networkchaos_template_loss=os.path.join(os.path.dirname(__file__), "..", "infra", "smoke-loss-checkout.yaml"),
        networkchaos_list_provider=lambda: validate_networkchaos_list(get_json(kubectl, "networkchaos")),
        networkchaos_get_provider=lambda name: get_json(kubectl, "networkchaos", name),
        deployments_provider=lambda: {"items": [get_json(kubectl, "deployment", svc) for svc in TARGET_SERVICES]},
        prometheus_query_fn=prom.service_metric if signal_bands else None,
        prometheus_range_query_fn=prom.service_metric_range if signal_bands else None,
        signal_bands=signal_bands,
        other_chaos_list_provider=lambda: other_chaos_objects(kubectl),
        pods_provider=lambda: validate_pods(get_json(kubectl, "pods")),
        stresschaos_list_provider=lambda: validate_chaos_list(get_json(kubectl, "stresschaos")),
        rs_provider=lambda svc: validate_rs(get_json(kubectl, "rs", "-l", "app=" + svc)),
        stresschaos_get_provider=lambda name: get_json(kubectl, "stresschaos", name),
        base_env_values={svc: base.env for svc, base in baselines.items()},
        baselines=baselines,
        jaeger_ratio_provider=prom.jaeger_ratio, restore_verifier=verify_restore)


def restore_campaign(campaign, campana_dir):
    """Solo las mutaciones de la allowlist; comprobar despues contra snapshots."""
    k = campaign.kubectl
    for obj in campaign.stresschaos_list_provider()["items"]:
        name = obj["metadata"]["name"]
        if name.startswith("inj-"):
            k.delete_stresschaos(name)
    if campaign.networkchaos_list_provider:
        for obj in campaign.networkchaos_list_provider()["items"]:
            name = obj["metadata"]["name"]
            if name.startswith("inj-"):
                k.delete_networkchaos(name)
    baselines = load_all_baselines(campana_dir)
    from ejecutor.plan import PlanEntry
    for svc, base in baselines.items():
        entry = PlanEntry(0, "case-manual", "restore", svc)
        campaign.execution_log.event(entry, "restaurando_manual")
        k.patch_attempt_template(svc, memory_limit=base.limits_memory,
                                 memory_request=base.requests_memory)
        live = baseline_from_live_json(svc, get_json(k, "deployment", svc))
        for var in live.env.keys() - base.env.keys():
            k.set_env_unset(svc, var)
        for var, value in base.env.items():
            if value is not None:
                k.set_env_value(svc, var, value)
        k.patch_deployment_strategy(svc, {"type": base.strategy_type,
                                          "rollingUpdate": {"maxSurge": base.max_surge, "maxUnavailable": base.max_unavailable}})
        k.rollout_status(svc)
        doc = get_json(k, "deployment", svc)
        differences = base.diff(baseline_from_live_json(svc, doc))
        annotations = doc["spec"]["template"].get("metadata", {}).get("annotations", {})
        if any(key in annotations for key in (ATTEMPT_ANNOTATION, CASE_ANNOTATION)):
            differences.append("anotaciones de intento persistentes")
        if differences:
            raise RuntimeError(f"restauracion no coincide con base: {svc}: {differences}")
        campaign.execution_log.event(entry, "restaurado_manual", returncode=0)
