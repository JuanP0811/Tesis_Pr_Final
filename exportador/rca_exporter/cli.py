"""CLI: python -m rca_exporter --help"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from typing import List, Optional

from .constants import DEFAULT_CANDIDATES, DEFAULT_KUBE_CONTEXT, DEFAULT_NAMESPACE
from .exporter import Config, PreflightError, run_export
from .http import HttpGetter
from .jaeger import JaegerApiError
from .kube import ReadOnlyKubectl
from .timeutil import parse_utc
from .topology import TopologyError
from .window_check import WindowCleanlinessUnknown


def _split(values: Optional[List[str]]) -> Optional[List[str]]:
    if values is None:
        return None
    out: List[str] = []
    for v in values:
        out += [x.strip() for x in v.split(",") if x.strip()]
    return out


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="rca_exporter",
        description="Exporta evidencia (metricas, logs, agregados de trazas, estado k8s) de una ventana "
                    "de incidente a una carpeta case-XXXX/. Solo lectura sobre el cluster.",
        epilog="Codigos de salida: 0 exportado; 2 parametros/topologia/E/S invalidos; "
               "3 limpieza desconocida sin permiso; 4 ventana no limpia con --require-clean-window "
               "(manifiesto escrito); 5 API Jaeger invalida; 6 preflight de endpoints fallido "
               "(antes usaba 4).")
    g = p.add_argument_group("caso")
    g.add_argument("--case-id", required=True, help="Identificador anonimo, p.ej. case-0001 (case-[a-z0-9]{4,32})")
    g.add_argument("--t-inject", required=True, help="Hora de inyeccion en UTC ISO-8601, p.ej. 2026-01-01T00:00:00Z")
    g.add_argument("--pre-seconds", type=int, default=720, help="Duracion de la ventana PRE (default 720)")
    g.add_argument("--post-seconds", type=int, default=720, help="Duracion de la ventana POST (default 720)")
    g.add_argument("--candidates", action="append", default=None,
                   help="Servicios candidatos separados por coma (repetible). Default: los 10 de la especificacion")
    g.add_argument("--topology-file", required=True, help="Ruta al archivo de topologia (lineas 'a -> b:puerto')")
    g.add_argument("--other-injections", action="append", default=None,
                    help="Horas UTC de OTRAS inyecciones de la campania (coma o repetible). Solo timestamps.")
    g.add_argument("--other-intervals", action="append", default=None,
                   help="Pares UTC Tinject/Trestaurado separados por coma (repetible); Tinject/ si desconocido. "
                        "Tiene prioridad sobre --other-injections, incluso como lista vacia.")
    g.add_argument("--window-margin-seconds", type=int, default=120,
                   help="Cola tras restauracion en v2 (default 120; >= 0)")
    g.add_argument("--assumed-fault-duration-seconds", type=int, default=360,
                   help="Duracion asumida sin restauracion (default 360; >= 0); se suman dos colas de margen")
    g.add_argument("--require-clean-window", action="store_true",
                   help="Exige ventana_limpia=true: escribe manifiesto y sale con codigo 4 si es false")
    g.add_argument("--allow-unknown-window-cleanliness", action="store_true",
                   help="Permite exportar sin otras horas ni intervalos (caso aislado); ventana_limpia queda false/no_comprobada")

    o = p.add_argument_group("salida")
    o.add_argument("--output-dir", default="runs", help="Carpeta donde se crea case-XXXX/ (default ./runs)")
    o.add_argument("--overwrite", action="store_true", help="Reemplaza case-XXXX/ si ya existe")
    o.add_argument("--dry-run", action="store_true",
                   help="Usa backends sinteticos: no toca red, Prometheus/Loki/Jaeger ni kubectl")

    e = p.add_argument_group("endpoints")
    e.add_argument("--prometheus-url", default="http://localhost:9090")
    e.add_argument("--loki-url", default="http://localhost:3100")
    e.add_argument("--jaeger-url", default="http://localhost:16686")
    e.add_argument("--namespace", default=DEFAULT_NAMESPACE)
    e.add_argument("--kube-context", default=DEFAULT_KUBE_CONTEXT, help="Contexto kubectl ('' = el actual)")
    e.add_argument("--kubectl", default="kubectl", help="Binario de kubectl")
    e.add_argument("--http-timeout", type=float, default=60.0)

    lim = p.add_argument_group("limites")
    lim.add_argument("--loki-page-size", type=int, default=1000)
    lim.add_argument("--loki-max-lines-per-service", type=int, default=20000)
    lim.add_argument("--loki-max-line-bytes", type=int, default=8192)
    lim.add_argument("--jaeger-chunk-seconds", type=int, default=30)
    lim.add_argument("--jaeger-limit-per-chunk", type=int, default=300)
    lim.add_argument("--jaeger-memory-guard", type=float, default=0.7,
                     help="No consultar Jaeger si memoria maxima reciente / limite supera este valor (0..1)")
    lim.add_argument("--prom-step-seconds", type=int, default=15)
    lim.add_argument("--prom-rate-window", default="1m")
    lim.add_argument("--events-ttl-seconds", type=int, default=3600,
                     help="TTL asumido de eventos en el API server (para avisar si pueden haberse purgado)")
    p.add_argument("-v", "--verbose", action="store_true")
    return p


def config_from_args(a: argparse.Namespace) -> Config:
    others = _split(a.other_injections)
    intervals = _split(a.other_intervals)
    parsed_intervals = None
    if intervals is not None:
        parsed_intervals = []
        for value in intervals:
            if value.count("/") != 1:
                raise ValueError("--other-intervals requiere Tinject/Trestaurado (o Tinject/)")
            injected, restored = value.split("/")
            parsed_intervals.append((parse_utc(injected), parse_utc(restored) if restored.strip() else None))
    return Config(
        case_id=a.case_id,
        t_inject=parse_utc(a.t_inject),
        pre_seconds=a.pre_seconds,
        post_seconds=a.post_seconds,
        candidates=_split(a.candidates) or list(DEFAULT_CANDIDATES),
        topology_file=a.topology_file,
        output_dir=a.output_dir,
        overwrite=a.overwrite,
        prometheus_url=a.prometheus_url,
        loki_url=a.loki_url,
        jaeger_url=a.jaeger_url,
        namespace=a.namespace,
        kube_context=a.kube_context or None,
        kubectl_binary=a.kubectl,
        other_injections=[parse_utc(x) for x in others] if others is not None else None,
        other_intervals=parsed_intervals,
        window_margin_seconds=a.window_margin_seconds,
        assumed_fault_duration_seconds=a.assumed_fault_duration_seconds,
        allow_unknown_window_cleanliness=a.allow_unknown_window_cleanliness,
        loki_page_size=a.loki_page_size,
        loki_max_lines_per_service=a.loki_max_lines_per_service,
        loki_max_line_bytes=a.loki_max_line_bytes,
        jaeger_chunk_seconds=a.jaeger_chunk_seconds,
        jaeger_limit_per_chunk=a.jaeger_limit_per_chunk,
        jaeger_memory_guard=a.jaeger_memory_guard,
        prom_step_seconds=a.prom_step_seconds,
        prom_rate_window=a.prom_rate_window,
        http_timeout=a.http_timeout,
        events_ttl_seconds=a.events_ttl_seconds,
        dry_run=a.dry_run,
    )


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s", stream=sys.stderr)
    try:
        cfg = config_from_args(args)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    extra = {}
    if cfg.dry_run:
        from datetime import timedelta

        from .synthetic import SyntheticHttp, SyntheticKubectlRunner
        http = SyntheticHttp(cfg.candidates)
        kubectl = ReadOnlyKubectl(cfg.kube_context, cfg.namespace, cfg.kubectl_binary,
                                  runner=SyntheticKubectlRunner(cfg.candidates, cfg.t_inject))
        # Reloj sintetico: 'ahora' = fin de ventana + 60 s (salida determinista).
        fake_now = cfg.t_inject + timedelta(seconds=cfg.post_seconds + 60)
        extra["now_fn"] = lambda: fake_now
    else:
        http = HttpGetter(timeout_s=cfg.http_timeout)
        kubectl = ReadOnlyKubectl(cfg.kube_context, cfg.namespace, cfg.kubectl_binary)
    try:
        manifest = run_export(cfg, http, kubectl, **extra)
    except WindowCleanlinessUnknown as exc:
        print(f"ERROR (ventana_limpia): {exc}", file=sys.stderr)
        return 3
    except PreflightError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 6
    except JaegerApiError as exc:
        print(f"ERROR (Jaeger API): {exc}", file=sys.stderr)
        return 5
    except (ValueError, TopologyError, FileExistsError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    summary = {
        "case": manifest["output_path"],
        "ventana_limpia": manifest["ventana_limpia"],
        "any_truncated": manifest["any_truncated"],
        "durations_s": manifest["durations_s"],
        "files": {k: v["bytes"] for k, v in manifest["files"].items()},
    }
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    if args.require_clean_window and not manifest["ventana_limpia"]:
        detail = manifest["ventana_limpia_detalle"]
        print(f"ERROR (ventana_limpia): --require-clean-window: {detail['estado']} "
              f"({detail['criterio_version']}); manifiesto escrito en {manifest['output_path']}. "
              f"{detail.get('motivo', detail.get('regla', ''))}", file=sys.stderr)
        return 4
    return 0
