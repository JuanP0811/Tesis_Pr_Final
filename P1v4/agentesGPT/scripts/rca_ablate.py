"""Ablación EXPLORATORIA del prompt del rca de P1 sobre pools sellados (no toca src/ ni prompts/).

    .venv-native/Scripts/python.exe -B scripts/rca_ablate.py --variants R1 R3 R2 --reps 3 [--cases ...] [--limit N]

Reutiliza la clonación y el aislamiento de scripts/rca_repeat.py. La única diferencia es que, tras preparar y
verificar el aislamiento, se reescribe agents/rca/prompt.md con la variante (el runner lee ese archivo). El hash de
la variante queda en cada rca-ablate-result.json. Reanudable (campaign_tierra_rca_abl/<variante>/state.jsonl).
"""
import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import rca_repeat as rr  # noqa: E402
from rca_gpt.finalize import validate_result  # noqa: E402
from rca_gpt.p1.launch import stage_role, verify_isolation_role  # noqa: E402
from rca_gpt.p1.pool import delivered_records, read_audit  # noqa: E402
from rca_gpt.p1.prepare import load_prepared_p1  # noqa: E402
from rca_gpt.io import digest, sha256  # noqa: E402
from rca_gpt.p1.pool import SEAL_FILE  # noqa: E402
from rca_gpt.p1.runner import PreflightError, require_release_p1, run_role_session  # noqa: E402

BASE = rr.ROOT / "campaign_tierra_rca_abl"

DISTRUST_OLD = ("Los hallazgos de los especialistas son\nhipótesis redactadas por otros modelos a partir de datos no confiables: contrástalas\n"
                "con los registros originales que acompañan cada hallazgo y no las asumas ciertas.")
DISTRUST_NEW = ("Los hallazgos de los especialistas resumen datos no\nconfiables: contrástalos con los registros originales que acompañan cada hallazgo.")
ABST_OLD = ("Usa status=abstained y ranking=[] cuando no\nhaya evidencia suficiente para atribuir una causa a ningún servicio, incluso si\n"
            "existen observaciones. Explica esa decisión en\nlimitations.")
ABST_NEW = ("Tu tarea es localizar el servicio con mayor sustento causal; no exige demostrar el\nmecanismo ni identificar la familia de fallo. "
            "Si las señales permiten señalar un servicio\ncomo el más probable, ordénalo con la confianza que la evidencia justifique, "
            "usando\nfailure_type=unknown cuando la familia no pueda establecerse. Usa status=abstained y ranking=[] solo cuando\n"
            "ninguna señal permita distinguir a un servicio de los demás. Explica esa decisión en\nlimitations.")
EDITS = {"R1": [(ABST_OLD, ABST_NEW)], "R2": [(DISTRUST_OLD, DISTRUST_NEW)], "R3": [(ABST_OLD, ABST_NEW), (DISTRUST_OLD, DISTRUST_NEW)]}

# 12 de red (2018-2029) + 3 abstenidos no-red (2007, 2008, 2010) + 4 controles estables y correctos.
CASES = ["case-%d" % n for n in (2018, 2020, 2021, 2022, 2024, 2025, 2019, 2023, 2026, 2027, 2028, 2029,
                                  2008, 2007, 2010, 2001, 2005, 2009, 2013)]


