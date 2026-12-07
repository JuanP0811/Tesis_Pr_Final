"""F5 de p1-0.4.0: sondas reales de aislamiento (archivos y red, sin modelo) en instancias de ronda.

Prepara un caso, sella pools sin modelo y ejecuta verify_isolation_role en logs.r1 y rca.r1, además de comprobar
que el agente de una instancia no puede leer la carpeta de la ronda 0 de su mismo rol.
Uso: .venv-native/Scripts/python.exe -B scripts/sondas_p040.py   (con RCA_CODEX_EXE apuntando al Codex de P1v4)
"""

from pathlib import Path
import socket
import sys

project = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True
sys.path.insert(0, str(project / "src"))

from rca_gpt.case import case_context  # noqa: E402
from rca_gpt.io import ROOT, canonical, write_new  # noqa: E402
from rca_gpt.isolation import config_arguments  # noqa: E402
from rca_gpt.offline import prompt_variant  # noqa: E402
from rca_gpt.p1.consultas import agrupar, respuesta_schema, validar_consultas, validar_respuesta  # noqa: E402
from rca_gpt.p1.launch import load_stage_role, stage_role, verify_isolation_role  # noqa: E402
from rca_gpt.p1.pool import build_pool, extend_pool  # noqa: E402
from rca_gpt.p1.prepare import consultable, load_prepared_p1, prepare_instance, prepare_p1, rca_prompt_block, rca_schema  # noqa: E402
from rca_gpt.p1.prompts import SPECIALISTS, compose_answer, compose_rca_round  # noqa: E402
from rca_gpt.process import run_process  # noqa: E402

OUT = ROOT / "local-validation/p040-sondas"


def cross_read(root, slot, target):
    """¿Puede el perfil de agente de `slot` leer `target`? Debe ser False."""
    _, _, _, _, stage, spec, _ = load_stage_role(root, slot)
    settings = {**spec["common_settings"], "default_permissions": spec["agent_profile"]}
    argv = [spec["codex_executable"], *config_arguments(settings), "sandbox", "--include-managed-config",
            "--permission-profile", spec["agent_profile"], "--", sys.executable, "-I", "-B",
            str(ROOT / "src/rca_gpt/isolation_probe.py")]
    with socket.socket() as listener:   # con un listener real, una conexión rechazada no se confunde con bloqueo
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        probe = {"reads": [{"path": str(target), "allowed": False}], "writes": [],
                 "network_port": listener.getsockname()[1]}
        name = "cross-probe-" + Path(target).name
        result = run_process(argv, cwd=root / "agents" / slot, input_text=canonical(probe), timeout_seconds=45,
                             stdout_path=stage / (name + ".stdout"), stderr_path=stage / (name + ".stderr"))
    return result.returncode == 0 and '"status":"passed"' in result.stdout.replace(" ", "")


def main():
    OUT.mkdir(parents=True, exist_ok=False)
    root = prepare_p1((ROOT / "../fixtures_rcaeval/case-0002").resolve(), OUT / "p1-case-0002", case_id="case-0002")
    _, config, snapshot, _ = load_prepared_p1(root)
    s, variant, context = snapshot["services"], prompt_variant(snapshot), case_context(snapshot)
    build_pool(root, {r: {"status": "failed", "findings": None, "reason": "sondas_sin_modelo"} for r in SPECIALISTS})
    consulta = {"para": "logs", "servicios": [s[0], s[1]], "hipotesis_a": "A", "hipotesis_b": "B",
                "si_a_se_observaria": "x", "si_b_se_observaria": "y", "pregunta": "¿?"}
    aceptadas, _ = validar_consultas([consulta], s, consultable(snapshot))
    por_rol, registro = agrupar(aceptadas, case_id="case-0002", ronda=1)
    prepare_instance(root, "logs.r1", prompt=compose_answer("logs", variant, por_rol["logs"], 60, context),
                     schema_file="respuesta.schema.json", schema=respuesta_schema(s, ["r1q1"]), inputs={})
    results = {}
    stage_role(root, "logs.r1")
    results["logs.r1"] = verify_isolation_role(root, "logs.r1")["status"]
    results["logs.r1_no_lee_ronda0"] = cross_read(root, "logs.r1", root / "agents/logs/prompt.md")
    extend_pool(root, 1, registro, {"logs": {"slot": "logs.r1", "status": "failed", "output": None, "reason": "sondas"}},
                lambda o, i, ob, sw: validar_respuesta(o, s, i, ob, sw))
    vistas = {"aceptadas": [], "descartadas": []}
    prepare_instance(root, "rca.r1", prompt=compose_rca_round(variant, 1, vistas, rca_prompt_block(config, snapshot, 1), context),
                     schema_file="diagnosis.schema.json", schema=rca_schema(config, snapshot), inputs={})
    stage_role(root, "rca.r1")
    results["rca.r1"] = verify_isolation_role(root, "rca.r1")["status"]
    results["rca.r1_no_lee_respuesta"] = cross_read(root, "rca.r1", root / "agents/logs.r1/prompt.md")
    results["rca.r1_no_lee_pool"] = cross_read(root, "rca.r1", root / "private/p1/pool/pool-r1.json")
    write_new(OUT / "resumen.json", results)
    print(canonical(results))
    ok = results["logs.r1"] == results["rca.r1"] == "verified" and all(
        v for k, v in results.items() if k.endswith(("ronda0", "respuesta", "pool")))
    return 0 if ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
