"""Recetas de inyeccion y su restauracion inversa.

Cada receta produce una lista de "pasos" (callables sobre un KubectlRunner)
para inyectar, y otra para restaurar. `t_inject` se calcula aparte (ver
`tinject.py`) porque depende de leer el estado tras ejecutar el comando.
"""
from __future__ import annotations

import os
from dataclasses import dataclass

from ejecutor.kubeclient import KubectlRunner

ROLLING_UPDATE_RESTORE = {
    "type": "RollingUpdate",
    "rollingUpdate": {"maxSurge": "25%", "maxUnavailable": "25%"},
}
RECREATE_PATCH = {"type": "Recreate", "rollingUpdate": None}

DEFAULT_OOM_MEMORY_LIMIT = "24Mi"


def snapshot_baselines():
    from ejecutor.baseline import load_all_baselines
    return load_all_baselines(os.path.join(os.path.dirname(__file__), "..", "campana"))


def base_strategy(base):
    return {"type": base.strategy_type, "rollingUpdate": (
        {"maxSurge": base.max_surge, "maxUnavailable": base.max_unavailable}
        if base.strategy_type == "RollingUpdate" else None)}


@dataclass
class StressChaosManifestInfo:
    name: str
    template_path: str
    rendered_path: str


def render_stresschaos_manifest(
    template_path: str,
    service: str,
    case_id: str,
    duration_seconds: int,
    out_dir: str,
    kind: str,
) -> StressChaosManifestInfo:
    """Genera el manifiesto YAML de StressChaos a partir de la plantilla,
    con nombre unico `inj-<case_id>` (SIN el tipo en el nombre, a proposito:
    el nombre no debe delatar el tipo de fallo)."""
    name = f"inj-{case_id}"
    with open(template_path, "r", encoding="utf-8") as fh:
        template_text = fh.read()
    # Reemplazos deliberadamente minimos y explicitos (no se usa el parser
    # yaml generico para no arrastrar su complejidad a la escritura).
    lines = template_text.splitlines()
    out_lines = []
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("name:") and "name:" in line and "smoke-" in line:
            out_lines.append(f"  name: {name}")
        elif stripped.startswith("app:"):
            out_lines.append(f"      app: {service}")
        elif stripped.startswith("duration:"):
            out_lines.append(f'  duration: "{duration_seconds}s"')
        else:
            out_lines.append(line)
    rendered = "\n".join(out_lines) + "\n"
    os.makedirs(out_dir, exist_ok=True)
    rendered_path = os.path.join(out_dir, f"{name}.yaml")
    with open(rendered_path, "w", encoding="utf-8") as fh:
        fh.write(rendered)
    return StressChaosManifestInfo(name=name, template_path=template_path, rendered_path=rendered_path)


def inject_cpu(runner: KubectlRunner, manifest: StressChaosManifestInfo):
    return runner.apply_stresschaos(manifest.rendered_path, manifest.name)


def inject_memory(runner: KubectlRunner, manifest: StressChaosManifestInfo):
    return runner.apply_stresschaos(manifest.rendered_path, manifest.name)


def restore_stresschaos(runner: KubectlRunner, manifest: StressChaosManifestInfo):
    return runner.delete_stresschaos(manifest.name)


def inject_oom(runner: KubectlRunner, service: str, memory_limit: str = DEFAULT_OOM_MEMORY_LIMIT,
               *, attempt: int = 1, case_id: str = "case-local") -> list:
    results = []
    results.append(runner.patch_deployment_strategy(service, RECREATE_PATCH))
    results.append(runner.patch_attempt_template(service, memory_limit=memory_limit,
                                                 memory_request=memory_limit,
                                                 attempt=attempt, case_id=case_id))
    return results


def restore_oom(runner: KubectlRunner, service: str, base=None) -> list:
    base = base if base is not None else snapshot_baselines()[service]
    results = []
    try:
        results.append(runner.patch_attempt_template(service, memory_limit=base.limits_memory,
                                                     memory_request=base.requests_memory))
    finally:
        # La estrategia ya pudo cambiar aunque la inyeccion de memoria fallara.
        results.append(runner.patch_deployment_strategy(service, base_strategy(base)))
    return results


def inject_crashloop(runner: KubectlRunner, service: str, var_name: str,
                    *, attempt: int = 1, case_id: str = "case-local") -> list:
    results = []
    results.append(runner.patch_deployment_strategy(service, RECREATE_PATCH))
    results.append(runner.patch_attempt_template(service, unset_env=var_name,
                                                 attempt=attempt, case_id=case_id))
    return results


def restore_crashloop(runner: KubectlRunner, service: str, var_name: str, base_value: str) -> list:
    results = []
    results.append(runner.patch_attempt_template(service, env_value=(var_name, base_value)))
    results.append(runner.patch_deployment_strategy(service, ROLLING_UPDATE_RESTORE))
    return results


# NetworkChaos (delay/loss) usa el mismo formato de plantilla/sustitucion
# (name:/app:/duration:) que StressChaos; se reutiliza el renderizador y se
# expone un alias con el nombre propio para legibilidad en runner.py.
render_networkchaos_manifest = render_stresschaos_manifest


def inject_delay(runner: KubectlRunner, manifest: StressChaosManifestInfo):
    return runner.apply_networkchaos(manifest.rendered_path, manifest.name)


def inject_loss(runner: KubectlRunner, manifest: StressChaosManifestInfo):
    return runner.apply_networkchaos(manifest.rendered_path, manifest.name)


def restore_networkchaos(runner: KubectlRunner, manifest: StressChaosManifestInfo):
    return runner.delete_networkchaos(manifest.name)
