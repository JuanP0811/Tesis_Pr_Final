"""Repite SOLO el correlacionador (rca) de P1 sobre pools ya sellados, sin tocar las corridas originales.

Uso (con el python del entorno nativo):
    .venv-native/Scripts/python.exe -B scripts/rca_repeat.py --reps 3 [--cases case-2018 ...] [--limit N]

Cada repetición copia la carpeta de la corrida aceptada original a
campaign_tierra_rca_rep/runs/<caso>-r<k>[-t<n>], vacía la etapa del rca, la prepara de nuevo, verifica el
aislamiento y lanza una sola sesión Codex del rca con el prompt vigente (sin cambios). Los especialistas no se
vuelven a ejecutar: el pool sellado es el mismo. Es un análisis de ruido del rca, no una corrida de campaña.

Es reanudable: estado en campaign_tierra_rca_rep/state.jsonl. Se detiene tras 2 fallos seguidos (p. ej. cuota).
"""

import argparse
import json
import os
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from rca_gpt.finalize import validate_result  # noqa: E402
from rca_gpt.p1.launch import stage_role, verify_isolation_role  # noqa: E402
from rca_gpt.p1.pool import delivered_records, read_audit  # noqa: E402
from rca_gpt.p1.prepare import load_prepared_p1  # noqa: E402
from rca_gpt.p1.runner import PreflightError, require_release_p1, run_role_session  # noqa: E402

SOURCE_RESULTS = ROOT / "ResultadosGPT_tierra/p1_tierra"
OUT = ROOT / "campaign_tierra_rca_rep"
STATE = OUT / "state.jsonl"

# Primero los casos informativos: abstenidos con medium, luego fallas de red, luego el resto.
PRIORITY = ["case-2008", "case-2018", "case-2020", "case-2021", "case-2022", "case-2024", "case-2025",
            "case-2019", "case-2023", "case-2026", "case-2027", "case-2028", "case-2029"]


def now():
    return datetime.now(timezone.utc).isoformat()


def read_state():
    if not STATE.exists():
        return []
    return [json.loads(line) for line in STATE.read_text(encoding="utf-8").splitlines() if line.strip()]


def append_state(**event):
    OUT.mkdir(parents=True, exist_ok=True)
    with STATE.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps({"at": now(), **event}, ensure_ascii=False) + "\n")


def source_folder(case):
    registro = json.loads((SOURCE_RESULTS / "casos" / case / "registro.json").read_text(encoding="utf-8"))
    return ROOT / registro["attempts"][-1]["folder"]


def clone(src, dst):
    shutil.copytree(src, dst)
    for rel in ("private/p1/rca/launcher", "private/p1/rca/mcp", "artifacts"):
        target = dst / rel
        shutil.rmtree(target)
        target.mkdir(parents=True)
    for rel in ("private/p1/phases.json", "private/isolation-canary.txt"):
        (dst / rel).unlink(missing_ok=True)


def one(case, rep, tries):
    name = "%s-r%d" % (case, rep) + ("-t%d" % tries if tries else "")
    dst = OUT / "runs" / name
    src = source_folder(case)
    clone(src, dst)
    policy = require_release_p1("rca")
    stage_role(dst, "rca")
    report = verify_isolation_role(dst, "rca")
    if report["status"] != "verified":
        raise PreflightError("Sondas de aislamiento fallidas")
    outcome = run_role_session(dst, "rca", policy)
    result = {"case": case, "rep": rep, "try": tries, "folder": str(dst.relative_to(ROOT)), "source": str(src.relative_to(ROOT)),
              "outcome": outcome["status"], "reason": outcome.get("reason"), "usage": outcome.get("usage"),
              "elapsed_seconds": outcome.get("elapsed_seconds"), "tool_calls": outcome.get("mcp_tool_calls_observed")}
    diagnosis = outcome.get("output")
    if outcome["status"] == "completed" and isinstance(diagnosis, dict):
        root, config, snapshot, receipt = load_prepared_p1(dst)
        records = delivered_records(read_audit(root, "rca", snapshot["case_id"]))
        try:
            validate_result(diagnosis, snapshot, records)
            result["valid"], result["validation_error"] = True, None
        except Exception as error:  # noqa: BLE001 - se registra, no se corrige
            result["valid"], result["validation_error"] = False, str(error)[:300]
        result["diagnosis_status"] = diagnosis.get("status")
        result["ranking"] = [{"service": c["service"], "failure_type": c["failure_type"], "confidence": c["confidence"]}
                             for c in diagnosis.get("ranking", [])]
        result["limitations"] = diagnosis.get("limitations", [])
    (dst / "rca-repeat-result.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    return result


def main():
    os.environ.setdefault("PYTHONUTF8", "1")
    parser = argparse.ArgumentParser()
    parser.add_argument("--reps", type=int, default=3)
    parser.add_argument("--cases", nargs="*")
    parser.add_argument("--limit", type=int)
    args = parser.parse_args()
    all_cases = ["case-%d" % n for n in range(2001, 2030)]
    cases = args.cases or (PRIORITY + [c for c in all_cases if c not in PRIORITY])
    state = read_state()
    done = {(e["case"], e["rep"]) for e in state if e.get("event") == "done"}
    tries = {}
    for e in state:
        if e.get("event") == "failed":
            tries[(e["case"], e["rep"])] = tries.get((e["case"], e["rep"]), 0) + 1
    jobs = [(c, r) for c in cases for r in range(1, args.reps + 1) if (c, r) not in done]
    if args.limit:
        jobs = jobs[:args.limit]
    print("pendientes: %d (hechos: %d)" % (len(jobs), len(done)), flush=True)
    consecutive = 0
    for case, rep in jobs:
        n = tries.get((case, rep), 0)
        print("[%s] %s rep %d (intento %d)..." % (datetime.now().strftime("%H:%M:%S"), case, rep, n + 1), flush=True)
        try:
            result = one(case, rep, n)
            ok = result["outcome"] == "completed"
        except BaseException as error:  # noqa: BLE001
            if isinstance(error, KeyboardInterrupt):
                raise
            append_state(event="failed", case=case, rep=rep, error="%s: %s" % (type(error).__name__, str(error)[:300]))
            tries[(case, rep)] = n + 1
            consecutive += 1
            print("   FALLO: %s: %s" % (type(error).__name__, str(error)[:200]), flush=True)
            if consecutive >= 2:
                print("Dos fallos seguidos: me detengo (¿cuota o infraestructura?).", flush=True)
                return 3
            continue
        if ok:
            consecutive = 0
            append_state(event="done", case=case, rep=rep, status=result.get("diagnosis_status"), valid=result.get("valid"),
                         top1=(result["ranking"][0]["service"] if result.get("ranking") else None),
                         seconds=result.get("elapsed_seconds"))
            print("   %s valid=%s top1=%s %.0fs" % (result.get("diagnosis_status"), result.get("valid"),
                  (result["ranking"][0]["service"] if result.get("ranking") else "-"), result.get("elapsed_seconds") or 0), flush=True)
        else:
            append_state(event="failed", case=case, rep=rep, error=str(result.get("reason")))
            tries[(case, rep)] = n + 1
            consecutive += 1
            print("   sesión fallida: %s" % result.get("reason"), flush=True)
            if consecutive >= 2:
                print("Dos fallos seguidos: me detengo.", flush=True)
                return 3
    print("fin", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
