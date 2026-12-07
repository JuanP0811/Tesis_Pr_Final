"""Pruebas del ejecutor de campaña con corredor guionado: no se invoca Codex ni ningún modelo."""

import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("campaign_runner", ROOT / "scripts/campaign.py")
campaign = importlib.util.module_from_spec(spec)
spec.loader.exec_module(campaign)

CASES = ["case-2001", "case-2002", "case-2003"]
LOCK = {name: {"case_id": name, "source_manifest_sha256": "h" + name[-4:]} for name in CASES}
NO_GUARD = lambda *args: None


def write_run(folder, *, completed=True):
    (folder / "artifacts").mkdir(parents=True)
    if completed:
        (folder / "artifacts/completed.json").write_text("{}", encoding="utf-8")


@pytest.fixture
def env(tmp_path):
    config = {"fixtures_dir": "x", "model": "gpt-6-luna", "methods": ["b1", "p1"], "seed": 7, "cases": CASES}
    plan = {"seed": 7, "jobs": campaign.make_plan(CASES, 7)}
    plan["plan_sha256"] = campaign.sha256_json(plan)
    (tmp_path / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    (tmp_path / "cases.lock.json").write_text(json.dumps(LOCK), encoding="utf-8")
    return config, tmp_path, campaign.State(tmp_path)


def fake_classify(table):
    return lambda method, folder: table.get(Path(folder).name, ("accepted", None))


def test_plan_is_seeded_interleaved_and_complete():
    a = campaign.make_plan(CASES, 7)
    assert a == campaign.make_plan(CASES, 7)
    many = list("abcdefghij")
    assert campaign.make_plan(many, 1) != campaign.make_plan(many, 2)
    assert len(a) == 2 * len(CASES) and [j["position"] for j in a] == list(range(1, 7))
    for index in range(0, len(a), 2):  # cada caso aparece con los dos métodos, consecutivos
        assert a[index]["case"] == a[index + 1]["case"]
        assert {a[index]["method"], a[index + 1]["method"]} == {"b1", "p1"}
    assert sorted(j["job"] for j in a) == sorted("%s/%s" % (m, c) for m in ("b1", "p1") for c in CASES)


def test_case_ids_are_opaque_numbers():
    assert campaign.case_id_of("case-2019") == "case-2019"
    with pytest.raises(ValueError):
        campaign.case_id_of("case-x")


def test_tampered_plan_rejected(env):
    _, path, _ = env
    plan = json.loads((path / "plan.json").read_text(encoding="utf-8"))
    plan["seed"] = 8
    (path / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    with pytest.raises(ValueError, match="alterado"):
        campaign.load_plan(path)


def test_run_executes_each_job_once_and_resumes(env):
    config, path, state = env
    calls = []
    runner = lambda method, case, case_id, folder: calls.append((method, case_id, Path(folder).name)) or 0
    done = campaign.run_campaign(config, campaign=path, limit=4, runner=runner, classify=fake_classify({}),
                                 release_guard=NO_GUARD)
    assert len(done) == 4 and all(c == "accepted" for _, c in done)
    again = campaign.run_campaign(config, campaign=path, runner=runner, classify=fake_classify({}),
                                  release_guard=NO_GUARD)
    assert len(again) == 2 and len(calls) == 6          # reanuda: no repite lo hecho
    assert len({c[2] for c in calls}) == 6              # cada corrida en carpeta propia
    assert all(name.endswith("-a1") for _, _, name in calls)


def test_infra_failure_is_retryable_in_new_folder_but_quality_failure_is_not(env):
    config, path, state = env
    first, second = campaign.load_plan(path)["jobs"][:2]
    table = {"%s-%s-a1" % (first["method"], first["case"]): ("infra_failure", "cuota"),
             "%s-%s-a1" % (second["method"], second["case"]): ("quality_failure", "rechazo")}
    seen = []
    runner = lambda method, case, case_id, folder: seen.append(Path(folder).name) or 0
    campaign.run_campaign(config, campaign=path, limit=2, runner=runner, classify=fake_classify(table),
                          release_guard=NO_GUARD)
    assert campaign.retry_job(config, first["job"], campaign=path, runner=runner, classify=fake_classify({}),
                              release_guard=NO_GUARD) == "accepted"
    assert seen[-1].endswith("-a2")
    with pytest.raises(ValueError, match="estado actual: accepted"):
        campaign.retry_job(config, first["job"], campaign=path, runner=runner, release_guard=NO_GUARD)
    with pytest.raises(ValueError, match="quality_failure"):
        campaign.retry_job(config, second["job"], campaign=path, runner=runner, release_guard=NO_GUARD)
    # excepción explícita: con allow_quality se repite en carpeta nueva y se conserva el intento previo
    assert campaign.retry_job(config, second["job"], campaign=path, runner=runner, classify=fake_classify({}),
                              release_guard=NO_GUARD, allow_quality=True) == "accepted"
    assert seen[-1].endswith("-a2") and len(state.jobs()[second["job"]]) == 2


def test_interrupted_job_is_flagged_not_silently_rerun(env):
    config, path, state = env
    job = campaign.load_plan(path)["jobs"][0]
    state.append(event="started", job=job["job"], attempt=1, folder="campaign/runs/x")
    assert campaign.job_state(state.jobs()[job["job"]]) == "interrupted"
    done = campaign.run_campaign(config, campaign=path, runner=lambda *a: 0, classify=fake_classify({}),
                                 release_guard=NO_GUARD)
    assert job["job"] not in [name for name, _ in done]
    assert campaign.retry_job(config, job["job"], campaign=path, runner=lambda *a: 0,
                              classify=fake_classify({}), release_guard=NO_GUARD) == "accepted"


def test_nonzero_exit_never_counts_as_accepted(env):
    config, path, state = env
    done = campaign.run_campaign(config, campaign=path, limit=1, runner=lambda *a: 3, classify=fake_classify({}),
                                 release_guard=NO_GUARD)
    assert done[0][1] == "infra_failure"


def test_release_guard_blocks_without_campaign_policy(env, tmp_path, monkeypatch):
    config, path, _ = env
    monkeypatch.setattr(campaign, "verify_cases", lambda config, deep=True: LOCK)
    with pytest.raises(ValueError, match="bloqueada"):          # las políticas reales no habilitan la campaña
        campaign.guard_run(config, path)
    altered = {**LOCK, "case-2001": {**LOCK["case-2001"], "source_manifest_sha256": "otro"}}
    monkeypatch.setattr(campaign, "verify_cases", lambda config, deep=True: altered)
    with pytest.raises(ValueError, match="Cambió el manifiesto"):
        campaign.guard_run(config, path)
    policy = tmp_path / "policy.json"
    allowed = [r["source_manifest_sha256"] for r in LOCK.values()]
    policy.write_text(json.dumps({"model_execution_enabled": True, "campaign_enabled": True,
                                  "allowed_source_manifest_sha256s": allowed}))
    assert campaign.check_release(LOCK, policies={"b1": policy, "p1": policy}) == []
    policy.write_text(json.dumps({"model_execution_enabled": True, "campaign_enabled": True,
                                  "allowed_source_manifest_sha256s": allowed[:1]}))
    assert any("faltan 2" in b for b in campaign.check_release(LOCK, policies={"b1": policy}))
    policy.write_text(json.dumps({"model_execution_enabled": True, "campaign_enabled": False,
                                  "allowed_source_manifest_sha256s": allowed}))
    assert any("campaign_enabled" in b for b in campaign.check_release(LOCK, policies={"p1": policy}))


def test_run_requires_explicit_model_flag(capsys):
    assert campaign.main(["run"]) == 2
    assert "--allow-model-request" in capsys.readouterr().err


def test_classification_b1(tmp_path):
    assert campaign.classify_run("b1", tmp_path / "no")[0] == "infra_failure"
    ok = tmp_path / "ok"
    write_run(ok)
    assert campaign.classify_run("b1", ok) == ("accepted", None)
    rejected = tmp_path / "rejected"
    write_run(rejected, completed=False)
    (rejected / "private/launcher").mkdir(parents=True)
    for name in ("codex-result.json", "diagnosis.raw.json"):
        (rejected / "private/launcher" / name).write_text("{}", encoding="utf-8")
    assert campaign.classify_run("b1", rejected)[0] == "quality_failure"
    crashed = tmp_path / "crashed"
    write_run(crashed, completed=False)
    (crashed / "private/launcher").mkdir(parents=True)
    (crashed / "private/launcher/failure.json").write_text(json.dumps({"error_type": "ValueError"}))
    assert campaign.classify_run("b1", crashed) == ("infra_failure", "ValueError")


def p1_run(folder, *, completed, status="completed", forced=(), reasons=None, rca="completed"):
    write_run(folder, completed=completed)
    (folder / "private/p1/pool").mkdir(parents=True)
    (folder / "private/p1/phases.json").write_text(json.dumps({
        "status": status, "forced_roles": list(forced),
        "phases": [{"role": "rca", "status": rca, "reason": "x" if rca != "completed" else None}]}))
    (folder / "private/p1/pool/pool.json").write_text(json.dumps(
        {"roles": {r: {"reason": (reasons or {}).get(r)} for r in forced}}))


def test_classification_p1(tmp_path):
    clean = tmp_path / "clean"
    p1_run(clean, completed=True)
    assert campaign.classify_run("p1", clean)[0] == "accepted"
    quality = tmp_path / "quality"
    p1_run(quality, completed=True, forced=("logs",), reasons={"logs": "findings_invalid: texto largo"})
    assert campaign.classify_run("p1", quality)[0] == "accepted"          # forzado por calidad: se reporta, no se repite
    degraded = tmp_path / "degraded"
    p1_run(degraded, completed=True, forced=("logs",), reasons={"logs": "ValueError: Codex terminó con error"})
    kind, detail = campaign.classify_run("p1", degraded)
    assert kind == "accepted_degraded" and "logs" in detail["forced_roles"]
    aborted = tmp_path / "aborted"
    p1_run(aborted, completed=False, status="aborted")
    assert campaign.classify_run("p1", aborted)[0] == "infra_failure"
    rca_rejected = tmp_path / "rca_rejected"
    p1_run(rca_rejected, completed=False)
    assert campaign.classify_run("p1", rca_rejected)[0] == "quality_failure"
    rca_crash = tmp_path / "rca_crash"
    p1_run(rca_crash, completed=False, status="rca_failed", rca="failed")
    assert campaign.classify_run("p1", rca_crash)[0] == "infra_failure"


def test_run_commands_match_calibration_flow(tmp_path):
    b1 = campaign.run_commands("b1", Path("C"), "case-2001", tmp_path, "py")
    assert [c[3] for c in b1] == ["prepare", "stage-launch", "verify-isolation", "run"]
    assert b1[-1][-1] == "--allow-model-request"
    p1 = campaign.run_commands("p1", Path("C"), "case-2001", tmp_path, "py")
    assert [c[3] for c in p1] == ["prepare", "run"] and p1[0][2].endswith("bootstrap_p1.py")


def test_campaign_code_is_outside_hashed_modules():
    """B1 y P1 hashean src/rca_gpt/*.py y src/rca_gpt/p1/*.py; el ejecutor no debe entrar en esos conjuntos."""
    assert not (ROOT / "src/rca_gpt/campaign.py").exists()
    assert Path(campaign.__file__).resolve().parent == ROOT / "scripts"


def test_run_stops_after_two_consecutive_infra_failures_and_resumes_with_retry(env):
    config, path, state = env
    b1 = [j["job"] for j in campaign.load_plan(path)["jobs"] if j["method"] == "b1"]
    table = {}
    for name in b1[:2]:  # los dos primeros trabajos B1 fallan por infraestructura (cuota agotada)
        table["b1-%s-a1" % name.split("/")[1]] = ("infra_failure", "cuota")
    runner = lambda method, case, case_id, folder: 0
    done = campaign.run_campaign(config, campaign=path, only="b1", runner=runner, classify=fake_classify(table),
                                 release_guard=NO_GUARD)
    assert [c for _, c in done] == ["infra_failure", "infra_failure"]       # se detiene sin tocar el resto
    assert campaign.job_state(state.jobs()[b1[2]] if b1[2] in state.jobs() else []) == "pending"
    # sin --retry-infra no se repite nada; con él se reanuda desde el caso que quedó
    assert [n for n, _ in campaign.run_campaign(config, campaign=path, only="b1", runner=runner, classify=fake_classify({}),
                                                 release_guard=NO_GUARD, limit=1)] == [b1[2]]
    resumed = campaign.run_campaign(config, campaign=path, only="b1", runner=runner, classify=fake_classify({}),
                                    release_guard=NO_GUARD, retry_infra=True)
    assert [n for n, _ in resumed] == b1[:2]
    assert all(a[-1]["folder"].endswith("-a2") for n, a in state.jobs().items() if n in b1[:2])


def test_retry_infra_has_an_attempt_cap(env):
    config, path, state = env
    first = campaign.load_plan(path)["jobs"][0]
    fail = lambda method, folder: ("infra_failure", "x")
    for _ in range(5):
        campaign.run_campaign(config, campaign=path, only=first["method"], limit=1, runner=lambda *a: 0,
                              classify=fail, release_guard=NO_GUARD, retry_infra=True)
    assert len(state.jobs()[first["job"]]) == campaign.MAX_ATTEMPTS


def test_results_registry_is_written_per_case_and_survives_a_resume(env, tmp_path, monkeypatch):
    config, path, _ = env
    monkeypatch.setattr(campaign, "ROOT", tmp_path)
    results = tmp_path / "Res"
    state = campaign.State(results, "estado.jsonl")
    plan = campaign.load_plan(path)
    hook = lambda *a: campaign.case_registry(results, state, plan, "b1")

    def runner(method, case, case_id, folder):
        artifacts = Path(folder) / "artifacts"
        artifacts.mkdir(parents=True)
        (artifacts / "completed.json").write_text("{}")
        (artifacts / "diagnosis.json").write_text(json.dumps({"status": "diagnosed", "ranking": [
            {"service": "frontend", "failure_type": "unknown", "confidence": 0.5}]}))
        (artifacts / "execution.json").write_text(json.dumps({"usage": {"input_tokens": 10, "output_tokens": 2},
                                                              "tool_calls": 3, "elapsed_seconds": 1.5}))
        return 0

    runner_folder = lambda method, case, case_id, folder: runner(method, case, case_id, folder)
    campaign.run_campaign(config, campaign=path, only="b1", limit=1, runner=runner_folder, release_guard=NO_GUARD,
                          state=state, on_finish=hook)
    case = next(j["case"] for j in plan["jobs"] if j["method"] == "b1")
    record = json.loads((results / "casos" / case / "registro.json").read_text(encoding="utf-8"))
    assert record["state"] == "accepted" and record["result"]["top1"] == "frontend"
    assert record["result"]["input_tokens"] == 10 and (results / "casos" / case / "diagnosis.json").exists()
    assert (results / "resumen.csv").read_text(encoding="utf-8").count("\n") == len(CASES) + 1
    assert (results / "estado.jsonl").exists()


def test_prepare_receives_model_and_reasoning_only_when_the_campaign_sets_them():
    base = campaign.run_commands("p1", "x", "case-2001", "runs/p1", "py")[0]
    assert "--model" not in base and "--reasoning-effort" not in base          # Luna/valores por defecto: sin cambios
    fixed = campaign.run_commands("p1", "x", "case-2001", "runs/p1", "py",
                                  {"model": "gpt-6.1-terra", "reasoning_effort": "medium"})[0]
    assert fixed[-4:] == ["--model", "gpt-6.1-terra", "--reasoning-effort", "medium"]
    b1 = campaign.run_commands("b1", "x", "case-2001", "runs/b1", "py", {"model": "gpt-6.1-terra"})
    assert "--model" in b1[0] and b1[-1][-1] == "--allow-model-request"


def test_release_guard_rejects_a_policy_for_another_model(tmp_path):
    policy = tmp_path / "policy.json"
    policy.write_text(json.dumps({"model_execution_enabled": True, "campaign_enabled": True, "allowed_model": "gpt-6-luna",
                                  "allowed_source_manifest_sha256s": [r["source_manifest_sha256"] for r in LOCK.values()]}),
                      encoding="utf-8")
    assert campaign.check_release(LOCK, policies={"b1": policy}, model="gpt-6-luna") == []
    blockers = campaign.check_release(LOCK, policies={"b1": policy}, model="gpt-6.1-terra")
    assert any("gpt-6.1-terra" in b for b in blockers)


def test_control_runs_only_for_accepted_p1_when_enabled_and_never_changes_the_category(env):
    config, path, state = env
    seen = []
    control = lambda folder, dst: seen.append((Path(folder).name, Path(dst))) or {"control_exit_code": 1}
    table = {"p1-case-2002-a1": ("quality_failure", "x")}
    runner = lambda *a: 0
    done = campaign.run_campaign(config, campaign=path, runner=runner, classify=fake_classify(table),
                                 release_guard=NO_GUARD)
    assert seen == []                                   # sin "control" en la configuración, nunca se lanza
    config2 = {**config, "control": True}
    path2 = path / "c2"
    path2.mkdir()
    for name in ("plan.json", "cases.lock.json"):
        (path2 / name).write_bytes((path / name).read_bytes())
    state2 = campaign.State(path2)
    for job in campaign.load_plan(path2)["jobs"]:
        category = campaign.execute_job(config2, state2, job, runner=runner, classify=fake_classify(table),
                                        campaign=path2, control_runner=control)
        assert category == ("quality_failure" if job["job"] == "p1/case-2002" else "accepted")
    assert sorted(n for n, _ in seen) == ["p1-case-2001-a1", "p1-case-2003-a1"]
    assert all(dst.parent.name == "control" and dst.parent.parent == path2 for _, dst in seen)
    assert sum(e["event"] == "control" for e in state2.events()) == 2
    assert all(campaign.job_state(a) in ("accepted", "quality_failure") for a in state2.jobs().values())
    assert len(done) == 6


def test_run_metrics_reports_rounds_and_control_top1(tmp_path):
    run = tmp_path / "runs" / "p1-case-2001-a1"
    (run / "artifacts").mkdir(parents=True)
    consultas = {"top1_por_ronda": ["a", "b"], "rondas_con_consultas": 1, "veredictos": {"apoya_a": 1},
                 "rca_fallback": []}
    (run / "artifacts/execution.json").write_text(json.dumps({"usage": {"input_tokens": 5}, "consultas": consultas}),
                                                  encoding="utf-8")
    (run / "artifacts/diagnosis.json").write_text(json.dumps(
        {"status": "diagnosed", "ranking": [{"service": "b", "failure_type": "cpu"}]}), encoding="utf-8")
    assert campaign.run_metrics("p1", run)["control_top1"] is None
    control = tmp_path / "control" / "p1-case-2001-a1"
    control.mkdir(parents=True)
    (control / "control.json").write_text(json.dumps({"ranking": [{"service": "a"}]}), encoding="utf-8")
    metrics = campaign.run_metrics("p1", run)
    assert metrics["top1_por_ronda"] == ["a", "b"] and metrics["control_top1"] == "a" and metrics["top1"] == "b"
    assert "top1_por_ronda" not in campaign.run_metrics("b1", run)