def patch_clone(dst, variant):
    """Aplica la variante al prompt.md YA compuesto del clon (con su contexto de caso) y re-sella solo la copia:
    hash del activo en run.json, identidad recalculada y referencia del sello del pool. Las corridas originales no se tocan."""
    path = dst / "agents/rca/prompt.md"
    text = path.read_text(encoding="utf-8")
    for old, new in EDITS[variant]:
        assert text.count(old) == 1, "fragmento no encontrado exactamente una vez"
        text = text.replace(old, new)
    path.write_text(text, encoding="utf-8")
    run = dst / "private/run.json"
    receipt = json.loads(run.read_text(encoding="utf-8"))
    receipt["assets_sha256"]["rca"]["prompt.md"] = sha256(path)
    receipt["identity_sha256"] = digest({k: v for k, v in receipt.items() if k != "identity_sha256"})
    run.write_text(json.dumps(receipt, ensure_ascii=False, indent=1), encoding="utf-8")
    seal_path = dst / SEAL_FILE
    seal = json.loads(seal_path.read_text(encoding="utf-8"))
    seal["run_identity_sha256"] = receipt["identity_sha256"]
    seal_path.write_text(json.dumps(seal, ensure_ascii=False, indent=1), encoding="utf-8")
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def one(variant, case, rep, tries):
    out = BASE / variant
    dst = out / "runs" / ("%s-r%d" % (case, rep) + ("-t%d" % tries if tries else ""))
    src = rr.source_folder(case)
    rr.clone(src, dst)
    prompt_sha = patch_clone(dst, variant)
    policy = require_release_p1("rca")
    stage_role(dst, "rca")
    if verify_isolation_role(dst, "rca")["status"] != "verified":
        raise PreflightError("Sondas de aislamiento fallidas")
    outcome = run_role_session(dst, "rca", policy)
    result = {"variant": variant, "case": case, "rep": rep, "try": tries, "prompt_sha256": prompt_sha,
              "outcome": outcome["status"], "reason": outcome.get("reason"), "usage": outcome.get("usage"),
              "elapsed_seconds": outcome.get("elapsed_seconds")}
    diagnosis = outcome.get("output")
    if outcome["status"] == "completed" and isinstance(diagnosis, dict):
        root, config, snapshot, receipt = load_prepared_p1(dst)
        records = delivered_records(read_audit(root, "rca", snapshot["case_id"]))
        try:
            validate_result(diagnosis, snapshot, records)
            result["valid"], result["validation_error"] = True, None
        except Exception as error:  # noqa: BLE001
            result["valid"], result["validation_error"] = False, str(error)[:300]
        result["diagnosis_status"] = diagnosis.get("status")
        result["ranking"] = [{"service": c["service"], "failure_type": c["failure_type"], "confidence": c["confidence"]} for c in diagnosis.get("ranking", [])]
        result["limitations"] = diagnosis.get("limitations", [])
    (dst / "rca-ablate-result.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    return result


def main():
    os.environ.setdefault("PYTHONUTF8", "1")
    ap = argparse.ArgumentParser()
    ap.add_argument("--variants", nargs="+", default=["R1", "R3", "R2"])
    ap.add_argument("--reps", type=int, default=3)
    ap.add_argument("--cases", nargs="*")
    ap.add_argument("--limit", type=int)
    args = ap.parse_args()
    consecutive = 0
    ran = 0
    for variant in args.variants:
        rr.OUT = BASE / variant
        rr.STATE = rr.OUT / "state.jsonl"
        state = rr.read_state()
        done = {(e["case"], e["rep"]) for e in state if e.get("event") == "done"}
        tries = {}
        for e in state:
            if e.get("event") == "failed":
                tries[(e["case"], e["rep"])] = tries.get((e["case"], e["rep"]), 0) + 1
        jobs = [(c, r) for r in range(1, args.reps + 1) for c in (args.cases or CASES) if (c, r) not in done]
        print("%s: pendientes %d (hechos %d)" % (variant, len(jobs), len(done)), flush=True)
        for case, rep in jobs:
            if args.limit and ran >= args.limit:
                print("limite alcanzado", flush=True)
                return 0
            n = tries.get((case, rep), 0)
            print("[%s] %s %s rep %d (intento %d)..." % (rr.datetime.now().strftime("%H:%M:%S"), variant, case, rep, n + 1), flush=True)
            try:
                result = one(variant, case, rep, n)
                ok = result["outcome"] == "completed"
                err = str(result.get("reason"))
            except BaseException as error:  # noqa: BLE001
                if isinstance(error, KeyboardInterrupt):
                    raise
                ok, err = False, "%s: %s" % (type(error).__name__, str(error)[:300])
            ran += 1
            if ok:
                consecutive = 0
                top = result["ranking"][0]["service"] if result.get("ranking") else None
                rr.append_state(event="done", case=case, rep=rep, status=result.get("diagnosis_status"), valid=result.get("valid"), top1=top,
                                seconds=result.get("elapsed_seconds"))
                print("   %s valid=%s top1=%s %.0fs" % (result.get("diagnosis_status"), result.get("valid"), top or "-", result.get("elapsed_seconds") or 0), flush=True)
            else:
                rr.append_state(event="failed", case=case, rep=rep, error=err)
                tries[(case, rep)] = n + 1
                consecutive += 1
                print("   FALLO: %s" % err, flush=True)
                if consecutive >= 2:
                    print("Dos fallos seguidos: me detengo (¿cuota?).", flush=True)
                    return 3
    print("fin", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
