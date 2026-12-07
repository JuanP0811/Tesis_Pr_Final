"""Condición de control de p1-0.4.0 (docs/PREREGISTRO_P040.md). CONSUME CUOTA (una sesión rca).

Clona una corrida P1 terminada, borra todo lo posterior al pool v0 y lanza una sesión rca NUEVA con el prompt de la
ronda 0 y sin respuestas. Mide cuánto cambia el Top-1 por una simple segunda pasada. El resultado va a
<destino>/control.json y no altera la corrida original. No lee ninguna verdad.

Es la misma lógica que scripts/piloto_p040.py (pilotos 1 y 2), separada para que la use scripts/campaign.py.
uso: python -B scripts/control_p040.py <corrida_p1> <destino>
"""

import json
from pathlib import Path
import shutil
import sys

project = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True
if str(project / "src") not in sys.path:
    sys.path.insert(0, str(project / "src"))

from rca_gpt.io import read_json  # noqa: E402


def needs_control(run):
    """¿Hizo el rca al menos una consulta aceptada? Solo esas corridas llevan control."""
    path = Path(run) / "artifacts/consultas.json"
    if not path.exists():
        return False
    return any(r.get("aceptadas") for r in read_json(path).get("rondas", []))


def clone_v0(source, dst):
    """Copia la corrida y deja solo lo necesario para relanzar el rca de la ronda 0 sobre el pool v0."""
    source, dst = Path(source), Path(dst)
    if dst.exists():
        raise FileExistsError("ya existe: %s" % dst)
    shutil.copytree(source, dst)
    for rel in ("private/p1/rca/launcher", "private/p1/rca/mcp", "artifacts"):
        shutil.rmtree(dst / rel)
        (dst / rel).mkdir(parents=True)
    for path in list((dst / "agents").iterdir()) + list((dst / "private/p1").iterdir()):
        if "." in path.name and path.is_dir():          # instancias de ronda: logs.r1, rca.r1, ...
            shutil.rmtree(path)
    for path in (dst / "private/p1/pool").glob("pool-r*"):
        path.unlink()
    shutil.rmtree(dst / "private/p1/consultas", ignore_errors=True)
    for rel in ("private/p1/phases.json", "private/isolation-canary.txt"):
        (dst / rel).unlink(missing_ok=True)
    return dst


def run_control(source, dst):
    from rca_gpt.p1.launch import stage_role, verify_isolation_role
    from rca_gpt.p1.runner import PreflightError, require_release_p1, run_role_session
    dst = clone_v0(source, dst)
    policy = require_release_p1("rca")
    stage_role(dst, "rca")
    if verify_isolation_role(dst, "rca")["status"] != "verified":
        raise PreflightError("Sondas de aislamiento fallidas en el control")
    outcome = run_role_session(dst, "rca", policy)
    output = outcome.get("output") if isinstance(outcome.get("output"), dict) else {}
    result = {"source": str(Path(source)), "status": outcome["status"], "reason": outcome.get("reason"),
              "usage": outcome.get("usage"), "elapsed_seconds": outcome.get("elapsed_seconds"),
              "ranking": [{"service": r.get("service"), "confidence": r.get("confidence")}
                          for r in output.get("ranking") or [] if isinstance(r, dict)],
              "consultas_emitidas": len(output.get("consultas") or [])}
    (dst / "control.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return result


def control_top1(dst):
    path = Path(dst) / "control.json"
    if not path.exists():
        return None
    ranking = read_json(path).get("ranking") or []
    return ranking[0]["service"] if ranking else None


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    result = run_control(sys.argv[1], sys.argv[2])
    print(json.dumps({k: result[k] for k in ("status", "ranking")}, ensure_ascii=False))
    raise SystemExit(0 if result["status"] == "completed" else 1)
