"""CLI: las mutaciones requieren consentimiento explicito; preflight es lectura."""
from __future__ import annotations

import argparse
import datetime
import os
import sys

from ejecutor.baseline import TARGET_SERVICES, load_all_baselines
from ejecutor.plan import DEFAULT_PLAN_SPEC, generate_plan, load_plan, write_plan
from ejecutor.monitoring import DEFAULT_JAEGER_MEMORY_GUARD


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="ejecutor_campana")
    sub = p.add_subparsers(dest="subcommand", required=True)

    pp = sub.add_parser("plan", help="genera plan.json a partir de plan_spec.json y una semilla")
    pp.add_argument("--plan-spec", default=None, help="ruta a plan_spec.json (default: plan_spec incorporado)")
    pp.add_argument("--seed", type=int, required=True)
    pp.add_argument("--plan-out", required=True)
    pp.add_argument("--dev-run", action="store_true")
    pp.add_argument("--id-start", type=int, default=None)

    rp = sub.add_parser("run", help="ejecuta la campana")
    rp.add_argument("--plan", required=True)
    rp.add_argument("--resume", action="store_true")
    rp.add_argument("--confirm-real", action="store_true")
    rp.add_argument("--dev-run", action="store_true")
    rp.add_argument("--limit", type=int, default=None)
    rp.add_argument("--registro-privado", required=True)
    rp.add_argument("--output-dir", required=True)
    rp.add_argument("--topology-file", required=True)
    rp.add_argument("--estado-out", required=True)
    rp.add_argument("--pre-seconds", type=int, default=300)
    rp.add_argument("--post-seconds", type=int, default=300)
    rp.add_argument("--fault-duration-seconds", type=int, default=360)
    rp.add_argument("--export-delay-seconds", type=int, default=45)
    rp.add_argument("--settle-after-ready-seconds", type=int, default=120)
    rp.add_argument("--separation-margin-seconds", type=int, default=120)
    rp.add_argument("--same-service-cooldown-buffer-seconds", type=int, default=120)
    rp.add_argument("--signal-wait-max-seconds", type=int, default=600)
    rp.add_argument("--signal-step-seconds", type=float, default=15)
    rp.add_argument("--podnetworkchaos-wait-seconds", type=int, default=120,
                    help="presupuesto para vaciar reglas de red; sondeo cada 5s")
    rp.add_argument("--require-clean-window", action="store_true")
    rp.add_argument("--signal-baseline", help="obligatorio con --confirm-real: JSON privado cpu [cores] y mem [bytes] por servicio; currencyservice solo cpu")

    rs = sub.add_parser("restore", help="restaura el estado base, borra StressChaos/NetworkChaos inj-*")
    rs.add_argument("--confirm-real", action="store_true")
    pf = sub.add_parser("preflight", help="diagnostico SOLO LECTURA, sin plan")
    for parser in (rs, pf):
        for flag in ("registro-privado", "output-dir", "topology-file", "estado-out"):
            parser.add_argument("--" + flag, required=(parser is pf and flag != "estado-out"))
        parser.set_defaults(settle_after_ready_seconds=120)
    for parser in (rp, rs, pf):
        parser.add_argument("--campana-dir", default="campana")
        parser.add_argument("--exporter-dir", "--exportador-dir", dest="exporter_dir", default=None,
                            help="carpeta del exportador, obligatoria en real y preflight")
        parser.add_argument("--kubectl", default="kubectl")
        parser.add_argument("--prometheus-url", default="http://localhost:9090")
        parser.add_argument("--loki-url", default="http://localhost:3100")
        parser.add_argument("--jaeger-url", default="http://localhost:16686")
        parser.add_argument("--http-timeout", type=float, default=5)
        parser.add_argument("--jaeger-memory-guard", type=float, default=DEFAULT_JAEGER_MEMORY_GUARD)
        parser.add_argument("--jaeger-wait-seconds", type=int, default=600)
        parser.add_argument("--hygiene-wait-seconds", type=int, default=600)

    es = sub.add_parser("estado", help="compara el estado vivo con el base")
    es.add_argument("--campana-dir", default="campana")

    return p


def cmd_plan(args) -> int:
    plan_spec = DEFAULT_PLAN_SPEC
    if args.plan_spec:
        import json

        with open(args.plan_spec, "r", encoding="utf-8") as fh:
            plan_spec = json.load(fh)
    id_prefix = "case-dev" if args.dev_run else "case-"
    id_start = args.id_start if args.id_start is not None else (1001 if args.dev_run else 2001)
    entries = generate_plan(plan_spec, args.seed, id_prefix=id_prefix, id_start=id_start)
    write_plan(args.plan_out, entries, args.seed, plan_spec)
    print(f"plan escrito: {len(entries)} casos -> {args.plan_out}")
    return 0


