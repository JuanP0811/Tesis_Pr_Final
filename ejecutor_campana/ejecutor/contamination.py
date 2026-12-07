"""Deteccion de contaminacion de un caso (seccion 'Contaminacion' del spec).

Funciones puras: reciben snapshots ya parseados (dict pod_name -> info) y
devuelven motivos de contaminacion y pods con reinicio inducido por la falla.
Forma SUPUESTA de pods_json: lista de pods con
`status.containerStatuses[].restartCount` y `status.phase`/condiciones Ready
(ver INFORME_FINAL.md: no verificado contra cluster real).
"""
from __future__ import annotations


def restart_counts_from_pods_json(pods_json: dict) -> dict[str, int]:
    out = {}
    for pod in pods_json.get("items", []):
        name = pod.get("metadata", {}).get("name", "")
        statuses = pod.get("status", {}).get("containerStatuses", []) or []
        out[name] = sum(cs.get("restartCount", 0) for cs in statuses)
    return out


def not_ready_pods(pods_json: dict) -> list[str]:
    not_ready = []
    for pod in pods_json.get("items", []):
        name = pod.get("metadata", {}).get("name", "")
        conditions = pod.get("status", {}).get("conditions", []) or []
        ready = any(c.get("type") == "Ready" and c.get("status") == "True" for c in conditions)
        phase = pod.get("status", {}).get("phase")
        if not ready or phase not in ("Running", "Succeeded"):
            not_ready.append(name)
    return not_ready


def last_terminated_reason(pods_json: dict, pod_name: str) -> str | None:
    """Motivo de la ultima terminacion; solo para la excepcion de §6k."""
    for pod in pods_json.get("items", []):
        if pod.get("metadata", {}).get("name") != pod_name:
            continue
        for cs in pod.get("status", {}).get("containerStatuses", []) or []:
            reason = cs.get("lastState", {}).get("terminated", {}).get("reason")
            if reason:
                return reason
    return None


def classify_injected_restart(fault_type: str, other_pod_contamination: bool,
                              reason: str | None) -> str:
    """§6k: solo loss, sin OOMKilled ni otro pod afectado.

    El llamador acota los snapshots a antes de inyectar/despues de restaurar.
    Delay y cualquier otro tipo conservan la clasificacion de contaminacion.
    """
    if fault_type != "loss" or other_pod_contamination or reason == "OOMKilled":
        return "contaminado"
    return "inducido_por_falla"


def check_contamination(
    *,
    restarts_before: dict[str, int],
    restarts_after: dict[str, int],
    injected_pod_prefix: str,
    is_cpu_or_memory: bool,
    not_ready_after: list[str],
    expected_not_ready_prefixes: list[str],
    previous_restore_pending: bool,
    fault_type=None,
    pods_after_json=None,
) -> tuple[list[str], list[str]]:
    """Devuelve (motivos de contaminacion, pods reclasificados segun §6k)."""
    reasons = []
    other_pod_restarted = False
    injected_restart_candidates = []

    for pod, after_count in restarts_after.items():
        before_count = restarts_before.get(pod, 0)
        if after_count <= before_count:
            continue
        is_injected_pod = pod.startswith(injected_pod_prefix)
        if is_injected_pod and is_cpu_or_memory:
            injected_restart_candidates.append((pod, before_count, after_count))
        elif not is_injected_pod:
            reasons.append(f"(a) pod NO inyectado aumento reinicios: {pod} {before_count}->{after_count}")
            other_pod_restarted = True

    other_not_ready = [pod for pod in not_ready_after if not pod.startswith(injected_pod_prefix)]
    injected_not_ready = [pod for pod in not_ready_after if pod.startswith(injected_pod_prefix)]
    for pod in other_not_ready:
        if any(pod.startswith(p) for p in expected_not_ready_prefixes):
            continue
        reasons.append(f"(c) pod no Ready ajeno a la inyeccion: {pod}")

    other_pod_contamination = other_pod_restarted or bool(other_not_ready)
    induced_pods = []
    for pod, before_count, after_count in injected_restart_candidates:
        reason = last_terminated_reason(pods_after_json, pod) if pods_after_json else None
        verdict = classify_injected_restart(fault_type, other_pod_contamination, reason)
        if verdict == "inducido_por_falla":
            induced_pods.append(pod)
        else:
            reasons.append(f"(b) pod inyectado se reinicio inesperadamente: {pod}")

    # Un reinicio inducido no duplica al pod objetivo como '(c) ajeno'.
    for pod in injected_not_ready:
        if pod in induced_pods:
            continue
        if any(pod.startswith(p) for p in expected_not_ready_prefixes):
            continue
        reasons.append(f"(c) pod no Ready ajeno a la inyeccion: {pod}")

    if previous_restore_pending:
        reasons.append("(d) la restauracion de un caso anterior no habia terminado")

    return reasons, induced_pods
