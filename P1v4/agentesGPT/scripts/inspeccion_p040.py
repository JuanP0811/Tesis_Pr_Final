"""F5 de p1-0.4.0: inspección del catálogo nativo de Codex sin inferencia (docs/PLAN_P040.md).

Para un caso RCAEval y uno del exportador propio:
- prepara P1 con la configuración por defecto (max_rondas=2);
- inspecciona los cuatro especialistas y el rca de la ronda 0 (el rca ya con el esquema y el bloque de consultas);
- crea una ronda 1 sintética SIN modelo: una consulta guionada a traces, la instancia traces.r1, un pool r1
  sellado con esa respuesta como sin_respuesta y la instancia rca.r1; e inspecciona traces.r1 y rca.r1;
- revisa que cada esquema de generación cumpla las reglas de salida estricta (objetos cerrados y todas las
  propiedades requeridas).

No llama al modelo: usa `codex debug prompt-input` con un CODEX_HOME vacío (scripts/inspect_native_catalog_p1.py).
Uso: .venv-native/Scripts/python.exe -B scripts/inspeccion_p040.py   (con RCA_CODEX_EXE apuntando al Codex de P1v4)
"""

import json
import os
from pathlib import Path
import sys

project = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True
sys.path.insert(0, str(project / "src"))
sys.path.insert(0, str(project / "scripts"))

from rca_gpt.case import case_context  # noqa: E402
from rca_gpt.io import ROOT, canonical, read_json, sha256, write_new  # noqa: E402
from rca_gpt.offline import prompt_variant  # noqa: E402
from rca_gpt.p1.consultas import agrupar, respuesta_schema, validar_consultas, validar_respuesta  # noqa: E402
from rca_gpt.p1.launch import stage_dir, stage_role  # noqa: E402
from rca_gpt.p1.pool import build_pool, extend_pool  # noqa: E402
from rca_gpt.p1.prepare import (consultable, load_prepared_p1, prepare_instance, prepare_p1, rca_prompt_block,  # noqa: E402
                                rca_schema)
from rca_gpt.p1.prompts import SPECIALISTS, compose_answer, compose_rca_round  # noqa: E402
from inspect_native_catalog_p1 import inspect  # noqa: E402

OUT = ROOT / "local-validation/p040-native"
CASES = (("../fixtures_rcaeval/case-0001", "case-0001"), ("../fixtures_reales/case-2001", "case-2001"))


def strict_problems(schema, path="$"):
    """Reglas de salida estricta: cada objeto cerrado y con todas sus propiedades requeridas."""
    problems = []
    if isinstance(schema, dict):
        if schema.get("type") == "object" or "properties" in schema:
            props = schema.get("properties", {})
            if schema.get("additionalProperties") is not False:
                problems.append(path + ": additionalProperties no es false")
            if set(schema.get("required", [])) != set(props):
                problems.append(path + ": required no cubre todas las propiedades")
        if schema.get("type") == "array" and "items" not in schema:
            problems.append(path + ": array sin items")
        for key, value in schema.items():
            problems.extend(strict_problems(value, path + "." + key))
    elif isinstance(schema, list):
        for i, value in enumerate(schema):
            problems.extend(strict_problems(value, "%s[%d]" % (path, i)))
    return problems


def check(root, slot, results):
    report, output = inspect(root, slot)
    generation = read_json(stage_dir(root, slot) / "generation.schema.json")
    results[slot] = {"approved": report["bounded_auxiliaries_approved"], "report": str((output / "report.json").relative_to(ROOT)),
                     "report_sha256": sha256(output / "report.json"), "policy_sha256": report["policy_sha256"],
                     "mcp_tools": report["mcp_tools"], "native_helpers": report["native_helpers"],
                     "failed_controls": [k for k, v in report["controls"].items() if not v and k != "credentials_copied"],
                     "generation_schema_strict_problems": strict_problems(generation)}
    print(slot, "aprobado" if results[slot]["approved"] else "NO APROBADO",
          "esquema estricto" if not results[slot]["generation_schema_strict_problems"] else results[slot]["generation_schema_strict_problems"])


def one(case_rel, cid):
    case_dir = (ROOT / case_rel).resolve()
    root = prepare_p1(case_dir, OUT / ("p1-" + cid), case_id=cid)
    _, config, snapshot, _ = load_prepared_p1(root)
    results = {}
    for role in SPECIALISTS:
        stage_role(root, role)
        check(root, role, results)
    build_pool(root, {role: {"status": "failed", "findings": None, "reason": "inspeccion_sin_modelo"} for role in SPECIALISTS})
    stage_role(root, "rca")
    check(root, "rca", results)
    # Ronda 1 sintética, sin modelo.
    s = snapshot["services"]
    destino = "traces" if "traces" in consultable(snapshot) else consultable(snapshot)[0]
    consulta = {"para": destino, "servicios": [s[0], s[1]], "hipotesis_a": "El origen está en %s" % s[0],
                "hipotesis_b": "El origen está en %s" % s[1], "si_a_se_observaria": "%s cambia primero" % s[0],
                "si_b_se_observaria": "%s cambia primero" % s[1], "pregunta": "¿Qué servicio cambia primero?"}
    aceptadas, rechazadas = validar_consultas([consulta], s, consultable(snapshot))
    por_rol, registro = agrupar(aceptadas, case_id=cid, ronda=1)
    variant, context = prompt_variant(snapshot), case_context(snapshot)
    slot = destino + ".r1"
    preguntas = por_rol[destino]
    prepare_instance(root, slot, prompt=compose_answer(destino, variant, preguntas, config.answer_max_tool_calls, context),
                     schema_file="respuesta.schema.json", schema=respuesta_schema(s, [q["pregunta_id"] for q in preguntas]),
                     inputs={"preguntas": preguntas})
    stage_role(root, slot)
    check(root, slot, results)
    extend_pool(root, 1, registro, {destino: {"slot": slot, "status": "failed", "output": None,
                                              "reason": "inspeccion_sin_modelo"}},
                lambda output, ids, observed, swaps: validar_respuesta(output, s, ids, observed, swaps))
    vistas = {"aceptadas": [{"pregunta_id": e["pregunta_id"], "para": e["para"], **e["original"]} for e in registro],
              "descartadas": []}
    prepare_instance(root, "rca.r1", prompt=compose_rca_round(variant, 1, vistas, rca_prompt_block(config, snapshot, 1), context),
                     schema_file="diagnosis.schema.json", schema=rca_schema(config, snapshot), inputs={"vistas": vistas})
    stage_role(root, "rca.r1")
    check(root, "rca.r1", results)
    return results


def main():
    if not os.environ.get("RCA_CODEX_EXE"):
        raise SystemExit("Definir RCA_CODEX_EXE con el codex.exe de P1v4/tools")
    OUT.mkdir(parents=True, exist_ok=False)
    summary = {"architecture_version": "p1-0.4.0", "model_called": False, "cases": {}}
    for case_rel, cid in CASES:
        summary["cases"][cid] = one(case_rel, cid)
    policies = {r["policy_sha256"] for c in summary["cases"].values() for r in c.values()}
    summary["single_policy_sha256"] = policies.pop() if len(policies) == 1 else None
    summary["all_approved"] = all(r["approved"] and not r["generation_schema_strict_problems"]
                                  for c in summary["cases"].values() for r in c.values())
    write_new(OUT / "resumen.json", summary)
    print(canonical({"all_approved": summary["all_approved"], "single_policy_sha256": summary["single_policy_sha256"]}))
    return 0 if summary["all_approved"] and summary["single_policy_sha256"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
