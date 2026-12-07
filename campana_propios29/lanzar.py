"""Campaña en los 29 casos propios (docs/PREREGISTRO_PROPIOS29.md). CONSUME CUOTA.

Orden: p1-0.3.2 r1 y r2 (B1 + P1), después P1 v4 r1 y r2 (solo P1). Un trabajo a la vez. Espera cuando la cuota
está por agotarse o se agotó y reanuda el mismo trabajo. Reanudable: volver a ejecutarlo retoma donde quedó.
"""
import ctypes, glob, hashlib, json, msvcrt, os, re, subprocess, sys, time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
TESIS = HERE.parent
LOG = HERE / "progreso.log"
FROZEN = TESIS / "agentes_v2_luna/agentesGPT"
V4 = TESIS / "P1v4/agentesGPT"
REPOS = {
    "p032": dict(root=FROZEN, py=TESIS / "agentes/agentesGPT/.venv-native/Scripts/python.exe",
                 codex=TESIS / "codex-0.167.2/node_modules/@openai/codex-win32-x64/vendor/x86_64-pc-windows-msvc/bin/codex.exe",
                 seals=["CONGELAMIENTO_p1-0.3.2.json", "CONGELAMIENTO_p1-0.3.2-campana.json",
                        "CONGELAMIENTO_p1-0.3.2-propios29.json"], only=None, limit5h=92),
    "p040": dict(root=V4, py=V4 / ".venv-native/Scripts/python.exe",
                 codex=TESIS / "P1v4/tools/codex-0.167.2/x86_64-pc-windows-msvc/bin/codex.exe",
                 seals=["CONGELAMIENTO_p1-0.4.0.json", "CONGELAMIENTO_p1-0.4.0-campana.json",
                        "CONGELAMIENTO_p1-0.4.0-propios29.json"], only="p1", limit5h=90),
}
ORDER = [("p032", 1), ("p032", 2), ("p040", 1), ("p040", 2)]
QUOTA_TEXT = re.compile(r"usage limit|usageLimitExceeded|usage_limit_reached|429 Too Many Requests", re.I)
MAX_TRIES, MAX_STREAK = 3, 4


def say(text):
    line = "%s %s" % (datetime.now().astimezone().isoformat(timespec="seconds"), text)
    with LOG.open("a", encoding="utf-8") as stream:
        stream.write(line + "\n")


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify_seals(repo):
    merged = {}
    for name in repo["seals"]:
        merged.update(json.loads((repo["root"] / name).read_text(encoding="utf-8"))["files"])
    return [p for p, h in merged.items() if not (repo["root"] / p).is_file() or sha(repo["root"] / p) != h]


def rate_limits():
    """Última lectura de cuota registrada por cualquier sesión de Codex de este equipo."""
    files = sorted(glob.glob(os.path.expanduser("~/.codex/sessions/*/*/*/*.jsonl")), key=os.path.getmtime)[-8:]
    best = None
    for name in files:
        with open(name, encoding="utf-8", errors="replace") as stream:
            for line in stream:
                if '"rate_limits"' not in line:
                    continue
                try:
                    d = json.loads(line)
                    rl = d["payload"]["rate_limits"]
                except (ValueError, KeyError, TypeError):
                    continue
                if rl and rl.get("primary") and (best is None or d["timestamp"] > best[0]):
                    best = (d["timestamp"], rl)
    return best[1] if best else None


def blocked_until(limit5h):
    rl = rate_limits()
    if not rl:
        return None
    waits = [w["resets_at"] for key, top in (("primary", limit5h), ("secondary", 99))
             if (w := rl.get(key)) and w["used_percent"] >= top and w["resets_at"] > time.time()]
    return max(waits) if waits else None


def quota_text():
    rl = rate_limits() or {}
    return " ".join("%s %.0f%%" % (label, rl[key]["used_percent"])
                    for key, label in (("primary", "5h"), ("secondary", "semana")) if rl.get(key))


def sleep_until(epoch, why):
    say("ESPERA %s; reanuda %s" % (why, datetime.fromtimestamp(epoch).astimezone().isoformat(timespec="minutes")))
    while time.time() < epoch:
        time.sleep(min(300, max(1, epoch - time.time())))
    say("REANUDA")


def jobs_state(folder):
    table = {}
    path = folder / "state.jsonl"
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            e = json.loads(line)
            if e["event"] == "started":
                table.setdefault(e["job"], []).append({"folder": e["folder"], "state": "interrupted"})
            elif e["event"] == "finished":
                table[e["job"]][-1].update(state=e["category"], detail=e.get("detail"))
    return table


