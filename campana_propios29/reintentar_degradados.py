"""Repite las corridas de P1 v4 degradadas (docs/ADENDA_PROPIOS29_DEGRADADOS.md) cuando termina el lanzador."""
import json, msvcrt, subprocess, sys, time, os
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import lanzar as L

repo = L.REPOS["p040"]
lock = open(HERE / "lanzador.lock", "a+")
while True:                                   # espera a que el lanzador principal suelte el candado
    try:
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        break
    except OSError:
        time.sleep(60)
last = [l for l in L.LOG.read_text(encoding="utf-8").splitlines() if l.strip()][-1]
if "FIN CAMPAÑA" not in last:
    L.say("REINTENTO DE DEGRADADOS cancelado: el lanzador no terminó limpio")
    sys.exit(3)
L.say("INICIO REINTENTO DE DEGRADADOS")
env = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8", "RCA_CODEX_EXE": str(repo["codex"])}
for rep in (1, 2):
    name = "campaign_p040_propios29_r%d" % rep
    folder = repo["root"] / name
    while True:
        table = L.jobs_state(folder)
        todo = [j for j, t in table.items() if t[-1]["state"] == "accepted_degraded" and len(t) < 3]
        if not todo:
            break
        job = sorted(todo)[0]
        until = L.blocked_until(repo["limit5h"])
        if until:
            L.sleep_until(until + 120, "cuota casi agotada (%s)" % L.quota_text())
        started = time.time()
        subprocess.run([str(repo["py"]), "-B", "scripts/campaign.py", "--campaign-dir", name, "retry", job,
                        "--allow-model-request"], cwd=repo["root"], env=env, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
        t = L.jobs_state(folder)[job]
        L.say("FIN %s %s -> %s (reintento, intento %d) %.0f min, cuota %s" % (
            name, job, t[-1]["state"], len(t), (time.time() - started) / 60, L.quota_text()))
        if t[-1]["state"] in ("infra_failure", "interrupted") and not L.hit_quota(repo, t[-1]):
            time.sleep(300)
L.say("FIN REINTENTO DE DEGRADADOS")
