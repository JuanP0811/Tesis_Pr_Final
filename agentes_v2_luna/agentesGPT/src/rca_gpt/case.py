"""Preparación del controlador: exportación privada -> snapshot sin manifiesto."""

from copy import deepcopy
from dataclasses import asdict, dataclass
import json
from pathlib import Path
import re

from .io import ROOT, LEGACY_ROOT, digest, inside_root, read_json, scoped_file, sha256, write_new


SOURCES = ("metrics", "logs", "traces", "kubernetes")
B1_TOOLS = ("list_services", "get_topology", "query_metrics", "query_logs",
            "query_traces", "get_k8s_state", "resolve_ip")
SNAPSHOT_KEYS = {"case_id", "dataset", "windows", "services", "capabilities", "availability",
                 "metrics", "logs", "traces", "topology", "kubernetes", "ips",
                 "events_possibly_expired", "logs_exact"}
FORBIDDEN_KEYS = {"inject_time", "t_inject", "ground_truth", "evidence_ground_truth",
                  "fault_family", "fault_type", "scenario_id", "experiment_id", "other_injections"}
CONTROL_MARKERS = re.compile(r"chaos[-_ ]?mesh|chaos-mesh\.org|\b(?:StressChaos|NetworkChaos|PodChaos|IOChaos|TimeChaos)\b|\b[A-Za-z]+Chaos\b", re.I)
# Objetos de Kubernetes que crea el inyector de fallas (PodNetworkChaos, NetworkChaos, StressChaos...). En un
# incidente real no existen: nombran el pod inyectado y delatan el servicio. Se descartan antes de sanear.
INJECTION_KIND = re.compile(r"Chaos$")
LOCAL_PATH = re.compile(r"[A-Za-z]:[\\/][^\s\"']*|/(?:home|Users)/[^\s\"']*")


@dataclass(frozen=True)
class B1Config:
    model: str = "gpt-6-luna"
    reasoning_effort: str = "high"
    max_tool_calls: int = 500
    max_result_chars: int = 12000
    tool_timeout_seconds: int = 20
    case_timeout_seconds: int = 1800

    def __post_init__(self):
        if self.model not in ("gpt-6-luna", "gpt-6.1-terra"):
            raise ValueError("Modelo fuera del diseño Luna/Terra")
        if self.reasoning_effort not in ("low", "medium", "high"):
            raise ValueError("Esfuerzo inválido")
        for value in (self.max_tool_calls, self.tool_timeout_seconds, self.case_timeout_seconds):
            if type(value) is not int or value <= 0:
                raise ValueError("Los límites deben ser enteros positivos")
        if type(self.max_result_chars) is not int or self.max_result_chars < 1600:
            raise ValueError("max_result_chars debe ser >= 1600")


def sanitize(value):
    """Guardia conservadora. No demuestra ausencia de toda fuga semántica."""
    if isinstance(value, dict):
        if FORBIDDEN_KEYS.intersection(value):
            raise ValueError("Metadato experimental en la proyección autorizada")
        return {k: sanitize(v) for k, v in value.items()}
    if isinstance(value, list):
        return [sanitize(v) for v in value]
    if isinstance(value, str):
        if CONTROL_MARKERS.search(value):
            raise ValueError("Marcador de control experimental en telemetría; revisar el caso")
        return LOCAL_PATH.sub("<LOCAL_PATH>", value)
    return value


def project_snapshot(snapshot):
    if set(snapshot) != SNAPSHOT_KEYS:
        raise ValueError("Cambió el contrato del adaptador existente")
    projected = deepcopy(snapshot)
    # El exportador duplica t_inject dentro de Kubernetes. Nunca reenviar window.
    projected["kubernetes"] = {k: deepcopy(snapshot["kubernetes"][k])
                               for k in ("snapshot_time", "pods", "events_grouped")}
    projected["kubernetes"]["events_grouped"] = [
        event for event in projected["kubernetes"]["events_grouped"]
        if not INJECTION_KIND.search(str(event.get("object_kind") or ""))]
    projected = sanitize(projected)
    validate_snapshot(projected)
    return projected


