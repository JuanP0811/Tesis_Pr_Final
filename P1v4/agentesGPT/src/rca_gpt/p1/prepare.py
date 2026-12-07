"""Preparación de una ejecución P1: un directorio público por rol y un único recibo del controlador."""

from copy import deepcopy
from dataclasses import asdict, dataclass
import json
from pathlib import Path
import re

from ..case import B1Config, case_context, load_case_snapshot, validate_snapshot
from ..offline import prompt_variant, source_manifest
from ..io import ROOT, LEGACY_ROOT, digest, inside_root, read_json, scoped_file, sha256, write_new
from .prompts import (ROLES, ROUND_TEMPLATE_FILES, SPECIALISTS, TEMPLATE_FILES, compose_prompt, prompt_hashes,
                      rca_consultas_block, role_of, ronda_of, role_tools, source_collected)

ARCHITECTURE_VERSION = "p1-0.4.0"
# El controlador no impone presupuesto de consumo (decisión del usuario): estos topes por sesión
# existen solo porque el código exige enteros positivos y para evitar procesos colgados.
# B1 deberá usar los mismos valores antes de la campaña.
CONTROLLER_ASSETS = ("bootstrap.py", "bootstrap_p1.py", "schemas/diagnosis.schema.json", "schemas/evidence-package.schema.json",
                     "schemas/findings.schema.json", "schemas/source-assessment.schema.json", "requirements.windows-py313.lock.txt",
                     "scripts/check_case_processes.ps1") + tuple("prompts/" + name for name in TEMPLATE_FILES + ROUND_TEMPLATE_FILES)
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
    # p1-0.4.0 (docs/PLAN_P040.md): rondas de consulta rca → especialista. max_rondas=0 reproduce p1-0.3.2
    # (prompt y esquema del rca sin consultas). Las sesiones de respuesta tienen topes propios, más bajos.
    max_rondas: int = 2
    answer_max_tool_calls: int = 60
    answer_timeout_seconds: int = 600

    def __post_init__(self):
        super().__post_init__()
        if type(self.findings_page_chars) is not int or self.findings_page_chars < self.max_result_chars:
            raise ValueError("findings_page_chars debe ser entero y >= max_result_chars")
        if type(self.max_rondas) is not int or not 0 <= self.max_rondas <= 9:
            raise ValueError("max_rondas debe ser un entero entre 0 y 9")
        for value in (self.answer_max_tool_calls, self.answer_timeout_seconds):
            if type(value) is not int or value <= 0:
                raise ValueError("Los límites de las respuestas deben ser enteros positivos")


def session_limits(config, slot):
    """(llamadas, segundos) de una sesión: las respuestas de especialistas usan los topes de respuesta."""
    if ronda_of(slot) > 0 and role_of(slot) in SPECIALISTS:
        return config.answer_max_tool_calls, config.answer_timeout_seconds
    return config.max_tool_calls, config.case_timeout_seconds


def consultable(snapshot):
    """Especialistas cuya fuente se recolectó en el caso: los únicos destinos posibles de una consulta."""
    return [role for role in SPECIALISTS if source_collected(snapshot, role)]


def rca_schema(config, snapshot):
    """Esquema público del rca: el de p1-0.3.2, más consultas si la configuración permite rondas."""
    base = rca_diagnosis_schema(snapshot["services"])
    targets = consultable(snapshot)
    if config.max_rondas == 0 or not targets:
        return base
    from .consultas import rca_round_schema
    return rca_round_schema(base, snapshot["services"], targets)


