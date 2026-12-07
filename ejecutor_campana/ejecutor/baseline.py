"""Estado base esperado de los tres Deployments objetivo.

Se construye leyendo `campana/<servicio>_deployment.yaml` (snapshot congelado
provisto por el usuario) y se compara contra el estado vivo que devuelva
`kubectl get deployment -o json` en ejecucion real (o el doble simulado en
pruebas). Todas las claves de resources/strategy/env que importan al ejecutor
se extraen aqui; el resto del Deployment se ignora a proposito.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Any

from ejecutor.yamlmini import load_yaml

TARGET_SERVICES = ("checkoutservice", "currencyservice", "productcatalogservice")


@dataclass(frozen=True)
class BaselineState:
    service: str
    limits_cpu: str
    limits_memory: str
    strategy_type: str
    max_surge: str
    max_unavailable: str
    env: dict = field(default_factory=dict)
    requests_memory: str = "None"

    def diff(self, live: "BaselineState") -> list[str]:
        diffs = []
        for attr in ("limits_cpu", "limits_memory", "requests_memory", "strategy_type", "max_surge", "max_unavailable"):
            a, b = getattr(self, attr), getattr(live, attr)
            if a != b:
                diffs.append(f"{attr}: base={a!r} vivo={b!r}")
        if self.env != live.env:
            missing = {k: v for k, v in self.env.items() if live.env.get(k) != v}
            extra = {k: v for k, v in live.env.items() if k not in self.env}
            if missing:
                diffs.append(f"env distinta/faltante en vivo: {missing}")
            if extra:
                diffs.append(f"env extra en vivo: {extra}")
        return diffs


def _extract_container0(doc: dict) -> dict:
    containers = doc["spec"]["template"]["spec"]["containers"]
    return containers[0]


def baseline_from_yaml_text(service: str, text: str) -> BaselineState:
    doc = load_yaml(text)
    container = _extract_container0(doc)
    resources = container.get("resources", {}) or {}
    limits = resources.get("limits", {}) or {}
    strategy = doc["spec"].get("strategy", {}) or {}
    rolling = strategy.get("rollingUpdate", {}) or {}
    env_list = container.get("env", []) or []
    env = {}
    for item in env_list:
        if isinstance(item, dict) and "name" in item:
            env[item["name"]] = item.get("value")
    return BaselineState(
        service=service,
        limits_cpu=str(limits.get("cpu")),
        limits_memory=str(limits.get("memory")),
        requests_memory=str((resources.get("requests", {}) or {}).get("memory")),
        strategy_type=str(strategy.get("type")),
        max_surge=str(rolling.get("maxSurge")) if rolling else "",
        max_unavailable=str(rolling.get("maxUnavailable")) if rolling else "",
        env=env,
    )


def baseline_from_live_json(service: str, live_doc: dict) -> BaselineState:
    """Misma extraccion pero a partir del JSON que devolveria
    `kubectl get deployment <svc> -o json` (forma SUPUESTA, no verificada
    contra un cluster real: ver INFORME_FINAL.md)."""
    container = _extract_container0(live_doc)
    resources = container.get("resources", {}) or {}
    limits = resources.get("limits", {}) or {}
    strategy = live_doc["spec"].get("strategy", {}) or {}
    rolling = strategy.get("rollingUpdate", {}) or {}
    env_list = container.get("env", []) or []
    env = {item["name"]: item.get("value") for item in env_list if "name" in item}
    return BaselineState(
        service=service,
        limits_cpu=str(limits.get("cpu")),
        limits_memory=str(limits.get("memory")),
        requests_memory=str((resources.get("requests", {}) or {}).get("memory")),
        strategy_type=str(strategy.get("type")),
        max_surge=str(rolling.get("maxSurge")) if rolling else "",
        max_unavailable=str(rolling.get("maxUnavailable")) if rolling else "",
        env=env,
    )


def load_all_baselines(campana_dir: str) -> dict[str, BaselineState]:
    out = {}
    for svc in TARGET_SERVICES:
        path = os.path.join(campana_dir, f"{svc}_deployment.yaml")
        with open(path, "r", encoding="utf-8") as fh:
            text = fh.read()
        out[svc] = baseline_from_yaml_text(svc, text)
    return out


def load_parametros_env(campana_dir: str) -> dict[str, dict[str, str]]:
    """Variables de entorno esperadas segun campana/parametros-campana.json
    (fuente alternativa/cruzada a la del propio Deployment yaml)."""
    path = os.path.join(campana_dir, "parametros-campana.json")
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    out = {}
    for svc, info in data.get("recursos_y_env_deployment", {}).items():
        out[svc] = {e["name"]: e["value"] for e in info.get("env", [])}
    return out