def validate_snapshot(snapshot):
    from .offline import is_offline_snapshot, validate_offline_snapshot
    if is_offline_snapshot(snapshot):
        validate_offline_snapshot(snapshot)
        if sanitize(snapshot) != snapshot:
            raise ValueError("Snapshot no saneado")
        return
    if set(snapshot) != SNAPSHOT_KEYS or not re.fullmatch(r"case-[0-9]{4,8}", snapshot["case_id"]):
        raise ValueError("Snapshot inválido")
    services = snapshot["services"]
    if not services or any(not isinstance(s, str) or not s.strip() for s in services) or len(set(services)) != len(services):
        raise ValueError("Servicios inválidos")
    windows = snapshot["windows"]
    if set(windows) != {"reference", "analysis"}:
        raise ValueError("Ventanas inválidas")
    for window in windows.values():
        if set(window) != {"start", "end"} or any(type(x) is not int or x < 0 for x in window.values()) or window["start"] >= window["end"]:
            raise ValueError("Ventanas inválidas")
    if windows["reference"]["end"] > windows["analysis"]["start"]:
        raise ValueError("Ventanas solapadas")
    if set(snapshot["availability"]) != set(services):
        raise ValueError("Disponibilidad incompleta")
    if sanitize(snapshot) != snapshot:
        raise ValueError("Snapshot no saneado")


def load_case_snapshot(case_dir, *, case_id):
    """Snapshot autorizado de un caso: exportador propio (manifest.json) o RCAEval convertido."""
    from .offline import is_offline_case, load_offline_case
    if not isinstance(case_id, str) or not re.fullmatch(r"case-[0-9]{4,8}", case_id):
        raise ValueError("Usar un case_id opaco case-0001")
    if is_offline_case(case_dir):
        snapshot = sanitize(load_offline_case(case_dir, case_id=case_id))
        validate_snapshot(snapshot)
        return snapshot
    from .legacy import OnlineCaseSource
    return project_snapshot(OnlineCaseSource(case_dir, case_id=case_id, dataset="online-boutique").snapshot())


def case_context(snapshot):
    from .offline import CONTEXT_NOTES, is_offline_snapshot
    context = {k: deepcopy(snapshot[k]) for k in ("case_id", "windows", "services", "availability")}
    context["phase_aliases"] = {"PRE": "reference", "POST": "analysis"}
    context["notes"] = (list(CONTEXT_NOTES) if is_offline_snapshot(snapshot) else
                        ["Ventanas de observación; no se comunica el origen de sus límites.",
                         "Kubernetes es una fotografía al exportar; puede ser posterior al incidente."])
    return context


