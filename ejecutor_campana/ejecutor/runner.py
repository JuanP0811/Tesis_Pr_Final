"""Orquestador de campana: higiene -> inyectar -> esperar -> exportar ->
restaurar (finally) -> comprobar -> asentamiento -> siguiente caso.

Todas las dependencias externas (kubectl, exportador, prometheus, reloj) se
inyectan por constructor para poder probar el flujo completo sin cluster.
Nada de lo que imprime a consola debe mencionar tipo ni servicio: se usa
`console.cprint`, que valida antes de escribir.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import datetime
import json
import os
from typing import Callable

from ejecutor import console
from ejecutor.signal_check import signal_check_from_export
from ejecutor.logs_check import logs_check_from_export

# Politica de campana: la fuga de memoria se gestiona mediante higiene.
SIGNAL_METRICS_BY_SERVICE = {"currencyservice": ("cpu",)}

from ejecutor.recipes import (
    base_strategy,
    snapshot_baselines,
    DEFAULT_OOM_MEMORY_LIMIT,
    inject_crashloop,
    inject_oom,
    render_stresschaos_manifest,
    restore_crashloop,
    restore_oom,
    restore_stresschaos,
    render_networkchaos_manifest,
    restore_networkchaos,
)


class HygieneNotClean(Exception):
    def __init__(self, case_id: str, problems: list[str]):
        super().__init__(f"Higiene no limpia antes de {case_id}: {problems}")
        self.case_id = case_id
        self.problems = problems


class RestoreFailed(Exception):
    def __init__(self, case_id: str, manual_commands: list[str]):
        super().__init__(f"Restauracion fallida para {case_id}; requiere intervencion manual.")
        self.case_id = case_id
        self.manual_commands = manual_commands


class JaegerNotSafe(RuntimeError):
    pass


class SignalNotSteady(RuntimeError):
    pass


class DirtyWindow(RuntimeError):
    pass


@dataclass
class CaseOutcome:
    case_id: str
    t_inject: str | None = None
    t_inject_source: str | None = None
    export_result: str = "no_intentado"  # ok|export_fallido|no_intentado
    restore_result: str = "no_intentado"  # ok|fallido
    contamination_reasons: list = field(default_factory=list)
    end_time: str | None = None
    t_restaurado: str | None = None
    excluded: bool = False
    retryable: bool = False


class Campaign:
    def __init__(
        self,
        *,
        kubectl,
        exporter,
        hygiene_checker,
        clock,
        truth_log,
        state,
        params: dict,
        output_dir_cases: str,
        topology_file: str,
        manifests_dir: str,
        stresschaos_template_cpu: str,
        stresschaos_template_mem: str,
        pods_provider: Callable[[], dict],
        stresschaos_list_provider: Callable[[], dict],
        rs_provider: Callable[[str], dict],
        stresschaos_get_provider: Callable[[str], dict],
        base_env_values: dict,
        oom_memory_limit: str = DEFAULT_OOM_MEMORY_LIMIT,
        jaeger_ratio_provider=None,
        execution_log=None,
        restore_verifier=None,
        baselines=None,
        networkchaos_template_delay=None,
        networkchaos_template_loss=None,
        networkchaos_list_provider=None,
        networkchaos_get_provider=None,
        deployments_provider=None,
        prometheus_query_fn=None,
        signal_bands=None,
        other_chaos_list_provider=None,
        prometheus_range_query_fn=None,
        signal_baseline=None,
    ):
        self.kubectl = kubectl
        self.exporter = exporter
        self.hygiene = hygiene_checker
        self.clock = clock
        self.truth_log = truth_log
        self.state = state
        self.params = params
        self.output_dir_cases = output_dir_cases
        self.topology_file = topology_file
        self.manifests_dir = manifests_dir
        self.stresschaos_template_cpu = stresschaos_template_cpu
        self.stresschaos_template_mem = stresschaos_template_mem
        self.pods_provider = pods_provider
        self.stresschaos_list_provider = stresschaos_list_provider
        self.rs_provider = rs_provider
        self.stresschaos_get_provider = stresschaos_get_provider
        self.base_env_values = base_env_values
        self.baselines = baselines if baselines is not None else snapshot_baselines()
        self.oom_memory_limit = oom_memory_limit
        self.jaeger_ratio_provider = jaeger_ratio_provider
        self.restore_verifier = restore_verifier
        self.networkchaos_template_delay = networkchaos_template_delay
        self.networkchaos_template_loss = networkchaos_template_loss
        self.networkchaos_list_provider = networkchaos_list_provider
        self.networkchaos_get_provider = networkchaos_get_provider
        self.deployments_provider = deployments_provider
        self.prometheus_query_fn = prometheus_query_fn
        self.prometheus_range_query_fn = prometheus_range_query_fn
        self.signal_bands = signal_bands or {}
        # baselines son estados de Deployment para restaurar, no muestras.
        # runtime ya valida este mismo archivo al construir signal_bands.
        self.signal_baseline = signal_baseline
        if self.signal_baseline is None:
            path = self.params.get("signal_baseline")
            if path:
                with open(path, encoding="utf-8") as fh:
                    self.signal_baseline = json.load(fh)
            else:
                self.signal_baseline = {}
        self.other_chaos_list_provider = other_chaos_list_provider
        self._last_t_inject_by_service = self.state.last_t_inject_by_service
        self._recover_history()
        from ejecutor.executionlog import ExecutionLog
        self.execution_log = execution_log or ExecutionLog(
            truth_log.path + ".ejecucion.log", os.path.join(output_dir_cases, "ejecucion.log"), clock)

    def _recover_history(self):
        from ejecutor.runtime import parse_utc
        self._last_t_inject_by_service = self.state.last_t_inject_by_service
        for record in self.truth_log.records():
            stamp = record.get("t_inject")
            restored = record.get("t_restaurado")
            service = record.get("service")
            if stamp:
                existing = next((r for r in self.state.case_history if r.get("t_inject") == stamp
                                 and r.get("case_id") == record.get("case_id")), None)
                if existing is None:
                    self.state.case_history.append(dict(record))
                elif restored and not existing.get("t_restaurado"):
                    existing.update(record)
                if stamp not in self.state.other_injection_times:
                    self.state.other_injection_times.append(stamp)
                if service and (service not in self._last_t_inject_by_service or
                                parse_utc(stamp) > parse_utc(self._last_t_inject_by_service[service])):
                    self._last_t_inject_by_service[service] = stamp
            if restored and service:
                previous = self.state.last_restored.get(service, {}).get("t_restaurado")
                if not previous or parse_utc(restored) > parse_utc(previous):
                    self.state.last_restored[service] = {"case_id": record["case_id"], "t_restaurado": restored}

    def _other_intervals(self, current=None):
        history = list(self.state.case_history)
        if current:
            for index in range(len(history) - 1, -1, -1):
                if history[index].get("t_inject") == current:
                    history.pop(index)
                    break
        records = [(r["t_inject"], r.get("t_restaurado")) for r in history if r.get("t_inject")]
        known = {t for t, _ in records}
        records.extend((t, None) for t in self.state.other_injection_times if t and t != current and t not in known)
        return records

    def _phase(self, entry, phase, **details):
        self.state.set_phase(phase)
        self.execution_log.event(entry, phase, **details)

    def _guard_jaeger(self, entry):
        if self.jaeger_ratio_provider is None:
            return None
        started = self.clock.now()
        budget = self.params.get("jaeger_wait_seconds", 600)
        while True:
            ratio = self.jaeger_ratio_provider()
            waited = (self.clock.now() - started).total_seconds()
            self._phase(entry, "guarda_trazas", ratio=ratio, waited_seconds=waited)
            if ratio <= self.params.get("jaeger_memory_guard", 0.7):
                return ratio
            if waited >= budget:
                self._phase(entry, "guarda_agotada", ratio=ratio, waited_seconds=waited)
                raise JaegerNotSafe(f"[{entry.case_id}] Jaeger supera el umbral tras {waited}s; campana detenida, reanudable")
            seconds = min(15, budget - waited)
            self.clock.sleep(seconds)

    def _clean(self, entry, *, check_only=False, immediate=False):
        started = self.clock.now()
        budget = 0 if immediate else self.params.get("hygiene_wait_seconds", 600)
        restarted = False
        restart_pending = False
        while True:
            pods = self.pods_provider()
            if restart_pending:
                from ejecutor.runtime import parse_utc
                ready_times = []
                for pod in pods["items"]:
                    if pod["metadata"].get("labels", {}).get("app") != "currencyservice":
                        continue
                    ready = next((c for c in pod.get("status", {}).get("conditions", [])
                                  if c.get("type") == "Ready" and c.get("status") == "True"), {})
                    stamp = ready.get("lastTransitionTime")
                    if not stamp:
                        raise RuntimeError("reinicio de higiene: currencyservice Ready sin lastTransitionTime")
                    ready_times.append(parse_utc(stamp))
                if not ready_times:
                    raise RuntimeError("reinicio de higiene: falta pod Ready de currencyservice")
                ready_at = max(ready_times).isoformat().replace("+00:00", "Z")
                self.state.hygiene_restarts["currencyservice"] = ready_at
                self.state.save()
                self.execution_log.event(entry, "higiene_reinicio", restarted_service="currencyservice", ready_at=ready_at)
                restart_pending = False
            age = self.params.get("currency_pod_age_minutes", 0)
            if self.params.get("strict_ready_time"):
                from ejecutor.runtime import parse_utc
                currency = [p for p in pods["items"] if p["metadata"].get("labels", {}).get("app") == "currencyservice"]
                if not currency:
                    raise RuntimeError("falta pod currencyservice")
                age = max((self.clock.now() - parse_utc(p["metadata"]["creationTimestamp"])).total_seconds() / 60 for p in currency)
            result = self.hygiene.check_and_fix(
                pods, self.stresschaos_list_provider(), age,
                skip_currency_rule=check_only or restarted or (entry.type == "oom" and entry.service == "currencyservice"),
                networkchaos_list_json=self.networkchaos_list_provider() if self.networkchaos_list_provider else None,
                deployments_json=self.deployments_provider() if self.deployments_provider else None,
                preparing_case_id=entry.case_id,
                other_chaos_list_json=self.other_chaos_list_provider() if self.other_chaos_list_provider else None)
            waited = (self.clock.now() - started).total_seconds()
            if result.currencyservice_restarted:
                restarted = True
                self.kubectl.rollout_status("currencyservice", timeout_s=self.params.get("rollout_timeout_s", 120))
                restart_pending = True
                # Consultar de nuevo: el snapshot previo al restart ya no vale.
                continue
            if result.ok:
                self.execution_log.event(entry, "higiene_limpia", waited_seconds=waited)
                return pods, waited
            if waited >= budget:
                self._phase(entry, "higiene_fallida", waited_seconds=waited, problems=result.problems)
                raise HygieneNotClean(entry.case_id, result.problems)
            seconds = min(15, budget - waited)
            self.clock.sleep(seconds)

    def _settle(self, pods):
        from ejecutor.runtime import parse_utc
        times = []
        for pod in pods.get("items", []):
            ready = next((c for c in pod.get("status", {}).get("conditions", [])
                          if c.get("type") == "Ready" and c.get("status") == "True"), {})
            stamp = ready.get("lastTransitionTime")
            if not stamp and self.params.get("strict_ready_time"):
                raise RuntimeError("Ready sin lastTransitionTime; no se puede calcular asentamiento")
            times.append(parse_utc(stamp) if stamp else self.clock.now())
        since = max(times) if times else self.clock.now()
        remaining = max(0, self.params["settle_after_ready_seconds"] - (self.clock.now() - since).total_seconds())
        self.clock.sleep(remaining)
        return remaining

    def _replicaset_time(self, entry, after, previous):
        from ejecutor.tinject import t_inject_from_replicaset_list
        started = self.clock.now()
        while True:
            doc = self.rs_provider(entry.service)
            if previous is not None:
                # Kubernetes emite creationTimestamp con precision de segundos.
                # Excluir identidades anteriores evita aceptar un RS viejo del mismo segundo.
                doc = {"items": [obj for obj in doc["items"] if
                                 (obj["metadata"].get("uid") or obj["metadata"].get("name")) not in previous]}
                cutoff = after.replace(microsecond=0) - datetime.timedelta(microseconds=1)
            else:
                cutoff = after
            try:
                return t_inject_from_replicaset_list(doc, cutoff)
            except ValueError:
                elapsed = (self.clock.now() - started).total_seconds()
                if elapsed >= self.params.get("replicaset_wait_seconds", 120):
                    raise RuntimeError("ReplicaSet nuevo no observado en 120s; comprobar selector app, reloj del cluster y posible reutilizacion de un ReplicaSet anterior")
                self.clock.sleep(min(1, self.params.get("replicaset_wait_seconds", 120) - elapsed))

    def _wait_separation(self, entry, pods=None):
        from ejecutor.runtime import parse_utc
        self._recover_history()
        known_cases = {r.get("case_id") for r in self.state.case_history if r.get("t_restaurado")}
        known_cases.update(r.get("case_id") for r in self.state.last_restored.values() if r.get("t_restaurado"))
        if any(case_id not in known_cases and case_id not in self.state.excluded_case_ids
               for case_id in self.state.completed_case_ids):
            raise RuntimeError("no se puede calcular separación: falta t_restaurado del último caso completado, revisar manualmente")
        if any(not end for _, end in self._other_intervals()):
            raise RuntimeError("no se puede calcular separación: falta t_restaurado de una inyeccion previa, revisar manualmente")
        references = [parse_utc(r["t_restaurado"]) for r in self.state.last_restored.values() if r.get("t_restaurado")]
        references.extend(parse_utc(r["t_restaurado"]) for r in self.state.case_history if r.get("t_restaurado"))
        references.extend(parse_utc(stamp) for stamp in self.state.hygiene_restarts.values())
        self._separation_ref = max(references) if references else self.clock.now()
        minimum = self.params["pre_seconds"] + self.params.get("separation_margin_seconds", 120)
        floor = self._separation_ref + datetime.timedelta(seconds=minimum)
        ready_times = []
        for pod in (pods or self.pods_provider()).get("items", []):
            if pod["metadata"].get("labels", {}).get("app") in (
                    "checkoutservice", "currencyservice", "productcatalogservice"):
                created = pod["metadata"].get("creationTimestamp")
                if not created and self.params.get("strict_ready_time"):
                    raise RuntimeError("pod objetivo sin creationTimestamp; no se puede calcular calentamiento")
                if created:
                    # El pod debe tener 10 min al INICIO de PRE, no al inyectar.
                    # Usar el pod actual cubre restauracion e higiene sin rastrear causas.
                    floor = max(floor, parse_utc(created) + datetime.timedelta(
                        seconds=600 + self.params["pre_seconds"]))
            ready = next((c for c in pod.get("status", {}).get("conditions", [])
                          if c.get("type") == "Ready" and c.get("status") == "True"), {})
            stamp = ready.get("lastTransitionTime")
            if not stamp and self.params.get("strict_ready_time"):
                raise RuntimeError("Ready sin lastTransitionTime; no se puede calcular asentamiento")
            ready_times.append(parse_utc(stamp) if stamp else self.clock.now())
        if ready_times:
            floor = max(floor, max(ready_times) + datetime.timedelta(seconds=self.params["settle_after_ready_seconds"]))
        previous = self._last_t_inject_by_service.get(entry.service)
        if previous:
            cooldown = (self.params["pre_seconds"] + self.params["post_seconds"] +
                        self.params.get("same_service_cooldown_buffer_seconds", 120))
            floor = max(floor, parse_utc(previous) + datetime.timedelta(seconds=cooldown))
        waited = max(0, (floor - self.clock.now()).total_seconds())
        self.clock.sleep(waited)
        return waited

    def _signal(self, entry):
        from ejecutor.signal_check import wait_for_steady_window
        services = list(self.baselines)
        if self.prometheus_range_query_fn is None:
            result = {"ok": False, "elapsed_s": 0, "fuera_de_banda": ["linea base/consulta ausente"], "valores": {}}
        else:
            result = wait_for_steady_window(
                self.prometheus_range_query_fn, services, self.signal_bands,
                self.params["pre_seconds"],
                self.params.get("signal_wait_max_seconds", 600), sleep_fn=self.clock.sleep,
                step_seconds=self.params.get("signal_step_seconds", 15),
                recheck_wait_seconds=self.params.get("signal_recheck_wait_seconds", 60),
                metrics_by_service=SIGNAL_METRICS_BY_SERVICE,
                monotonic_fn=lambda: self.clock.now().timestamp(),
                now_fn=lambda: self.clock.now().timestamp())
        self.execution_log.event(entry, "senal", **result)
        if not result["ok"]:
            self.truth_log.append_case({"case_id": entry.case_id, "service": entry.service,
                                        "type": entry.type, "estado": "dudoso", "c_senal": result,
                                        "error": "SignalNotSteady"})
            self._phase(entry, "dudoso")
            raise SignalNotSteady(f"[{entry.case_id}] senal no estable; campana detenida")
        return result

    # ------------------------------------------------------------------
    def run_plan(self, entries, resume: bool = False):
        self._recover_history()
        outcomes = []
        for entry in entries:
            if resume and entry.case_id in self.state.completed_case_ids:
                continue
            outcomes.append(self.run_case(entry))
        return outcomes

    # ------------------------------------------------------------------
    def _manual_restore_commands(self, entry) -> list[str]:
        svc = entry.service
        if entry.type in ("cpu", "memory"):
            return [f"kubectl delete stresschaos inj-{entry.case_id} -n online-boutique"]
        if entry.type in ("delay", "loss"):
            return [f"kubectl delete networkchaos inj-{entry.case_id} -n online-boutique"]
        from ejecutor.kubeclient import ATTEMPT_ANNOTATION, CASE_ANNOTATION
        import json
        cleanup = json.dumps({"spec": {
            "strategy": {"type": "RollingUpdate", "rollingUpdate": {"maxSurge": "25%", "maxUnavailable": "25%"}},
            "template": {"metadata": {"annotations": {ATTEMPT_ANNOTATION: None, CASE_ANNOTATION: None}}}}})
        cleanup_command = f"kubectl patch deployment {svc} -n online-boutique --type=merge -p '{cleanup}'"
        if entry.type == "oom":
            base = self.baselines[svc]
            patch = json.dumps({"spec": {
                "strategy": base_strategy(base),
                "template": {"metadata": {"annotations": {ATTEMPT_ANNOTATION: None, CASE_ANNOTATION: None}},
                             "spec": {"containers": [{"name": "server", "resources": {
                                 "limits": {"memory": base.limits_memory},
                                 "requests": {"memory": base.requests_memory}}}]}}}})
            return [
                f"kubectl patch deployment {svc} -n online-boutique --type=strategic -p '{patch}'",
            ]
        if entry.type == "crashloop":
            base_val = self.base_env_values.get(svc, {}).get(entry.var, "<valor base desconocido>")
            return [
                f"kubectl set env deployment/{svc} -n online-boutique {entry.var}={base_val}",
                cleanup_command,
            ]
        return []

    def _restore_podnetworkchaos(self, entry):
        from ejecutor.hygiene import podnetworkchaos_has_rules
        if self.other_chaos_list_provider is None:
            raise RuntimeError("falta inventario PodNetworkChaos para confirmar restauracion")
        names = {p["metadata"]["name"] for p in self.pods_provider()["items"]
                 if p.get("metadata", {}).get("labels", {}).get("app") == entry.service}
        if not names:
            raise RuntimeError("servicio sin pods al restaurar red")
        budget = self.params.get("podnetworkchaos_wait_seconds", 120)
        if budget < 0:
            raise ValueError("podnetworkchaos_wait_seconds debe ser >= 0")
        started = self.clock.now()
        while names:
            objects = {obj["metadata"]["name"]: obj for obj in self.other_chaos_list_provider()["items"]
                       if obj.get("kind") == "PodNetworkChaos"}
            for name in list(names):
                obj = objects.get(name)
                if obj is None:
                    names.remove(name)
                elif not podnetworkchaos_has_rules(obj):
                    self.kubectl.delete_podnetworkchaos(name, entry.service)
                    names.remove(name)
            if not names:
                return
            waited = (self.clock.now() - started).total_seconds()
            if waited >= budget:
                raise RuntimeError(f"PodNetworkChaos conserva reglas activas: {sorted(names)}")
            self.clock.sleep(min(5, budget - waited))

    def _restore(self, entry, manifest_info, pods_before=None) -> bool:
        try:
            if pods_before is None:
                pods_before = getattr(self, "_case_pods_before", None)
            if entry.type in ("cpu", "memory"):
                if manifest_info:
                    restore_stresschaos(self.kubectl, manifest_info)
                else:
                    self.kubectl.delete_stresschaos("inj-" + entry.case_id)
            elif entry.type in ("delay", "loss"):
                if manifest_info:
                    restore_networkchaos(self.kubectl, manifest_info)
                else:
                    self.kubectl.delete_networkchaos("inj-" + entry.case_id)
                self._restore_podnetworkchaos(entry)
            elif entry.type == "oom":
                restore_oom(self.kubectl, entry.service, self.baselines[entry.service])
            elif entry.type == "crashloop":
                base_val = self.base_env_values[entry.service][entry.var]
                restore_crashloop(self.kubectl, entry.service, entry.var, base_val)
            if entry.type in ("cpu", "memory", "delay", "loss") and pods_before is not None:
                from ejecutor.contamination import restart_counts_from_pods_json
                before = restart_counts_from_pods_json(pods_before)
                current = self.pods_provider()
                target = {p["metadata"]["name"] for p in current["items"]
                          if p.get("metadata", {}).get("labels", {}).get("app") == entry.service}
                after = restart_counts_from_pods_json(current)
                if any(after[name] > before.get(name, 0) for name in target):
                    self.kubectl.rollout_restart(entry.service)
            self.kubectl.rollout_status(entry.service, timeout_s=self.params.get("rollout_timeout_s", 120))
            if self.restore_verifier:
                self.restore_verifier(entry)
            if entry.type in ("cpu", "memory", "delay", "loss"):
                provider = self.stresschaos_list_provider if entry.type in ("cpu", "memory") else self.networkchaos_list_provider
                if provider is None or any(obj["metadata"]["name"] == "inj-" + entry.case_id for obj in provider()["items"]):
                    raise RuntimeError("objeto Chaos no confirmado ausente")
                restored_at = self.clock.now()
            else:
                from ejecutor.runtime import parse_utc
                started = self.clock.now()
                budget = self.params.get("rollout_timeout_s", 120)
                while True:
                    pods = [p for p in self.pods_provider()["items"]
                            if p.get("metadata", {}).get("labels", {}).get("app") == entry.service
                            and not p.get("metadata", {}).get("deletionTimestamp")]
                    active_rs = [rs for rs in self.rs_provider(entry.service)["items"]
                                 if (rs.get("spec", {}).get("replicas", 0) or 0) > 0
                                 or (rs.get("status", {}).get("replicas", 0) or 0) > 0]
                    current_rs = max(active_rs, key=lambda rs: parse_utc(
                        rs["metadata"]["creationTimestamp"]), default=None)
                    template_hash = (current_rs.get("metadata", {}).get("labels", {}).get("pod-template-hash")
                                     if current_rs else None)
                    pods = [p for p in pods if template_hash and
                            p.get("metadata", {}).get("labels", {}).get("pod-template-hash") == template_hash]
                    ready_conditions = [next((c for c in pod.get("status", {}).get("conditions", [])
                                              if c.get("type") == "Ready" and c.get("status") == "True"), None)
                                        for pod in pods]
                    if pods and all(ready is not None for ready in ready_conditions):
                        stamps = []
                        for ready in ready_conditions:
                            stamp = ready.get("lastTransitionTime")
                            if not stamp and self.params.get("strict_ready_time"):
                                raise RuntimeError("Ready sin lastTransitionTime al restaurar")
                            stamps.append(parse_utc(stamp) if stamp else self.clock.now())
                        restored_at = max(stamps)
                        break
                    waited = (self.clock.now() - started).total_seconds()
                    if waited >= budget:
                        raise RuntimeError("pod no Ready al restaurar tras agotar rollout_timeout_s, revisar manualmente")
                    self.clock.sleep(min(2, budget - waited))
            self._restored_at = restored_at.isoformat().replace("+00:00", "Z")
            self.state.last_restored[entry.service] = {"case_id": entry.case_id, "t_restaurado": self._restored_at}
            for record in reversed(self.state.case_history):
                if record["case_id"] == entry.case_id and not record.get("t_restaurado"):
                    record["t_restaurado"] = self._restored_at
                    break
            self.state.save()
            self.execution_log.event(entry, "restaurado", t_restaurado=self._restored_at)
            return True
        except Exception as exc:
            self.execution_log.event(entry, "error_restauracion", returncode=1, error=str(exc))
            return False

    def run_case(self, entry) -> CaseOutcome:
        for attempt in range(3):
            self._retry_index = attempt
            try:
                outcome = self._run_attempt(entry)
            except HygieneNotClean as exc:
                self.truth_log.append_case({"case_id": entry.case_id, "service": entry.service,
                                            "type": entry.type, "motivo": str(exc),
                                            "estado": "excluido" if attempt == 2 else "reintento",
                                            "intento": attempt + 1})
                if attempt < 2:
                    self.clock.sleep(self.params["pre_seconds"] + self.params.get("separation_margin_seconds", 120))
                    continue
                outcome = CaseOutcome(entry.case_id, excluded=True, contamination_reasons=exc.problems)
                self.state.excluded_case_ids.append(entry.case_id)
                self.state.finish_case(entry.case_id, None, False)
                if any(problem.startswith(("c_senal_export:", "c_logs_export:")) for problem in exc.problems):
                    raise
                return outcome
            if not outcome.retryable:
                return outcome
            if attempt == 2:
                outcome.excluded = True
                self.state.excluded_case_ids.append(entry.case_id)
                self.truth_log.append_case({"case_id": entry.case_id, "service": entry.service,
                                            "type": entry.type, "estado": "excluido",
                                            "motivo": "ventana temporal/cluster sucia o export codigo 4"})
                self.state.finish_case(entry.case_id, outcome.t_inject, False)
                return outcome

    def _run_attempt(self, entry) -> CaseOutcome:
        outcome = CaseOutcome(case_id=entry.case_id)
        final_pods = None
        export_signal = None
        export_logs = None
        console.cprint(f"[{entry.case_id}] fase=higiene")
        self.state.begin_case(entry.case_id, "higiene")

        self.execution_log.event(entry, "higiene")
        pods_before, hygiene_waited = self._clean(entry)
        self._case_pods_before = pods_before
        from ejecutor.contamination import restart_counts_from_pods_json

        restarts_before = restart_counts_from_pods_json(pods_before)

        console.cprint(f"[{entry.case_id}] fase=asentamiento segundos={self.params['settle_after_ready_seconds']}")
        settled = self._wait_separation(entry, pods_before)
        self.execution_log.event(entry, "asentamiento", waited_seconds=settled)
        jaeger_ratio = self._guard_jaeger(entry)
        # Repetir higiene tras las esperas, antes de consultar la senal final.
        pods_preinject, _ = self._clean(entry, check_only=True)
        from ejecutor.contamination import check_contamination, not_ready_pods
        pre_reasons, _ = check_contamination(
            restarts_before=restarts_before, restarts_after=restart_counts_from_pods_json(pods_preinject),
            injected_pod_prefix=entry.service, is_cpu_or_memory=True,
            not_ready_after=not_ready_pods(pods_preinject), expected_not_ready_prefixes=[],
            previous_restore_pending=False)
        if pre_reasons:
            raise HygieneNotClean(entry.case_id, pre_reasons)

        previous_rs = None
        if self.params.get("strict_ready_time") and entry.type in ("oom", "crashloop"):
            previous_rs = {obj["metadata"].get("uid") or obj["metadata"].get("name")
                           for obj in self.rs_provider(entry.service)["items"]}

        signal_result = self._signal(entry)
        final_pods, _ = self._clean(entry, check_only=True, immediate=True)
        final_reasons, _ = check_contamination(
            restarts_before=restarts_before, restarts_after=restart_counts_from_pods_json(final_pods),
            injected_pod_prefix=entry.service, is_cpu_or_memory=True,
            not_ready_after=not_ready_pods(final_pods), expected_not_ready_prefixes=[],
            previous_restore_pending=False)
        if final_reasons:
            raise HygieneNotClean(entry.case_id, final_reasons)

        manifest_info = None
        t0 = self.clock.now()
        pending_error = None
        export_code = None
        self._restored_at = None
        try:
            console.cprint(f"[{entry.case_id}] fase=inyectando")
            self._phase(entry, "inyectando")

            if entry.type == "cpu":
                manifest_info = render_stresschaos_manifest(
                    self.stresschaos_template_cpu,
                    entry.service,
                    entry.case_id,
                    self.params["fault_duration_seconds"],
                    self.manifests_dir,
                    "cpu",
                )
                self.kubectl.apply_stresschaos(manifest_info.rendered_path, manifest_info.name)
                sc = self.stresschaos_get_provider(manifest_info.name)
                from ejecutor.tinject import t_inject_from_stresschaos

                t_inject, source = t_inject_from_stresschaos(sc)
            elif entry.type == "memory":
                manifest_info = render_stresschaos_manifest(
                    self.stresschaos_template_mem,
                    entry.service,
                    entry.case_id,
                    self.params["fault_duration_seconds"],
                    self.manifests_dir,
                    "memory",
                )
                self.kubectl.apply_stresschaos(manifest_info.rendered_path, manifest_info.name)
                sc = self.stresschaos_get_provider(manifest_info.name)
                from ejecutor.tinject import t_inject_from_stresschaos

                t_inject, source = t_inject_from_stresschaos(sc)
            elif entry.type in ("delay", "loss"):
                template = self.networkchaos_template_delay if entry.type == "delay" else self.networkchaos_template_loss
                manifest_info = render_networkchaos_manifest(template, entry.service, entry.case_id,
                    self.params["fault_duration_seconds"], self.manifests_dir, entry.type)
                self.kubectl.apply_networkchaos(manifest_info.rendered_path, manifest_info.name)
                from ejecutor.tinject import t_inject_from_networkchaos
                t_inject, source = t_inject_from_networkchaos(self.networkchaos_get_provider(manifest_info.name))
            elif entry.type == "oom":
                inject_oom(self.kubectl, entry.service, self.oom_memory_limit,
                           attempt=self.state.next_attempt(entry.case_id), case_id=entry.case_id)
                t_inject, source = self._replicaset_time(entry, t0, previous_rs)
            elif entry.type == "crashloop":
                inject_crashloop(self.kubectl, entry.service, entry.var,
                                attempt=self.state.next_attempt(entry.case_id), case_id=entry.case_id)
                t_inject, source = self._replicaset_time(entry, t0, previous_rs)
            else:
                raise ValueError(f"tipo de fallo desconocido: {entry.type!r}")

            outcome.t_inject = t_inject
            outcome.t_inject_source = source
            self._last_t_inject_by_service[entry.service] = t_inject
            self.state.case_history.append({"case_id": entry.case_id, "service": entry.service,
                                            "t_inject": t_inject, "t_restaurado": None})
            self.state.save()
            from ejecutor.cleanliness import temporal_check
            temporal = temporal_check(t_inject, self._other_intervals(t_inject), self.params["pre_seconds"],
                                      self.params.get("separation_margin_seconds", 120), self._separation_ref)
            if not temporal["ok"]:
                raise DirtyWindow("ventana PRE solapa un intervalo previo")
            self.execution_log.event(entry, "inyectado", returncode=0)
            console.cprint(f"[{entry.case_id}] fase=inyectado t_inject_registrado=true")

            wait_s = self.params["post_seconds"] + self.params["export_delay_seconds"]
            console.cprint(f"[{entry.case_id}] fase=esperando_post segundos={wait_s}")
            if t_inject not in self.state.other_injection_times:
                self.state.other_injection_times.append(t_inject)
                self.state.save()
            self._phase(entry, "esperando_post")
            self.clock.sleep(wait_s)

            console.cprint(f"[{entry.case_id}] fase=exportando")
            self._phase(entry, "exportando")
            other_times = [t for t in self.state.other_injection_times if t != t_inject]
            first_case = not other_times
            export_result = self.exporter.export_case(
                case_id=entry.case_id,
                t_inject=t_inject,
                pre_seconds=self.params["pre_seconds"],
                post_seconds=self.params["post_seconds"],
                topology_file=self.topology_file,
                other_injections=other_times,
                output_dir=self.output_dir_cases,
                first_case=first_case,
                other_intervals=self._other_intervals(t_inject),
                require_clean_window=self.params.get("require_clean_window", False),
                overwrite=self._retry_index > 0,
            )
            export_code = export_result.returncode
            outcome.export_result = "ok" if export_result.ok and export_result.returncode != 4 else "export_fallido"
            self.execution_log.event(entry, "exportado", returncode=export_result.returncode)
            if outcome.export_result == "ok":
                metrics_path = os.path.join(self.output_dir_cases, entry.case_id, "metrics.json")
                export_signal = signal_check_from_export(
                    metrics_path, self.signal_baseline,
                    {service: SIGNAL_METRICS_BY_SERVICE.get(service, ("cpu", "mem"))
                     for service in self.baselines})
                self.execution_log.event(entry, "senal_export", **export_signal)
                export_logs = logs_check_from_export(metrics_path)
                self.execution_log.event(entry, "logs_export", **export_logs)
                problems = [f"c_logs_export: {reason}" for reason in export_logs["motivos"]]
                if not export_signal["ok"]:
                    problems = [
                        f"c_senal_export: {metric}"
                        for metric in export_signal["metricas_fuera_de_banda"]] + problems
                if problems:
                    raise HygieneNotClean(entry.case_id, problems)
            console.cprint(f"[{entry.case_id}] fase=exportado resultado={outcome.export_result}")

        except BaseException as exc:
            pending_error = exc
            self.execution_log.event(entry, "error_caso", returncode=1, error=str(exc))
        finally:
            console.cprint(f"[{entry.case_id}] fase=restaurando")
            self._phase(entry, "restaurando")
            restored = self._restore(entry, manifest_info)
            outcome.restore_result = "ok" if restored else "fallido"
            outcome.t_restaurado = self._restored_at if restored else None
            outcome.end_time = self.clock.now().strftime("%Y-%m-%dT%H:%M:%SZ")
            self.execution_log.event(entry, "restaurado", returncode=0 if restored else 1)

        pods_after = self.pods_provider()
        from ejecutor.contamination import (
            check_contamination,
            not_ready_pods,
            restart_counts_from_pods_json,
        )

        restarts_after = restart_counts_from_pods_json(pods_after)
        outcome.contamination_reasons, induced_pods = check_contamination(
            restarts_before=(restart_counts_from_pods_json(final_pods)
                             if final_pods is not None else restarts_before),
            restarts_after=restarts_after,
            injected_pod_prefix=entry.service,
            is_cpu_or_memory=entry.type in ("cpu", "memory", "delay", "loss"),
            not_ready_after=not_ready_pods(pods_after),
            expected_not_ready_prefixes=[],
            previous_restore_pending=False,
            fault_type=entry.type,
            pods_after_json=pods_after,
        )

        self.truth_log.append_case(
            {
                "case_id": entry.case_id,
                "type": entry.type,
                "service": entry.service,
                "var": entry.var,
                "t_inject": outcome.t_inject,
                "t_inject_source": outcome.t_inject_source,
                "t_restaurado": outcome.t_restaurado,
                "end_time": outcome.end_time,
                "export_result": outcome.export_result,
                "restore_result": outcome.restore_result,
                "contaminado": len(outcome.contamination_reasons) > 0,
                "reinicio_inducido_por_falla": bool(induced_pods),
                "b_cluster_ok": (not outcome.contamination_reasons and outcome.restore_result == "ok"
                                 and self.networkchaos_list_provider is not None and self.deployments_provider is not None
                                 and self.other_chaos_list_provider is not None),
                "contamination_reasons": outcome.contamination_reasons,
                "jaeger_memory_ratio": jaeger_ratio,
                "hygiene_waited_seconds": hygiene_waited,
                "settle_waited_seconds": settled,
                "error": str(pending_error) if pending_error else None,
            }
        )
        outcome.retryable = (isinstance(pending_error, DirtyWindow) or export_code == 4 or bool(outcome.contamination_reasons))
        from ejecutor.cleanliness import write_cleanliness
        # Adaptar el nombre de la lista a la firma existente de cleanliness;
        # c_senal procede del export, incluso cuando fallo y se reintentara.
        cleanliness_signal = signal_result if export_signal is None else {
            **export_signal, "fuera_de_banda": export_signal["metricas_fuera_de_banda"]}
        write_cleanliness(self, entry, outcome, cleanliness_signal, export_code, logs=export_logs)

        if outcome.restore_result != "ok":
            self._phase(entry, "restauracion_fallida")
            manual = self._manual_restore_commands(entry)
            for line in manual:
                print(line)  # deliberado: va a consola para operador humano,
                # pero por disenio estos comandos SI contienen servicio/tipo
                # (son para restaurar a mano) y por eso NO pasan por
                # console.cprint; el enunciado exige "comandos manuales
                # exactos" aqui, en tension con "nunca mencionar tipo ni
                # servicio" -- ver INFORME_FINAL.md, seccion de supuestos.
            raise RestoreFailed(entry.case_id, manual)

        if pending_error is not None and not isinstance(pending_error, DirtyWindow):
            self._phase(entry, "interrumpido")
            raise pending_error

        if outcome.retryable:
            return outcome
        if outcome.export_result == "ok":
            self.state.finish_case(entry.case_id, outcome.t_inject, export_ok=True)
        else:
            self.state.finish_case(entry.case_id, outcome.t_inject, export_ok=False)

        console.cprint(f"[{entry.case_id}] fase=hecho")
        self.execution_log.event(entry, "hecho", returncode=0)
        return outcome
