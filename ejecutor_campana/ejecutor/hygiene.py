"""Comprobaciones de higiene antes de inyectar (seccion 'Higiene entre casos').

Funciones puras + un `HygieneChecker` que las conecta con dependencias
inyectables (kubectl, consulta a Prometheus, reloj) para poder probarlas
sin red ni cluster.

Forma SUPUESTA de pods_json y stresschaos_list_json: ver contamination.py y
tinject.py; no verificado contra cluster real.
"""
from __future__ import annotations

import datetime
from dataclasses import dataclass
from typing import Callable

CURRENCY_AGE_THRESHOLD_MINUTES = 90
CURRENCY_MEMORY_THRESHOLD_MIB = 77


def all_pods_running_ready(pods_json: dict, required_app_labels: tuple[str, ...]) -> tuple[bool, list[str]]:
    problems = []
    seen_labels = set()
    for pod in pods_json.get("items", []):
        name = pod.get("metadata", {}).get("name", "")
        labels = pod.get("metadata", {}).get("labels", {}) or {}
        app = labels.get("app")
        if app:
            seen_labels.add(app)
        phase = pod.get("status", {}).get("phase")
        conditions = pod.get("status", {}).get("conditions", []) or []
        ready = any(c.get("type") == "Ready" and c.get("status") == "True" for c in conditions)
        if phase != "Running" or not ready:
            problems.append(f"{name}: phase={phase} ready={ready}")
    for required in required_app_labels:
        if required not in seen_labels:
            problems.append(f"falta pod con app={required}")
    return (len(problems) == 0, problems)


def no_residual_stresschaos(stresschaos_list_json: dict) -> tuple[bool, list[str]]:
    items = stresschaos_list_json.get("items", [])
    names = [it.get("metadata", {}).get("name", "") for it in items]
    return (len(names) == 0, names)


def podnetworkchaos_has_rules(obj: dict) -> bool:
    spec = obj.get("spec") or {}
    return any(spec.get(key) for key in ("tcs", "ipsets", "iptables"))


def no_residual_other_chaos(doc: dict) -> tuple[bool, list[str]]:
    names = [obj.get("metadata", {}).get("name", "") for obj in doc.get("items", [])
             if obj.get("kind") != "PodNetworkChaos" or podnetworkchaos_has_rules(obj)]
    return not names, names


def currencyservice_needs_restart(
    pod_age_minutes: float,
    working_set_mib: float | None,
    age_threshold_minutes: float = CURRENCY_AGE_THRESHOLD_MINUTES,
    mib_threshold: float = CURRENCY_MEMORY_THRESHOLD_MIB,
) -> bool:
    if pod_age_minutes > age_threshold_minutes:
        return True
    if working_set_mib is not None and working_set_mib > mib_threshold:
        return True
    return False


def settle_elapsed(all_ready_since: datetime.datetime, now: datetime.datetime, settle_after_ready_seconds: int) -> bool:
    return (now - all_ready_since).total_seconds() >= settle_after_ready_seconds


@dataclass
class HygieneResult:
    ok: bool
    problems: list[str]
    currencyservice_restarted: bool = False


class HygieneChecker:
    def __init__(
        self,
        kubectl,
        prometheus_query: Callable[[str], float | None] | None,
        clock,
        required_app_labels: tuple[str, ...] = (
            "checkoutservice",
            "currencyservice",
            "productcatalogservice",
            "loadgenerator",
        ),
    ):
        self.kubectl = kubectl
        self.prometheus_query = prometheus_query
        self.clock = clock
        self.required_app_labels = required_app_labels

    def check_and_fix(
        self,
        pods_json: dict,
        stresschaos_list_json: dict,
        currency_pod_age_minutes: float,
        skip_currency_rule: bool,
        networkchaos_list_json: dict | None = None,
        deployments_json: dict | None = None,
        preparing_case_id: str | None = None,
        other_chaos_list_json: dict | None = None,
    ) -> HygieneResult:
        problems = []
        ok_pods, pod_problems = all_pods_running_ready(pods_json, self.required_app_labels)
        problems.extend(pod_problems)
        ok_chaos, residual = no_residual_stresschaos(stresschaos_list_json)
        if not ok_chaos:
            problems.append(f"StressChaos residual: {residual}")
        if networkchaos_list_json is not None:
            ok_network, residual_network = no_residual_stresschaos(networkchaos_list_json)
            if not ok_network:
                problems.append(f"NetworkChaos residual: {residual_network}")
        problems.extend(f"anotacion ajena: {name}" for name in
                        foreign_annotations(deployments_json or {"items": []}, preparing_case_id))
        if other_chaos_list_json is not None:
            ok_other, residual_other = no_residual_other_chaos(other_chaos_list_json)
            if not ok_other:
                problems.append(f"otros Chaos residuales: {residual_other}")

        restarted = False
        if not skip_currency_rule:
            mib = self.prometheus_query("currencyservice_working_set_mib") if self.prometheus_query else None
            if currencyservice_needs_restart(currency_pod_age_minutes, mib):
                self.kubectl.rollout_restart("currencyservice")
                restarted = True

        return HygieneResult(ok=(len(problems) == 0), problems=problems, currencyservice_restarted=restarted)


def foreign_annotations(deployments_json, preparing_case_id):
    from ejecutor.kubeclient import ATTEMPT_ANNOTATION, CASE_ANNOTATION
    names = []
    for deployment in deployments_json.get("items", []):
        annotations = deployment.get("spec", {}).get("template", {}).get("metadata", {}).get("annotations", {}) or {}
        if (ATTEMPT_ANNOTATION in annotations or CASE_ANNOTATION in annotations) and (
                not preparing_case_id or annotations.get(CASE_ANNOTATION) != preparing_case_id):
            names.append(deployment["metadata"]["name"])
    return names
