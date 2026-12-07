"""Envoltorio de kubectl con allowlist y ejecutor inyectable.

Unico modulo que construye argv de kubectl. Pruebas unitarias con
FakeExecutor; CLI de integracion con SubprocessExecutor y binario falso.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Sequence

from ejecutor.baseline import TARGET_SERVICES

NAMESPACE = "online-boutique"
CONTEXT = "docker-desktop"
ATTEMPT_ANNOTATION = "execution.local/attempt"
CASE_ANNOTATION = "execution.local/case"


class ForbiddenKubectlCommand(Exception):
    pass


@dataclass
class CommandResult:
    argv: list
    returncode: int
    stdout: str = ""
    stderr: str = ""


@dataclass
class ExecRecord:
    argv: list


class SubprocessExecutor:
    """Ejecutor de procesos; las pruebas CLI le pasan un kubectl falso."""

    def __call__(self, argv: Sequence[str]) -> CommandResult:
        import subprocess  # import local a proposito: unico punto que toca el SO

        import sys
        # Un .py configurable permite dobles portables tambien en Windows.
        command = [sys.executable, "-B"] + list(argv) if str(argv[0]).endswith(".py") else argv
        proc = subprocess.run(command, capture_output=True, text=True, timeout=180)
        return CommandResult(list(argv), proc.returncode, proc.stdout, proc.stderr)


class FakeExecutor:
    """Doble de pruebas: no lanza procesos. Guarda todo lo recibido y
    devuelve respuestas programadas por argv-prefix o una por defecto."""

    def __init__(self):
        self.calls: list[list[str]] = []
        self._responses: dict[tuple, CommandResult] = {}
        self.default_returncode = 0
        self.default_stdout = "{}"

    def program(self, argv_prefix: Sequence[str], result: CommandResult) -> None:
        self._responses[tuple(argv_prefix)] = result

    def __call__(self, argv: Sequence[str]) -> CommandResult:
        self.calls.append(list(argv))
        for prefix, result in self._responses.items():
            if tuple(argv[: len(prefix)]) == prefix:
                return result
        return CommandResult(list(argv), self.default_returncode, self.default_stdout, "")


class KubectlRunner:
    """Unica puerta hacia kubectl. Metodos de alto nivel validan por
    construccion que no se puede pedir nada fuera de la allowlist."""

    def __init__(
        self,
        kubectl_bin: str = "kubectl",
        context: str = CONTEXT,
        namespace: str = NAMESPACE,
        executor: Callable[[Sequence[str]], CommandResult] | None = None,
        command_log=None,
    ):
        self.kubectl_bin = kubectl_bin
        self.context = context
        self.namespace = namespace
        self.executor = executor or FakeExecutor()
        self.command_log = command_log  # objeto con .record(argv, result) o None

    def _base(self) -> list:
        return [self.kubectl_bin, "--context", self.context]

    def _run(self, argv: list) -> CommandResult:
        result = self.executor(argv)
        if self.command_log is not None:
            self.command_log.record(argv, result.returncode)
        if result.returncode:
            raise RuntimeError(f"kubectl codigo {result.returncode}: {result.stderr.strip()}")
        return result

    def current_context(self) -> CommandResult:
        return self._run(self._base() + ["config", "current-context"])

    # ---- lectura (siempre permitida) -----------------------------------
    def get(self, args: Sequence[str]) -> CommandResult:
        return self._run(self._base() + ["get"] + list(args))

    def describe(self, args: Sequence[str]) -> CommandResult:
        return self._run(self._base() + ["describe"] + list(args))

    def logs(self, args: Sequence[str]) -> CommandResult:
        return self._run(self._base() + ["logs"] + list(args))

    # ---- StressChaos: apply/delete SOLO objetos inj-* ------------------
    def apply_stresschaos(self, manifest_path: str, name: str) -> CommandResult:
        if not name.startswith("inj-"):
            raise ForbiddenKubectlCommand(f"nombre de StressChaos no permitido: {name!r}")
        return self._run(self._base() + ["apply", "-n", self.namespace, "-f", manifest_path])

    def delete_stresschaos(self, name: str) -> CommandResult:
        if not name.startswith("inj-"):
            raise ForbiddenKubectlCommand(f"nombre de StressChaos no permitido: {name!r}")
        return self._run(
            self._base() + ["delete", "stresschaos", name, "-n", self.namespace, "--ignore-not-found=true"]
        )

    # ---- NetworkChaos: apply/delete SOLO objetos inj-* -----------------
    def apply_networkchaos(self, manifest_path: str, name: str) -> CommandResult:
        if not name.startswith("inj-"):
            raise ForbiddenKubectlCommand(f"nombre de NetworkChaos no permitido: {name!r}")
        return self._run(self._base() + ["apply", "-n", self.namespace, "-f", manifest_path])

    def delete_networkchaos(self, name: str) -> CommandResult:
        if not name.startswith("inj-"):
            raise ForbiddenKubectlCommand(f"nombre de NetworkChaos no permitido: {name!r}")
        return self._run(
            self._base() + ["delete", "networkchaos", name, "-n", self.namespace, "--ignore-not-found=true"]
        )

    def delete_podnetworkchaos(self, name: str, service: str) -> CommandResult:
        """Solo el registro de un pod vivo del servicio objetivo indicado."""
        import json
        import re
        self._check_target(service)
        if not isinstance(name, str) or not re.fullmatch(r"[a-z0-9][a-z0-9.-]{0,252}", name):
            raise ForbiddenKubectlCommand("nombre de pod no valido")
        pods = json.loads(self.get(["pods", "-n", self.namespace, "-o", "json"]).stdout)
        if not any(p.get("metadata", {}).get("name") == name and
                   p["metadata"].get("labels", {}).get("app") == service
                   for p in pods["items"]):
            raise ForbiddenKubectlCommand("PodNetworkChaos no corresponde a un pod objetivo vivo")
        return self._run(self._base() + ["delete", "podnetworkchaos", name, "-n", self.namespace,
                                        "--ignore-not-found=true"])

    # ---- patch/set/rollout SOLO sobre los 3 Deployments objetivo -------
    def _check_target(self, service: str) -> None:
        if service not in TARGET_SERVICES:
            raise ForbiddenKubectlCommand(f"servicio no objetivo: {service!r}")

    def patch_deployment_strategy(self, service: str, strategy_patch: dict) -> CommandResult:
        self._check_target(service)
        import json as _json

        patch_json = _json.dumps({"spec": {"strategy": strategy_patch}})
        return self._run(
            self._base()
            + ["patch", "deployment", service, "-n", self.namespace, "--type=merge", "-p", patch_json]
        )

    def set_resources_memory(self, service: str, memory_limit: str) -> CommandResult:
        self._check_target(service)
        return self._run(
            self._base()
            + [
                "set",
                "resources",
                f"deployment/{service}",
                "-n",
                self.namespace,
                f"--limits=memory={memory_limit}",
            ]
        )

    def patch_attempt_template(self, service, *, memory_limit=None, memory_request=None, unset_env=None,
                               env_value=None, attempt=None, case_id=None):
        """Mutacion y revision juntas; strategic merge conserva containers/env ajenos.

        attempt=None elimina exclusivamente nuestras dos anotaciones al restaurar.
        """
        self._check_target(service)
        import json
        # Los tres snapshots base nombran su contenedor principal "server".
        container = {"name": "server"}
        if memory_limit is not None:
            container["resources"] = {"limits": {"memory": memory_limit}}
        if memory_request is not None:
            container.setdefault("resources", {})["requests"] = {"memory": memory_request}
        if unset_env is not None:
            container["env"] = [{"name": unset_env, "$patch": "delete"}]
        if env_value is not None:
            name, value = env_value
            container["env"] = [{"name": name, "value": value}]
        annotations = {ATTEMPT_ANNOTATION: str(attempt) if attempt is not None else None,
                       CASE_ANNOTATION: case_id if attempt is not None else None}
        patch = {"spec": {"template": {"metadata": {"annotations": annotations},
                                        "spec": {"containers": [container]}}}}
        return self._run(self._base() + ["patch", "deployment", service, "-n", self.namespace,
                                        "--type=strategic", "-p", json.dumps(patch)])

    def set_env_unset(self, service: str, var_name: str) -> CommandResult:
        self._check_target(service)
        return self._run(
            self._base()
            + ["set", "env", f"deployment/{service}", "-n", self.namespace, f"{var_name}-"]
        )

    def set_env_value(self, service: str, var_name: str, value: str) -> CommandResult:
        self._check_target(service)
        return self._run(
            self._base()
            + ["set", "env", f"deployment/{service}", "-n", self.namespace, f"{var_name}={value}"]
        )

    def rollout_status(self, service: str, timeout_s: int = 120) -> CommandResult:
        self._check_target(service)
        return self._run(
            self._base()
            + ["rollout", "status", f"deployment/{service}", "-n", self.namespace, f"--timeout={timeout_s}s"]
        )

    def rollout_restart(self, service: str) -> CommandResult:
        self._check_target(service)
        return self._run(
            self._base() + ["rollout", "restart", f"deployment/{service}", "-n", self.namespace]
        )

    # ---- rechazo explicito de cualquier otro verbo ----------------------
    def raw(self, argv_tail: Sequence[str]) -> CommandResult:
        """Nunca usar en produccion: existe solo para que las pruebas
        demuestren que todo lo no cubierto arriba queda prohibido."""
        verb = argv_tail[0] if argv_tail else ""
        raise ForbiddenKubectlCommand(f"verbo/comando no permitido por la allowlist: {verb!r}")
