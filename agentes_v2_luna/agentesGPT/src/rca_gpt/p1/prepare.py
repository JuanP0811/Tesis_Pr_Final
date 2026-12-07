"""Preparación de una ejecución P1: un directorio público por rol y un único recibo del controlador."""

from copy import deepcopy
from dataclasses import asdict, dataclass
import json
from pathlib import Path
import re

from ..case import B1Config, case_context, load_case_snapshot, validate_snapshot
from ..offline import prompt_variant, source_manifest
from ..io import ROOT, LEGACY_ROOT, digest, inside_root, read_json, scoped_file, sha256, write_new
from .prompts import ROLES, SPECIALISTS, TEMPLATE_FILES, compose_prompt, prompt_hashes, role_tools

ARCHITECTURE_VERSION = "p1-0.3.2"
# El controlador no impone presupuesto de consumo (decisión del usuario): estos topes por sesión
# existen solo porque el código exige enteros positivos y para evitar procesos colgados.
# B1 deberá usar los mismos valores antes de la campaña.
CONTROLLER_ASSETS = ("bootstrap.py", "bootstrap_p1.py", "schemas/diagnosis.schema.json", "schemas/evidence-package.schema.json",
                     "schemas/findings.schema.json", "schemas/source-assessment.schema.json", "requirements.windows-py313.lock.txt",
                     "scripts/check_case_processes.ps1") + tuple("prompts/" + name for name in TEMPLATE_FILES)
RECEIPT_KEYS = {"architecture_version", "method", "case_id", "config", "snapshot_sha256", "source_manifest_sha256",
                "assets_sha256", "legacy_sha256", "architecture_sha256", "controller_assets_sha256",
                "tool_roles_sha256", "role_tools", "prompt_sha256", "isolation_status", "execution_status",
                "identity_sha256"}


@dataclass(frozen=True)
class P1Config(B1Config):
    max_tool_calls: int = 500
    case_timeout_seconds: int = 1800
    # Tamaño de página de read_findings (mecanismo interno de P1). No altera lo que devuelven las
    # herramientas de observación, que siguen limitadas por max_result_chars igual que en B1.
    findings_page_chars: int = 24000

    def __post_init__(self):
        super().__post_init__()
        if type(self.findings_page_chars) is not int or self.findings_page_chars < self.max_result_chars:
            raise ValueError("findings_page_chars debe ser entero y >= max_result_chars")


def role_dir(root, role):
    return root / "agents" / role


def role_private(root, role, part):
    return root / "private" / "p1" / role / part


def audit_path(root, role):
    return scoped_file(root, "private/p1/%s/mcp/tool-audit.jsonl" % role)


def specialized_findings_schema(services):
    schema = deepcopy(read_json(ROOT / "schemas/findings.schema.json"))
    for section in ("observations", "suspects"):
        schema["properties"][section]["items"]["properties"]["service"] = {"type": "string", "enum": list(services)}
    related = schema["properties"]["suspects"]["items"]["properties"]["related_service"]
    related.pop("minLength", None)
    related["enum"] = [*services, None]
    return schema


def rca_diagnosis_schema(services):
    """Esquema del correlacionador: el diagnóstico de B1 con source_assessment antepuesto.

    source_assessment va primero para que el modelo evalúe cada sospechoso antes de ordenar. El
    controlador lo separa antes de validar el diagnóstico con el esquema común a B1.
    """
    base = deepcopy(read_json(ROOT / "schemas/diagnosis.schema.json"))
    assessment = deepcopy(read_json(ROOT / "schemas/source-assessment.schema.json"))
    for key in ("$schema", "title", "description"):
        assessment.pop(key, None)
    assessment["items"]["properties"]["role"] = {"type": "string", "enum": list(SPECIALISTS)}
    assessment["items"]["properties"]["service"] = {"type": "string", "enum": list(services)}
    base["title"] = "P1 rca diagnostic submission v0.3"
    base["required"] = ["source_assessment", *base["required"]]
    base["properties"] = {"source_assessment": assessment, **base["properties"]}
    return base


def _modules():
    return sorted(list((ROOT / "src/rca_gpt").glob("*.py")) + list((ROOT / "src/rca_gpt/p1").glob("*.py")))