def prepare_case(case_dir, output, *, case_id, config=None):
    from .offline import source_manifest

    config = config or B1Config()
    snapshot = load_case_snapshot(case_dir, case_id=case_id)
    root = inside_root(output)
    root.mkdir(parents=True, exist_ok=False)
    for name in ("private", "agent", "artifacts"):
        (root / name).mkdir()
    (root / "private/mcp").mkdir()
    context = case_context(snapshot)
    write_new(root / "private/snapshot.json", snapshot)
    write_new(root / "agent/context.json", context)
    for name in ("diagnosis.schema.json", "evidence-package.schema.json"):
        (root / "agent" / name).write_bytes((ROOT / "schemas" / name).read_bytes())
    (root / "agent/.rca-boundary").write_text("B1 case boundary\n", encoding="utf-8")
    from .fichas import compose_b1
    from .offline import prompt_variant
    prompt = compose_b1(prompt_variant(snapshot))
    (root / "agent/prompt.md").write_text(prompt + "\nContexto del caso:\n" + json.dumps(context, ensure_ascii=False), encoding="utf-8")
    # Esta información pertenece al controlador, nunca al modelo.
    receipt = {"architecture_version": "0.2.0", "method": "b1", "case_id": case_id,
               "config": asdict(config), "snapshot_sha256": sha256(root / "private/snapshot.json"),
               "source_manifest_sha256": sha256(source_manifest(case_dir)),
               "assets_sha256": {p.name: sha256(p) for p in sorted((root / "agent").iterdir())},
               "legacy_sha256": {p.name: sha256(p) for p in sorted((LEGACY_ROOT / "agent_runtime").glob("*.py"))},
               "architecture_sha256": {str(p.relative_to(ROOT)): sha256(p)
                                        for p in sorted((ROOT / "src/rca_gpt").glob("*.py"))},
               "controller_assets_sha256": {name: sha256(ROOT / name) for name in (
                   "bootstrap.py", "config/codex-release.json", "schemas/diagnosis.schema.json",
                   "schemas/evidence-package.schema.json", "requirements.windows-py313.lock.txt",
                   "scripts/check_case_processes.ps1")},
               "tool_roles_sha256": sha256(LEGACY_ROOT / "agent_runtime/tool_roles.json"),
               "isolation_status": "not_verified", "execution_status": "prepared"}
    receipt["identity_sha256"] = digest(receipt)
    write_new(root / "private/run.json", receipt)
    return root


def load_prepared(root):
    root = inside_root(root)
    receipt = read_json(scoped_file(root, "private/run.json"))
    required = {"architecture_version", "method", "case_id", "config", "snapshot_sha256",
                "source_manifest_sha256", "assets_sha256", "legacy_sha256", "architecture_sha256",
                "controller_assets_sha256",
                "tool_roles_sha256", "isolation_status", "execution_status", "identity_sha256"}
    if not isinstance(receipt, dict) or set(receipt) != required or receipt["method"] != "b1":
        raise ValueError("Preparación incompatible o incompleta; crear una ejecución nueva")
    if digest({k: v for k, v in receipt.items() if k != "identity_sha256"}) != receipt["identity_sha256"]:
        raise ValueError("Identidad de preparación alterada")
    config = B1Config(**receipt["config"])
    if sha256(scoped_file(root, "private/snapshot.json")) != receipt["snapshot_sha256"]:
        raise ValueError("Snapshot alterado")
    for name, expected in receipt["assets_sha256"].items():
        if Path(name).name != name or sha256(scoped_file(root, Path("agent") / name)) != expected:
            raise ValueError("Artefacto público alterado")
    for name, expected in receipt["legacy_sha256"].items():
        if Path(name).name != name or sha256(LEGACY_ROOT / "agent_runtime" / name) != expected:
            raise ValueError("Dependencia de referencia alterada; preparar una ejecución nueva")
    if sha256(LEGACY_ROOT / "agent_runtime/tool_roles.json") != receipt["tool_roles_sha256"]:
        raise ValueError("Roles del runtime de referencia alterados")
    for name, expected in receipt["architecture_sha256"].items():
        if sha256(scoped_file(ROOT, name)) != expected:
            raise ValueError("Arquitectura alterada; preparar una ejecución nueva")
    actual_modules = {str(p.relative_to(ROOT)) for p in (ROOT / "src/rca_gpt").glob("*.py")}
    if actual_modules != set(receipt["architecture_sha256"]):
        raise ValueError("Cambió el conjunto de módulos; preparar una ejecución nueva")
    for name, expected in receipt["controller_assets_sha256"].items():
        if sha256(scoped_file(ROOT, name)) != expected:
            raise ValueError("Activo del controlador alterado; preparar una ejecución nueva")
    snapshot = read_json(scoped_file(root, "private/snapshot.json"))
    validate_snapshot(snapshot)
    if snapshot["case_id"] != receipt["case_id"]:
        raise ValueError("Caso inconsistente")
    return root, config, snapshot, receipt