def _dry_run_message(action: str, commands: list[str]) -> None:
    print(f"[dry-run] {action}: se requiere --confirm-real para tocar el cluster.")
    print("Comandos que se ejecutarian:")
    for c in commands:
        print(f"  {c}")


def cmd_run(args) -> int:
    if not args.confirm_real:
        _dry_run_message(
            "run",
            [
                "(higiene) kubectl get pods -n online-boutique -o json",
                "(por cada caso) kubectl apply/patch/set/rollout segun receta",
                "python -B -m rca_exporter ...",
            ],
        )
        return 2
    from ejecutor.runtime import build_campaign
    from ejecutor.plan import CRASHLOOP_VARS, validate_combo
    import re
    entries = load_plan(args.plan)
    ids = set()
    for entry in entries:
        validate_combo(entry.type, entry.service)
        if not re.fullmatch(r"case-[a-z0-9]{4,32}", entry.case_id) or entry.case_id in ids:
            raise ValueError("id de caso invalido o repetido")
        ids.add(entry.case_id)
        if entry.type == "crashloop" and entry.var not in CRASHLOOP_VARS[entry.service]:
            raise ValueError("variable fuera del plan permitido")
    if args.limit is not None and (not args.dev_run or args.limit < 1):
        raise ValueError("--limit positivo requiere --dev-run")
    if os.path.exists(args.estado_out) and not args.resume:
        raise ValueError("estado ya existe: use --resume o una ruta nueva")
    campaign = build_campaign(args)
    pending = [e for e in entries if not args.resume or e.case_id not in campaign.state.completed_case_ids]
    if args.limit is not None:
        pending = pending[:args.limit]
    outcomes = campaign.run_plan(pending, resume=args.resume)
    return 0 if all(o.export_result == "ok" and not o.excluded for o in outcomes) else 1


def cmd_restore(args) -> int:
    if not args.confirm_real:
        _dry_run_message(
            "restore",
            [
                "kubectl delete stresschaos inj-* -n online-boutique",
                "kubectl delete networkchaos inj-* -n online-boutique",
                "kubectl set resources deployment/currencyservice --limits=memory=<limits.memory del snapshot> --requests=memory=<requests.memory del snapshot>",
                "kubectl patch deployment ... RollingUpdate",
            ],
        )
        return 2
    from ejecutor.runtime import build_campaign, restore_campaign
    for name in ("registro_privado", "output_dir", "topology_file", "estado_out"):
        if not getattr(args, name):
            raise ValueError("restore real requiere --" + name.replace("_", "-"))
    campaign = build_campaign(args)
    restore_campaign(campaign, args.campana_dir)
    print("restauracion base comprobada")
    return 0


def cmd_estado(args) -> int:
    baselines = load_all_baselines(args.campana_dir)
    for svc in TARGET_SERVICES:
        b = baselines[svc]
        print(f"{svc}: limits.cpu={b.limits_cpu} limits.memory={b.limits_memory} requests.memory={b.requests_memory} strategy={b.strategy_type}")
    print("estado base cargado correctamente (sin cluster real disponible para comparar en vivo).")
    return 0


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.subcommand == "plan":
        return cmd_plan(args)
    try:
        if args.subcommand in ("run", "restore", "preflight"):
            for name in ("jaeger_wait_seconds", "hygiene_wait_seconds", "settle_after_ready_seconds",
                         "pre_seconds", "post_seconds", "fault_duration_seconds", "export_delay_seconds",
                         "separation_margin_seconds", "signal_wait_max_seconds", "same_service_cooldown_buffer_seconds"):
                if getattr(args, name, 0) < 0:
                    raise ValueError(name + " debe ser no negativo")
            if not 0 < args.jaeger_memory_guard <= 1 or args.http_timeout <= 0:
                raise ValueError("guarda debe estar en (0,1] y timeout debe ser positivo")
            if getattr(args, "signal_step_seconds", 15) <= 0:
                raise ValueError("signal_step_seconds debe ser positivo")
        if args.subcommand == "run":
            return cmd_run(args)
        if args.subcommand == "restore":
            return cmd_restore(args)
        if args.subcommand == "preflight":
            from ejecutor.preflight import run_preflight
            return run_preflight(args)
    except KeyboardInterrupt:
        print("interrumpido; estado conservado para reanudacion", file=sys.stderr)
        return 130
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    if args.subcommand == "estado":
        return cmd_estado(args)
    parser.error("subcomando desconocido")
    return 2


if __name__ == "__main__":
    sys.exit(main())