def prepare_p1(case_dir, output, *, case_id, config=None):
    config = config or P1Config()
    snapshot = load_case_snapshot(case_dir, case_id=case_id)
    variant = prompt_variant(snapshot)
    root = inside_root(output)
    root.mkdir(parents=True, exist_ok=False)
    for name in ("private", "agents", "artifacts", "private/p1", "private/p1/pool"):
        (root / name).mkdir()
    context = case_context(snapshot)
    write_new(root / "private/snapshot.json", snapshot)
    for role in ROLES:
        public = role_dir(root, role)
        public.mkdir()
        for part in ("mcp", "launcher"):
            role_private(root, role, part).mkdir(parents=True)
        write_new(public / "context.json", context)
        if role == "rca":
            write_new(public / "diagnosis.schema.json", rca_diagnosis_schema(snapshot["services"]))
            (public / "evidence-package.schema.json").write_bytes((ROOT / "schemas/evidence-package.schema.json").read_bytes())
        else:
            write_new(public / "findings.schema.json", specialized_findings_schema(snapshot["services"]))
        (public / ".rca-boundary").write_text("P1 role boundary: %s\n" % role, encoding="utf-8")
        (public / "prompt.md").write_text(
            compose_prompt(role, variant) + "\nContexto del caso:\n" + json.dumps(context, ensure_ascii=False), encoding="utf-8")
    receipt = {"architecture_version": ARCHITECTURE_VERSION, "method": "p1", "case_id": case_id,
               "config": asdict(config), "snapshot_sha256": sha256(root / "private/snapshot.json"),
               "source_manifest_sha256": sha256(source_manifest(case_dir)),
               "assets_sha256": {role: {p.name: sha256(p) for p in sorted(role_dir(root, role).iterdir())}
                                 for role in ROLES},
               "legacy_sha256": {p.name: sha256(p) for p in sorted((LEGACY_ROOT / "agent_runtime").glob("*.py"))},
               "architecture_sha256": {str(p.relative_to(ROOT)): sha256(p) for p in _modules()},
               "controller_assets_sha256": {name: sha256(ROOT / name) for name in CONTROLLER_ASSETS},
               "tool_roles_sha256": sha256(LEGACY_ROOT / "agent_runtime/tool_roles.json"),
               "role_tools": {role: list(role_tools(role)) for role in ROLES},
               "prompt_sha256": prompt_hashes(variant)["composed"],
               "isolation_status": "not_verified", "execution_status": "prepared"}
    receipt["identity_sha256"] = digest(receipt)
    write_new(root / "private/run.json", receipt)
    return root


def load_prepared_p1(root):
    root = inside_root(root)
    receipt = read_json(scoped_file(root, "private/run.json"))
    if not isinstance(receipt, dict) or set(receipt) != RECEIPT_KEYS or receipt["method"] != "p1":
        raise ValueError("Preparación P1 incompatible o incompleta; crear una ejecución nueva")
    if digest({k: v for k, v in receipt.items() if k != "identity_sha256"}) != receipt["identity_sha256"]:
        raise ValueError("Identidad de preparación alterada")
    config = P1Config(**receipt["config"])
    if sha256(scoped_file(root, "private/snapshot.json")) != receipt["snapshot_sha256"]:
        raise ValueError("Snapshot alterado")
    if set(receipt["assets_sha256"]) != set(ROLES):
        raise ValueError("Roles preparados inconsistentes")
    for role, assets in receipt["assets_sha256"].items():
        actual = {p.name for p in role_dir(root, role).iterdir()}
        if actual != set(assets):
            raise ValueError("Artefacto público alterado")
        for name, expected in assets.items():
            if Path(name).name != name or sha256(scoped_file(root, Path("agents") / role / name)) != expected:
                raise ValueError("Artefacto público alterado")
    for name, expected in receipt["legacy_sha256"].items():
        if Path(name).name != name or sha256(LEGACY_ROOT / "agent_runtime" / name) != expected:
            raise ValueError("Dependencia de referencia alterada; preparar una ejecución nueva")
    if sha256(LEGACY_ROOT / "agent_runtime/tool_roles.json") != receipt["tool_roles_sha256"]:
        raise ValueError("Roles del runtime de referencia alterados")
    for name, expected in receipt["architecture_sha256"].items():
        if sha256(scoped_file(ROOT, name)) != expected:
            raise ValueError("Arquitectura alterada; preparar una ejecución nueva")
    if {str(p.relative_to(ROOT)) for p in _modules()} != set(receipt["architecture_sha256"]):
        raise ValueError("Cambió el conjunto de módulos; preparar una ejecución nueva")
    for name, expected in receipt["controller_assets_sha256"].items():
        if sha256(scoped_file(ROOT, name)) != expected:
            raise ValueError("Activo del controlador alterado; preparar una ejecución nueva")
    snapshot = read_json(scoped_file(root, "private/snapshot.json"))
    validate_snapshot(snapshot)
    if receipt["prompt_sha256"] != prompt_hashes(prompt_variant(snapshot))["composed"]:
        raise ValueError("Prompts alterados; preparar una ejecución nueva")
    if receipt["role_tools"] != {role: list(role_tools(role)) for role in ROLES}:
        raise ValueError("Catálogos por rol alterados")
    if snapshot["case_id"] != receipt["case_id"]:
        raise ValueError("Caso inconsistente")
    return root, config, snapshot, receipt
