"""F6 de p1-0.4.0: piloto de desarrollo con gpt-6-luna high (docs/PLAN_P040.md). CONSUME CUOTA.

Casos fijados antes de correr (EGT12, nunca el holdout), según p1-0.3.2 en resultados_p032/evaluacion:
- case-0002, case-0009 (verdad currencyservice) y case-0004 (productcatalogservice): P1 0.3.2 acertó 1/3, 1/3 y 0/3;
- case-0005 (checkoutservice) y case-0011 (productcatalogservice): P1 0.3.2 acertó 3/3. Controles de daño: la
  consulta no debe mover a P1 de un acierto.

Por caso, una corrida P1 v4 completa. Condición de control: si el rca hizo consultas aceptadas, se clona la corrida,
se borra todo lo posterior al pool v0 y se lanza una sesión rca NUEVA con el mismo prompt de la ronda 0 y sin
respuestas. Mide cuánto cambia el Top-1 por una simple segunda pasada, frente a lo que cambia con las respuestas.

Reanudable (piloto_p040/state.jsonl). Se detiene tras 2 fallos seguidos (p. ej. cuota). No abre ninguna verdad:
el análisis se hace después, con analisis/piloto_p040.py.
"""

import json
import os
from datetime import datetime, timezone
from pathlib import Path
import shutil
import sys

project = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True
sys.path.insert(0, str(project / "src"))

from rca_gpt.io import ROOT, read_json  # noqa: E402
from rca_gpt.p1.launch import stage_role, verify_isolation_role  # noqa: E402
from rca_gpt.p1.prepare import prepare_p1  # noqa: E402
from rca_gpt.p1.runner import PreflightError, require_release_p1, run_p1, run_role_session  # noqa: E402

CASES = ["case-0002", "case-0009", "case-0004", "case-0005", "case-0011"]
OUT = ROOT / os.environ.get("PILOTO_OUT", "piloto_p040")  # piloto 2: PILOTO_OUT=piloto_p040_v2
STATE = OUT / "state.jsonl"


def now():
    return datetime.now(timezone.utc).isoformat()


def log(**event):
    OUT.mkdir(parents=True, exist_ok=True)
    with STATE.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps({"at": now(), **event}, ensure_ascii=False) + "\n")
    print(json.dumps(event, ensure_ascii=False)[:300], flush=True)


def state():
    if not STATE.exists():
        return []
    return [json.loads(line) for line in STATE.read_text(encoding="utf-8").splitlines() if line.strip()]


def run_case(case, attempt):
    folder = OUT / "runs" / ("%s-a%d" % (case, attempt))
    root = prepare_p1((ROOT / "../fixtures_rcaeval" / case).resolve(), folder, case_id=case)
    execution = run_p1(root, allow_model_request=True)
    if execution.get("status") == "rca_failed":
        raise RuntimeError("rca de la ronda 0 fallido: %s" % execution.get("reason"))
    return root, execution


def control(case, source, attempt):
    """Segunda pasada del rca sobre el pool v0, con el prompt de la ronda 0 y sin respuestas."""
    dst = OUT / "control" / ("%s-a%d" % (case, attempt))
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
    policy = require_release_p1("rca")
    stage_role(dst, "rca")
    if verify_isolation_role(dst, "rca")["status"] != "verified":
        raise PreflightError("Sondas de aislamiento fallidas en el control")
    outcome = run_role_session(dst, "rca", policy)
    output = outcome.get("output") if isinstance(outcome.get("output"), dict) else {}
    return {"folder": str(dst.relative_to(ROOT)), "status": outcome["status"], "reason": outcome.get("reason"),
            "usage": outcome.get("usage"), "elapsed_seconds": outcome.get("elapsed_seconds"),
            "ranking": [{"service": r.get("service"), "confidence": r.get("confidence")}
                        for r in output.get("ranking") or [] if isinstance(r, dict)],
            "consultas_emitidas": len(output.get("consultas") or [])}


def main():
    os.environ.setdefault("PYTHONUTF8", "1")
    done = {e["case"] for e in state() if e.get("event") == "done"}
    attempts = {}
    for e in state():
        if e.get("event") == "failed":
            attempts[e["case"]] = attempts.get(e["case"], 0) + 1
    consecutive = 0
    for case in [c for c in CASES if c not in done]:
        attempt = attempts.get(case, 0) + 1
        log(event="start", case=case, attempt=attempt)
        try:
            root, execution = run_case(case, attempt)
            rondas = read_json(root / "artifacts/consultas.json")
            con_consultas = any(r.get("aceptadas") for r in rondas["rondas"])
            ctrl = control(case, root, attempt) if con_consultas else None
        except BaseException as error:  # noqa: BLE001 - se registra y se decide si seguir
            if isinstance(error, KeyboardInterrupt):
                raise
            log(event="failed", case=case, attempt=attempt, error="%s: %s" % (type(error).__name__, str(error)[:300]))
            consecutive += 1
            if consecutive >= 2:
                log(event="stopped", reason="dos fallos seguidos (¿cuota o infraestructura?)")
                return 3
            continue
        consecutive = 0
        log(event="done", case=case, attempt=attempt, folder=str(root.relative_to(ROOT)),
            final_rca=execution["final_rca"], consultas=execution["consultas"], control=ctrl,
            usage=execution.get("usage"), wall_clock_seconds=execution.get("wall_clock_seconds"))
    log(event="finished")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
