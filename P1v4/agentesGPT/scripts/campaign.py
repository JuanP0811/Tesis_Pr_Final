"""Ejecutor de campaña B1/P1 sobre los 29 casos. Orquesta; no diagnostica ni consulta Ground Truth.

No vive en src/rca_gpt a propósito: B1 y P1 hashean esos módulos en cada preparación, y el ejecutor
no debe formar parte de la identidad de una corrida. Cada trabajo (método x caso) se ejecuta como
subproceso con los mismos comandos que las corridas de calibración.

Comandos (sin consumo de cuota salvo `run` y `retry`):
  verify-cases   comprueba los 29 casos y escribe campaign/cases.lock.json
  plan           fija el orden (semilla) y escribe campaign/plan.json (no se sobrescribe)
  status         estado de cada trabajo
  summary        tabla de resultados y tokens medidos (CSV con --csv)
  check-release  comprueba si las políticas B1/P1 habilitan la campaña (solo lectura)
  run            ejecuta trabajos pendientes, requiere --allow-model-request
  retry JOB      repite un fallo de infraestructura en carpeta nueva, requiere --allow-model-request

Reglas de la campaña (docs/DECISIONES_P1.md): una sola corrida por caso y método; un fallo de
infraestructura puede repetirse en carpeta nueva; un fallo de calidad nunca se repite; los casos P1
con rol forzado se marcan y se reportan aparte; sin presupuestos de tokens ni de llamadas.
"""

import argparse
from datetime import datetime, timezone
import functools
import hashlib
import json
import os
from pathlib import Path
import random
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
CAMPAIGN = ROOT / "campaign"
METHODS = ("b1", "p1")
ENTRYPOINT = {"b1": "bootstrap.py", "p1": "bootstrap_p1.py"}
RELEASE = {"b1": ROOT / "config/codex-release.json", "p1": ROOT / "config/codex-release-p1.json"}
# Fallos de rol forzado que son de calidad del modelo y no de infraestructura.
QUALITY_ROLE_REASONS = ("findings_invalid", "output_not_json")


def now():
    return datetime.now(timezone.utc).isoformat()