def rca_prompt_block(config, snapshot, ronda):
    """Bloque de consultas para el rca de la ronda `ronda`, o None si ya no puede consultar."""
    targets = consultable(snapshot)
    if ronda >= config.max_rondas or not targets:
        return None
    from .consultas import MAX_CONSULTAS
    return rca_consultas_block(config.max_rondas - ronda, config.max_rondas, targets, MAX_CONSULTAS)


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
            write_new(public / "diagnosis.schema.json", rca_schema(config, snapshot))
            (public / "evidence-package.schema.json").write_bytes((ROOT / "schemas/evidence-package.schema.json").read_bytes())
        else:
            write_new(public / "findings.schema.json", specialized_findings_schema(snapshot["services"]))
        (public / ".rca-boundary").write_text("P1 role boundary: %s\n" % role, encoding="utf-8")
        block = rca_prompt_block(config, snapshot, 0) if role == "rca" else None
        text = compose_prompt(role, variant) if block is None else (
            compose_prompt(role, variant).rstrip("\n") + "\n\n" + block + "\n")
        (public / "prompt.md").write_text(
            text + "\nContexto del caso:\n" + json.dumps(context, ensure_ascii=False), encoding="utf-8")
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


# --------------------------------------------------------------- instancias de ronda (p1-0.4.0)

INSTANCE_FILE = "private/p1/%s/instance.json"
INSTANCE_KEYS = {"schema_version", "slot", "role", "ronda", "run_identity_sha256", "schema_file", "assets_sha256",
                 "inputs_sha256", "identity_sha256"}


def prepare_instance(prepared, slot, *, prompt, schema_file, schema, inputs):
    """Crea la carpeta pública y privada de una sesión de ronda (p. ej. logs.r1, rca.r1).

    El recibo de preparación es inmutable y solo cubre la ronda 0; cada instancia lleva su propio manifiesto
    ligado a la identidad de la corrida, con el hash de sus archivos públicos y de las entradas del controlador
    que la originaron (consultas validadas, versión del pool). Una instancia se crea una sola vez.
    """
    root, config, snapshot, receipt = load_prepared_p1(prepared)
    if ronda_of(slot) == 0:
        raise ValueError("La ronda 0 se prepara con prepare_p1")
    if schema_file not in ("findings.schema.json", "respuesta.schema.json", "diagnosis.schema.json"):
        raise ValueError("Esquema de instancia no permitido")
    public = role_dir(root, slot)
    public.mkdir(exist_ok=False)
    for part in ("mcp", "launcher"):
        role_private(root, slot, part).mkdir(parents=True)
    write_new(public / "context.json", case_context(snapshot))
    write_new(public / schema_file, schema)
    if role_of(slot) == "rca":
        (public / "evidence-package.schema.json").write_bytes((ROOT / "schemas/evidence-package.schema.json").read_bytes())
    (public / ".rca-boundary").write_text("P1 role boundary: %s\n" % slot, encoding="utf-8")
    (public / "prompt.md").write_text(prompt, encoding="utf-8")
    manifest = {"schema_version": 1, "slot": slot, "role": role_of(slot), "ronda": ronda_of(slot),
                "run_identity_sha256": receipt["identity_sha256"], "schema_file": schema_file,
                "assets_sha256": {p.name: sha256(p) for p in sorted(public.iterdir())},
                "inputs_sha256": digest(inputs)}
    manifest["identity_sha256"] = digest(manifest)
    write_new(scoped_file(root, INSTANCE_FILE % slot), manifest)
    return manifest


def load_instance(root, receipt, slot):
    """Verifica el manifiesto y los archivos públicos de una instancia de ronda."""
    manifest = read_json(scoped_file(root, INSTANCE_FILE % slot))
    if (not isinstance(manifest, dict) or set(manifest) != INSTANCE_KEYS or manifest["slot"] != slot
            or manifest["role"] != role_of(slot) or manifest["ronda"] != ronda_of(slot)
            or digest({k: v for k, v in manifest.items() if k != "identity_sha256"}) != manifest["identity_sha256"]):
        raise ValueError("Manifiesto de instancia alterado o incompleto")
    if manifest["run_identity_sha256"] != receipt["identity_sha256"]:
        raise ValueError("Instancia de otra ejecución")
    public = role_dir(root, slot)
    if {p.name for p in public.iterdir()} != set(manifest["assets_sha256"]):
        raise ValueError("Artefacto público de instancia alterado")
    for name, expected in manifest["assets_sha256"].items():
        if Path(name).name != name or sha256(scoped_file(root, Path("agents") / slot / name)) != expected:
            raise ValueError("Artefacto público de instancia alterado")
    return manifest