def hit_quota(repo, attempt):
    folder = repo["root"] / attempt["folder"].replace("\\", "/")
    paths = list(folder.glob("private/**/codex.stderr.log")) + list(folder.parent.glob("logs/%s.*.err" % folder.name))
    texts = [p.read_text(encoding="utf-8", errors="replace") for p in paths]
    for p in folder.glob("private/**/codex.events.jsonl"):
        texts += [l for l in p.read_text(encoding="utf-8", errors="replace").splitlines()
                  if '"type":"error"' in l.replace(" ", "") or "turn.failed" in l]
    return any(QUOTA_TEXT.search(t) for t in texts) or QUOTA_TEXT.search(str(attempt.get("detail"))) is not None


def run_folder(key, rep, memo):
    repo = REPOS[key]
    name = "campaign_%s_propios29_r%d" % (key, rep)
    folder = repo["root"] / name
    bad = verify_seals(repo)
    if bad:
        say("ALTO %s: el sello no verifica: %s" % (name, bad[:5]))
        sys.exit(2)
    plan = [j for j in json.loads((folder / "plan.json").read_text(encoding="utf-8"))["jobs"]
            if repo["only"] in (None, j["method"])]
    env = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8", "RCA_CODEX_EXE": str(repo["codex"])}
    say("INICIO CARPETA %s (%d trabajos)" % (name, len(plan)))
    streak = 0
    while True:
        table = jobs_state(folder)
        todo = None
        for job in plan:
            tries = table.get(job["job"], [])
            last = tries[-1] if tries else None
            quota = bool(last) and last["state"] in ("infra_failure", "interrupted", "accepted_degraded") and hit_quota(repo, last)
            if not tries or quota or (last["state"] in ("infra_failure", "interrupted")
                                      and memo.get(name + " " + job["job"], 0) < MAX_TRIES):
                todo, retry = job, bool(tries)
                break
        if todo is None:
            break
        until = blocked_until(repo["limit5h"])
        if until:
            sleep_until(until + 120, "cuota casi agotada (%s)" % quota_text())
        command = [str(repo["py"]), "-B", "scripts/campaign.py", "--campaign-dir", name]
        command += (["retry", todo["job"], "--allow-model-request"] if retry else
                    ["run", "--allow-model-request", "--limit", "1"] + (["--only", repo["only"]] if repo["only"] else []))
        before = len(table.get(todo["job"], []))
        started = time.time()
        result = subprocess.run(command, cwd=repo["root"], env=env, capture_output=True, text=True, encoding="utf-8",
                                errors="replace")
        after = jobs_state(folder).get(todo["job"], [])
        if len(after) == before:
            say("ALTO %s %s no se ejecutó (código %s): %s" % (name, todo["job"], result.returncode,
                                                              (result.stderr or result.stdout)[-400:].replace("\n", " ")))
            sys.exit(2)
        last = after[-1]
        done = sum(1 for j in plan if (t := jobs_state(folder).get(j["job"])) and t[-1]["state"] in
                   ("accepted", "accepted_degraded", "quality_failure"))
        say("FIN %s %s -> %s [%d/%d] %.0f min, cuota %s" % (name, todo["job"], last["state"], done, len(plan),
                                                            (time.time() - started) / 60, quota_text()))
        if last["state"] in ("infra_failure", "interrupted", "accepted_degraded") and hit_quota(repo, last):
            streak = 0
            sleep_until((blocked_until(1) if blocked_until(repo["limit5h"]) else time.time() + 1800) + 120,
                        "cuota agotada en %s" % todo["job"])
        elif last["state"] in ("infra_failure", "interrupted"):
            memo[name + " " + todo["job"]] = memo.get(name + " " + todo["job"], 0) + 1
            (HERE / "intentos.json").write_text(json.dumps(memo, indent=1), encoding="utf-8")
            streak += 1
            if streak >= MAX_STREAK:
                say("ALTO: %d fallos de infraestructura seguidos que no son de cuota" % streak)
                sys.exit(3)
            sleep_until(time.time() + 300 * streak, "tras fallo de infraestructura en %s" % todo["job"])
        else:
            streak = 0
    states = [t[-1]["state"] for j in plan if (t := jobs_state(folder).get(j["job"]))]
    counts = {s: states.count(s) for s in set(states)}
    if len(states) < len(plan) or {"infra_failure", "interrupted"} & set(counts):
        say("ALTO %s incompleta: %s" % (name, counts))
        sys.exit(3)
    say("FIN CARPETA %s %s" % (name, counts))


def main():
    lock = open(HERE / "lanzador.lock", "a+")
    try:
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        sys.exit("Ya hay un lanzador en ejecución")
    ctypes.windll.kernel32.SetThreadExecutionState(0x80000001)  # sin suspensión mientras corre este proceso
    memo = json.loads((HERE / "intentos.json").read_text()) if (HERE / "intentos.json").exists() else {}
    say("INICIO CAMPAÑA pid=%d cuota %s" % (os.getpid(), quota_text()))
    try:
        for key, rep in ORDER:
            run_folder(key, rep, memo)
    except SystemExit:
        raise
    except BaseException as error:
        say("ALTO lanzador: %r" % error)
        raise
    say("FIN CAMPAÑA")


if __name__ == "__main__":
    main()