def sha256_file(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def sha256_json(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write_new_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as stream:
        stream.write(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n")


# --------------------------------------------------------------------------------------- configuración

def load_config(campaign=CAMPAIGN):
    config = read_json(campaign / "config.json")
    if len(config["cases"]) != len(set(config["cases"])):
        raise ValueError("Casos repetidos en la configuración")
    if tuple(config["methods"]) != METHODS:
        raise ValueError("Métodos esperados: " + ", ".join(METHODS))
    return config


def case_dir(config, name):
    return (ROOT / config["fixtures_dir"] / name).resolve()


def case_id_of(name):
    """Identificador opaco que ve el agente: el número del caso, sin el prefijo de carpeta."""
    digits = name.split("-")[-1]
    if not digits.isdigit() or len(digits) < 4:
        raise ValueError("Nombre de caso inesperado: " + name)
    return "case-" + digits


def verify_cases(config, *, deep=True):
    """Comprueba que cada caso existe y que su proyección autorizada es válida (sin modelo, sin GT)."""
    rows = {}
    for name in config["cases"]:
        directory = case_dir(config, name)
        src = str(ROOT / "src")
        if src not in sys.path:
            sys.path.insert(0, src)
        from rca_gpt.offline import source_manifest
        manifest = source_manifest(directory)
        if not manifest.is_file():
            raise ValueError("Falta manifest.json u offline_case.json en " + name)
        row = {"case_id": case_id_of(name), "source_manifest_sha256": sha256_file(manifest)}
        if deep:
            from rca_gpt.case import load_case_snapshot
            snapshot = load_case_snapshot(directory, case_id=row["case_id"])
            row.update(services=len(snapshot["services"]), snapshot_sha256=sha256_json(snapshot))
        rows[name] = row
    hashes = [row["source_manifest_sha256"] for row in rows.values()]
    if len(set(hashes)) != len(hashes):
        raise ValueError("Dos casos comparten manifiesto: revisar duplicados")
    return rows


# --------------------------------------------------------------------------------------- plan

def make_plan(cases, seed):
    """Orden aleatorio con semilla; B1 y P1 entrelazados caso a caso con orden de método aleatorio."""
    rng = random.Random(seed)
    order = list(cases)
    rng.shuffle(order)
    jobs = []
    for case in order:
        methods = list(METHODS)
        rng.shuffle(methods)
        for method in methods:
            jobs.append({"job": "%s/%s" % (method, case), "method": method, "case": case, "position": len(jobs) + 1})
    return jobs


def load_plan(campaign=CAMPAIGN):
    plan = read_json(campaign / "plan.json")
    if sha256_json({k: v for k, v in plan.items() if k != "plan_sha256"}) != plan["plan_sha256"]:
        raise ValueError("El plan fue alterado")
    return plan


# --------------------------------------------------------------------------------------- estado

class State:
    """Registro append-only en disco. El estado de un trabajo es lo último escrito sobre él."""

    def __init__(self, campaign=CAMPAIGN, name="state.jsonl"):
        self.path = campaign / name

    def events(self):
        if not self.path.exists():
            return []
        return [json.loads(line) for line in self.path.read_text(encoding="utf-8").splitlines() if line.strip()]

    def append(self, **event):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps({"time": now(), **event}, ensure_ascii=False, sort_keys=True) + "\n")

    def jobs(self):
        """job -> {"attempts": [ {attempt, folder, state, category, detail} ]}"""
        table = {}
        for event in self.events():
            attempts = table.setdefault(event["job"], [])
            if event["event"] == "started":
                attempts.append({"attempt": event["attempt"], "folder": event["folder"], "state": "started"})
            elif event["event"] == "finished":
                attempt = attempts[-1]
                attempt.update(state="finished", category=event["category"], detail=event.get("detail"))
        return table


def job_state(attempts):
    """pending | accepted | accepted_degraded | infra_failure | quality_failure | interrupted"""
    if not attempts:
        return "pending"
    last = attempts[-1]
    if last["state"] == "started":
        return "interrupted"
    return last["category"]


RETRYABLE = ("infra_failure", "interrupted", "accepted_degraded")


# --------------------------------------------------------------------------------------- clasificación

def classify_run(method, folder):
    """Clasifica por artefactos en disco, sin criterio sobre la calidad del diagnóstico.

    accepted          hay completed.json y, en P1, ningún rol forzado
    accepted_degraded P1 aceptado con un rol forzado por causa que no es de calidad (infraestructura)
    quality_failure   el modelo produjo salida pero el finalizador o el contrato la rechazó
    infra_failure     no se llegó a una salida del modelo (CLI, cuota, sellado, aislamiento, plazo)
    """
    folder = Path(folder)
    if not folder.exists():
        return "infra_failure", "la carpeta de la corrida no existe"
    completed = folder / "artifacts/completed.json"
    if method == "p1":
        phases_path = folder / "private/p1/phases.json"
        phases = read_json(phases_path) if phases_path.exists() else None
        if completed.exists():
            forced = (phases or {}).get("forced_roles") or []
            pool_path = folder / "private/p1/pool/pool.json"
            roles = read_json(pool_path)["roles"] if pool_path.exists() else {}
            reasons = {role: str((roles.get(role) or {}).get("reason") or "") for role in forced}
            infra = [role for role, reason in reasons.items() if not any(q in reason for q in QUALITY_ROLE_REASONS)]
            if infra:
                return "accepted_degraded", {"forced_roles": reasons}
            return "accepted", {"forced_roles": reasons}
        if phases is None:
            return "infra_failure", "P1 no llegó a escribir phases.json"
        if phases.get("status") == "aborted":
            return "infra_failure", phases.get("error")
        rca = next((p for p in phases.get("phases", []) if p.get("role") == "rca"), None)
        if rca is None:
            return "infra_failure", "no se ejecutó el rol rca"
        if rca.get("status") == "completed":
            return "quality_failure", "el finalizador rechazó la salida del rca"
        if "output_not_json" in str(rca.get("reason") or ""):
            return "quality_failure", rca.get("reason")
        return "infra_failure", rca.get("reason")
    if completed.exists():
        return "accepted", None
    launcher = folder / "private/launcher"
    if (launcher / "codex-result.json").exists() and (launcher / "diagnosis.raw.json").exists():
        return "quality_failure", "Codex entregó una salida y el finalizador la rechazó"
    failure = launcher / "failure.json"
    return "infra_failure", read_json(failure).get("error_type") if failure.exists() else "sin salida del modelo"


# --------------------------------------------------------------------------------------- ejecución

def python_executable():
    venv = ROOT / ".venv-native/Scripts/python.exe"
    return str(venv) if venv.exists() else sys.executable


def run_commands(method, case, case_id, folder, python, options=None):
    entry = str(ROOT / ENTRYPOINT[method])
    base = [python, "-B", entry]
    options = options or {}
    extra = []                                     # modelo y razonamiento solo si la campaña los fija
    if options.get("model"):
        extra += ["--model", options["model"]]
    if options.get("reasoning_effort"):
        extra += ["--reasoning-effort", options["reasoning_effort"]]
    steps = [base + ["prepare", str(case), "--out", str(folder), "--case-id", case_id] + extra]
    if method == "b1":
        steps += [base + ["stage-launch", str(folder)], base + ["verify-isolation", str(folder)]]
    steps.append(base + ["run", str(folder), "--allow-model-request"])
    return steps


def subprocess_runner(method, case, case_id, folder, options=None):
    """Ejecuta los pasos del método y devuelve el código de salida del primero que falle."""
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
    logs = Path(folder).parent / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    for index, command in enumerate(run_commands(method, case, case_id, folder, python_executable(), options)):
        with (logs / ("%s.%d.out" % (Path(folder).name, index))).open("w", encoding="utf-8") as out, \
                (logs / ("%s.%d.err" % (Path(folder).name, index))).open("w", encoding="utf-8") as err:
            code = subprocess.run(command, cwd=ROOT, stdout=out, stderr=err, env=env).returncode
        if code != 0:
            return code
    return 0


def stderr_tail(folder, limit=400):
    """Últimos caracteres de lo que dejó el CLI al fallar; ayuda a distinguir cuota agotada de otros fallos."""
    folder = Path(folder)
    candidates = list(folder.glob("private/**/codex.stderr.log")) + sorted((folder.parent / "logs").glob(folder.name + ".*.err"))
    for path in reversed(candidates):
        text = path.read_text(encoding="utf-8", errors="replace").strip()
        if text:
            return text[-limit:]
    return None


def control_dir(folder):
    """runs/<corrida> -> control/<corrida>, junto a runs/ en la misma carpeta de campaña."""
    folder = Path(folder)
    return folder.parent.parent / "control" / folder.name


def subprocess_control(folder, dst):
    """Lanza scripts/control_p040.py si la corrida hizo consultas aceptadas. None si no corresponde."""
    sys.path.insert(0, str(ROOT / "scripts"))
    from control_p040 import needs_control
    if not needs_control(folder):
        return None
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
    logs = Path(dst).parent / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    with (logs / (Path(dst).name + ".out")).open("w", encoding="utf-8") as out, \
            (logs / (Path(dst).name + ".err")).open("w", encoding="utf-8") as err:
        code = subprocess.run([python_executable(), "-B", str(ROOT / "scripts/control_p040.py"), str(folder), str(dst)],
                              cwd=ROOT, stdout=out, stderr=err, env=env).returncode
    return {"control_folder": str(dst), "control_exit_code": code}


def execute_job(config, state, job, *, runner=subprocess_runner, classify=classify_run, campaign=CAMPAIGN,
                on_finish=None, control_runner=subprocess_control):
    attempts = state.jobs().get(job["job"], [])
    attempt = len(attempts) + 1
    folder = campaign / "runs" / ("%s-%s-a%d" % (job["method"], job["case"], attempt))
    try:
        shown = str(folder.relative_to(ROOT))
    except ValueError:
        shown = str(folder)
    state.append(event="started", job=job["job"], attempt=attempt, folder=shown)
    code = runner(job["method"], case_dir(config, job["case"]), case_id_of(job["case"]), folder)
    category, detail = classify(job["method"], folder)
    if code != 0 and category in ("accepted", "accepted_degraded"):
        category, detail = "infra_failure", "el subproceso terminó con código %s" % code
    if category in ("infra_failure", "interrupted"):
        detail = {"reason": detail, "stderr_tail": stderr_tail(folder)}
    state.append(event="finished", job=job["job"], attempt=attempt, category=category, detail=detail, exit_code=code)
    if (config.get("control") and job["method"] == "p1" and category in ("accepted", "accepted_degraded")
            and control_runner is not None):
        # Condición de control de p1-0.4.0: no cambia la categoría del trabajo ni cuenta como fallo.
        outcome = control_runner(folder, control_dir(folder))
        if outcome is not None:
            state.append(event="control", job=job["job"], attempt=attempt, **outcome)
    if on_finish is not None:
        on_finish(job, attempt, folder, category, detail)
    return category


def check_release(lock, *, policies=RELEASE, methods=None, model=None):
    """Solo lectura: ¿habilitan las políticas la campaña para los 29 hashes? Devuelve la lista de bloqueos."""
    blockers = []
    hashes = {row["source_manifest_sha256"] for row in lock.values()}
    for method, path in policies.items():
        if methods and method not in methods:
            continue
        policy = read_json(path)
        if policy.get("model_execution_enabled") is not True:
            blockers.append("%s: model_execution_enabled no está activo" % method)
        if policy.get("campaign_enabled") is not True:
            blockers.append("%s: campaign_enabled no está activo" % method)
        if model and policy.get("allowed_model") != model:
            blockers.append("%s: la política autoriza %s y la campaña usa %s" % (method, policy.get("allowed_model"), model))
        allowed = set(policy.get("allowed_source_manifest_sha256s") or [])
        missing = len(hashes - allowed)
        if missing:
            blockers.append("%s: faltan %d hashes de caso en la lista autorizada" % (method, missing))
    return blockers


MAX_ATTEMPTS = 3            # tope de intentos por trabajo al reanudar con --retry-infra
MAX_CONSECUTIVE_INFRA = 2   # dos fallos de infraestructura seguidos: se detiene (cuota agotada o caída)


def pending_jobs(plan, state, only=None, retry_infra=False):
    table = state.jobs()
    for job in plan["jobs"]:
        if only and job["method"] != only:
            continue
        attempts = table.get(job["job"], [])
        current = job_state(attempts)
        if current == "pending" or (retry_infra and current in ("infra_failure", "interrupted")
                                    and len(attempts) < MAX_ATTEMPTS):
            yield job


def guard_run(config, campaign, methods=None):
    lock = read_json(campaign / "cases.lock.json")
    current = verify_cases(config, deep=False)
    for name, row in lock.items():
        if current[name]["source_manifest_sha256"] != row["source_manifest_sha256"]:
            raise ValueError("Cambió el manifiesto de " + name + " desde verify-cases")
    blockers = check_release(lock, methods=methods, model=config.get("model"))
    if blockers:
        raise ValueError("Campaña bloqueada por la política:\n  " + "\n  ".join(blockers))
    return lock


def run_campaign(config, *, campaign=CAMPAIGN, limit=None, only=None, runner=subprocess_runner,
                 classify=classify_run, release_guard=guard_run, state=None, retry_infra=False, on_finish=None):
    release_guard(config, campaign, [only] if only else None)
    plan = load_plan(campaign)
    state = state or State(campaign)
    done, infra_streak = [], 0
    for job in pending_jobs(plan, state, only, retry_infra):
        if limit is not None and len(done) >= limit:
            break
        category = execute_job(config, state, job, runner=runner, classify=classify, campaign=campaign,
                               on_finish=on_finish)
        done.append((job["job"], category))
        print("%s -> %s" % (job["job"], category), flush=True)
        infra_streak = infra_streak + 1 if category in ("infra_failure", "interrupted") else 0
        if infra_streak >= MAX_CONSECUTIVE_INFRA:
            print("Detenido: %d fallos de infraestructura seguidos (posible cuota agotada o caída). "
                  "Reanudar con run --retry-infra." % infra_streak, flush=True)
            break
    return done


def retry_job(config, name, *, campaign=CAMPAIGN, runner=subprocess_runner, classify=classify_run,
              release_guard=guard_run, state=None, on_finish=None, allow_quality=False):
    release_guard(config, campaign, [name.split("/")[0]])
    plan = load_plan(campaign)
    state = state or State(campaign)
    job = next((j for j in plan["jobs"] if j["job"] == name), None)
    if job is None:
        raise ValueError("Trabajo desconocido: " + name)
    current = job_state(state.jobs().get(name, []))
    # Excepción explícita (decisión del usuario, 2026-11-15): repetir un fallo de calidad. El intento previo
    # permanece en el historial; el estado del trabajo pasa a ser el del último intento.
    if current not in RETRYABLE and not (allow_quality and current == "quality_failure"):
        raise ValueError("Solo se repiten fallos de infraestructura o corridas interrumpidas; estado actual: " + current)
    return execute_job(config, state, job, runner=runner, classify=classify, campaign=campaign, on_finish=on_finish)


# --------------------------------------------------------------------------------------- informes

def run_metrics(method, folder):
    execution_path = Path(folder) / "artifacts/execution.json"
    if not execution_path.exists():
        return {}
    execution = read_json(execution_path)
    usage = execution.get("usage") or {}
    diagnosis = read_json(Path(folder) / "artifacts/diagnosis.json")
    ranking = diagnosis["ranking"]
    consultas = {}
    if method == "p1" and isinstance(execution.get("consultas"), dict):     # p1-0.4.0: rondas de consulta
        c = execution["consultas"]
        control = control_dir(folder) / "control.json"
        control_ranking = (read_json(control).get("ranking") or []) if control.exists() else []
        consultas = {"top1_por_ronda": c.get("top1_por_ronda"), "rondas_con_consultas": c.get("rondas_con_consultas"),
                     "veredictos": c.get("veredictos"), "rca_fallback": c.get("rca_fallback"),
                     "control_top1": control_ranking[0]["service"] if control_ranking else None}
    return {**consultas, "status": diagnosis["status"], "top1": ranking[0]["service"] if ranking else None,
            "top1_type": ranking[0]["failure_type"] if ranking else None,
            "ranking": [r["service"] for r in ranking],
            "input_tokens": usage.get("input_tokens"), "cached_input_tokens": usage.get("cached_input_tokens"),
            "output_tokens": usage.get("output_tokens"), "tool_calls": execution.get("tool_calls"),
            "seconds": execution.get("elapsed_seconds") or execution.get("wall_clock_seconds"),
            "forced_roles": list(execution.get("forced_roles") or []),
            "usage_complete": execution.get("usage_complete", True)}


def summary_rows(plan, state):
    table = state.jobs()
    rows = []
    for job in plan["jobs"]:
        attempts = table.get(job["job"], [])
        current = job_state(attempts)
        row = {"position": job["position"], "job": job["job"], "state": current, "attempts": len(attempts)}
        if attempts and current in ("accepted", "accepted_degraded"):
            row.update(run_metrics(job["method"], ROOT / attempts[-1]["folder"]))
        rows.append(row)
    return rows


def case_registry(results, state, plan, method):
    """Escribe, tras cada trabajo, el registro durable de los casos del método en la carpeta de resultados.

    Por caso: casos/<caso>/registro.json (todos los intentos) y, si fue aceptado, copia de los artefactos
    finales. En la raíz: resumen.json y resumen.csv, regenerados desde el estado en disco.
    """
    import csv
    import shutil
    results = Path(results)
    table = state.jobs()
    rows = [r for r in summary_rows(plan, state) if r["job"].startswith(method + "/")]
    for row in rows:
        attempts = table.get(row["job"], [])
        if not attempts:
            continue
        case = row["job"].split("/")[1]
        target = results / "casos" / case
        target.mkdir(parents=True, exist_ok=True)
        record = {"case": case, "case_id": case_id_of(case), "method": method, "state": row["state"],
                  "attempts": [dict(a) for a in attempts]}
        if row["state"] in ("accepted", "accepted_degraded"):
            record["result"] = {k: row.get(k) for k in FIELDS if k not in ("position", "job", "state", "attempts")}
            source = ROOT / attempts[-1]["folder"] / "artifacts"
            for name in ("diagnosis.json", "evidence-package.json", "execution.json", "completed.json",
                         "consultas.json"):
                if (source / name).exists():
                    shutil.copyfile(source / name, target / name)
            record["result"]["diagnosis"] = read_json(target / "diagnosis.json")
        (target / "registro.json").write_text(json.dumps(record, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                                              encoding="utf-8")
    (results / "resumen.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    with (results / "resumen.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(FIELDS)
        for row in rows:
            writer.writerow([json.dumps(row.get(f), ensure_ascii=False) if isinstance(row.get(f), (list, dict)) else row.get(f, "")
                             for f in FIELDS])


FIELDS = ("position", "job", "state", "attempts", "status", "top1", "top1_type", "ranking", "input_tokens",
          "cached_input_tokens", "output_tokens", "tool_calls", "seconds", "forced_roles", "usage_complete",
          "top1_por_ronda", "rondas_con_consultas", "veredictos", "rca_fallback", "control_top1")


# --------------------------------------------------------------------------------------- CLI

def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--campaign-dir", type=Path, default=CAMPAIGN,
                        help="carpeta con config.json, cases.lock.json, plan.json y runs/ (por defecto campaign/)")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("verify-cases", "plan", "status", "check-release"):
        commands.add_parser(name)
    summary = commands.add_parser("summary")
    summary.add_argument("--csv", action="store_true")
    run = commands.add_parser("run")
    run.add_argument("--allow-model-request", action="store_true")
    run.add_argument("--limit", type=int)
    run.add_argument("--only", choices=METHODS)
    run.add_argument("--retry-infra", action="store_true", help="reanuda también los fallos de infraestructura")
    run.add_argument("--results-dir", type=Path, help="carpeta de registros (estado y resultados por caso)")
    retry = commands.add_parser("retry")
    retry.add_argument("job")
    retry.add_argument("--allow-model-request", action="store_true")
    retry.add_argument("--results-dir", type=Path, help="carpeta de registros (estado y resultados por caso)")
    retry.add_argument("--allow-quality-retry", action="store_true",
                       help="excepción: repetir un fallo de calidad (requiere decisión explícita)")
    args = parser.parse_args(argv)
    campaign = args.campaign_dir.resolve()
    config = load_config(campaign)
    options = {"model": config.get("model"), "reasoning_effort": config.get("reasoning_effort")}
    runner = functools.partial(subprocess_runner, options=options)
    try:
        if args.command == "verify-cases":
            lock = verify_cases(config)
            write_new_json(campaign / "cases.lock.json", lock)
            print("%d casos verificados; escrito campaign/cases.lock.json" % len(lock))
        elif args.command == "plan":
            lock = read_json(campaign / "cases.lock.json")
            body = {"seed": config["seed"], "cases_lock_sha256": sha256_json(lock), "model": config["model"],
                    "created_at": now(), "jobs": make_plan(config["cases"], config["seed"])}
            body["plan_sha256"] = sha256_json({k: v for k, v in body.items() if k != "plan_sha256"})
            write_new_json(campaign / "plan.json", body)
            print("plan de %d trabajos escrito (semilla %s)" % (len(body["jobs"]), config["seed"]))
        elif args.command == "status":
            rows = summary_rows(load_plan(campaign), State(campaign))
            counts = {}
            for row in rows:
                counts[row["state"]] = counts.get(row["state"], 0) + 1
            for row in rows:
                print("%2d %-14s %s (intentos %d)" % (row["position"], row["job"], row["state"], row["attempts"]))
            print(counts)
        elif args.command == "summary":
            rows = summary_rows(load_plan(campaign), State(campaign))
            if args.csv:
                import csv
                writer = csv.writer(sys.stdout, lineterminator="\n")
                writer.writerow(FIELDS)
                for row in rows:
                    writer.writerow([json.dumps(row.get(f), ensure_ascii=False) if isinstance(row.get(f), (list, dict)) else row.get(f, "")
                                     for f in FIELDS])
            else:
                print(json.dumps(rows, ensure_ascii=False, indent=1))
        elif args.command == "check-release":
            blockers = check_release(read_json(campaign / "cases.lock.json"), model=config.get("model"))
            print("\n".join(blockers) if blockers else "Políticas habilitan la campaña")
            return 2 if blockers else 0
        elif args.command in ("run", "retry"):
            if not args.allow_model_request:
                raise ValueError("Este comando consume la suscripción: requiere --allow-model-request")
            if args.command == "run":
                state, hook = None, None
                if args.results_dir:
                    if not args.only:
                        raise ValueError("--results-dir requiere --only <método>")
                    results = args.results_dir.resolve()
                    results.mkdir(parents=True, exist_ok=True)
                    state = State(results, "estado.jsonl")
                    plan = load_plan(campaign)
                    hook = lambda *a: case_registry(results, state, plan, args.only)
                done = run_campaign(config, campaign=campaign, limit=args.limit, only=args.only, state=state,
                                    retry_infra=args.retry_infra, on_finish=hook, runner=runner)
                if hook:
                    hook()
                print("trabajos ejecutados en esta tanda: %d" % len(done))
            else:
                state, hook = None, None
                if args.results_dir:
                    method = args.job.split("/")[0]
                    results = args.results_dir.resolve()
                    results.mkdir(parents=True, exist_ok=True)
                    state = State(results, "estado.jsonl")
                    plan = load_plan(campaign)
                    hook = lambda *a: case_registry(results, state, plan, method)
                print(retry_job(config, args.job, campaign=campaign, runner=runner, state=state, on_finish=hook,
                                allow_quality=args.allow_quality_retry))
    except (ValueError, OSError, FileExistsError) as error:
        print("Error: " + str(error), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
