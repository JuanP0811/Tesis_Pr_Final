"""Guarda CPU (cores) y mem (bytes). p95/error_rate pertenecen al exportador.

El reloj y sleep son inyectables; no se realiza HTTP aqui. Las bandas se indexan
[servicio][metrica]. La guarda por ventana busca rachas fuera de banda en todo
el PRE; el sondeo instantaneo se conserva para sus consumidores existentes.
"""
from __future__ import annotations

import datetime as dt
import json
import math
import time


SERIES_BY_METRIC = {"cpu": "cpu_usage_cores", "mem": "memory_working_set_bytes"}


def _timestamp(value):
    parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.utcoffset() != dt.timedelta(0):
        raise ValueError("timestamp debe ser UTC")
    return parsed


def metric_values(metrics, service, metric):
    node = metrics.get("services", metrics)[service]
    if "series" in node:
        window = metrics["window"]
        if not all(isinstance(window[key], str) for key in ("start", "t_inject")):
            raise ValueError("limites PRE invalidos")
        start = _timestamp(window["start"]).timestamp()
        injection = _timestamp(window["t_inject"]).timestamp()
        if start >= injection:
            raise ValueError("ventana PRE invalida")
        groups = node["series"][SERIES_BY_METRIC[metric]]
        if not isinstance(groups, list):
            raise ValueError("grupos de serie invalidos")
        # Igual que sum(...) del runner: un valor por instante, incluso si
        # coexisten grupos de pods viejos y nuevos durante una restauracion.
        by_instant = {}
        for group in groups:
            points = group["points"]
            if not isinstance(points, list):
                raise ValueError("points invalidos")
            for point in points:
                if not isinstance(point, list) or len(point) != 2:
                    raise ValueError("punto invalido")
                ts = float(point[0])
                if not math.isfinite(ts):
                    raise ValueError("timestamp no finito")
                if start <= ts < injection:
                    by_instant[ts] = by_instant.get(ts, 0.0) + float(point[1])
        values = [[ts, value] for ts, value in by_instant.items()]
    else:
        values = node["PRE"][metric] if "PRE" in node else node[metric]["PRE"]
    if isinstance(values, dict):
        values = values["values"]
    if not isinstance(values, list) or not values:
        raise ValueError("serie PRE ausente/vacia")
    if all(isinstance(v, list) and len(v) == 2 for v in values):
        if not all(math.isfinite(float(v[0])) for v in values):
            raise ValueError("timestamp no finito")
        values = sorted(values, key=lambda v: float(v[0]))
    return [float(v[1] if isinstance(v, list) else v) for v in values]


def signal_check_from_export(metrics_json_path: str, baseline: dict,
                             signal_metrics_by_service: dict,
                             consecutive_required: int = 3) -> dict:
    """Aplica §6j sobre todo el PRE exportado; lectura/esquema fallan cerrados."""
    if (not isinstance(consecutive_required, int) or isinstance(consecutive_required, bool)
            or consecutive_required < 1):
        raise ValueError("consecutive_required debe ser un entero positivo")
    try:
        with open(metrics_json_path, "r", encoding="utf-8") as fh:
            metrics = json.load(fh)
    except (OSError, ValueError):
        metrics = None
    outside, rachas = [], {}
    for service, metrics_for_service in signal_metrics_by_service.items():
        for metric in metrics_for_service:
            key = f"{service}/{metric}"
            try:
                if not isinstance(metrics, dict):
                    raise ValueError("export ausente/invalido")
                band = band_from_baseline(baseline[service][metric])
                values = metric_values(metrics, service, metric)
                if len(values) < consecutive_required:
                    raise ValueError("lecturas PRE insuficientes")
                racha = max_consecutive_out_of_band(values, band, metric)
                rachas[key] = racha
                if racha >= consecutive_required:
                    outside.append(key)
            except (KeyError, TypeError, ValueError, IndexError, OSError, AttributeError, OverflowError):
                outside.append(f"{key}:sin_datos")
    return {"ok": not outside, "metricas_fuera_de_banda": outside, "rachas": rachas}


def band_from_baseline(baseline_values: list[float], ampliacion=0.10) -> tuple[float, float]:
    values = sorted(float(v) for v in baseline_values)
    if not values or not all(math.isfinite(v) for v in values) or ampliacion < 0:
        raise ValueError("linea base vacia/no finita o ampliacion negativa")

    def percentile(p):
        position = (len(values) - 1) * p
        low = int(position)
        high = min(low + 1, len(values) - 1)
        return values[low] + (values[high] - values[low]) * (position - low)

    low, high = percentile(0.005), percentile(0.995)
    return low - abs(low) * ampliacion, high + abs(high) * ampliacion


def in_band(value, band, *, metric=None) -> bool:
    """Memoria finita solo exige techo; CPU/llamadas sin metrica, ambos lados."""
    return (isinstance(value, (float, int)) and math.isfinite(value)
            and value <= band[1] and (metric == "mem" or band[0] <= value))


def bands_from_baseline(baseline):
    return {svc: {metric: band_from_baseline(values[metric]) for metric in ("cpu", "mem")}
            for svc, values in baseline.items()}


def max_consecutive_out_of_band(values, band, metric):
    """Racha mas larga de puntos CONSECUTIVOS fuera de banda, en cualquier
    tramo de la serie (no solo al final). Un punto aislado fuera de banda
    nunca cuenta como racha >= 2."""
    best = current = 0
    for value in values:
        if in_band(value, band, metric=metric):
            current = 0
        else:
            current += 1
            best = max(best, current)
    return best


def wait_for_steady_window(range_query_fn, services, bands, pre_seconds,
                           max_seconds, *, step_seconds=15,
                           consecutive_required=3, recheck_wait_seconds=60,
                           sleep_fn=time.sleep, monotonic_fn=time.monotonic,
                           now_fn=time.time, metrics_by_service=None):
    """Busca rachas fuera de banda en toda la ventana PRE preregistrada.

    range_query_fn(service, metric, start, end, step) devuelve [(ts, valor), ...].
    Reconsulta la ventana desplazada hasta que no haya rachas de al menos
    consecutive_required puntos o se agote max_seconds (consultas y esperas).
    """
    if (max_seconds < 0 or step_seconds <= 0 or consecutive_required < 1
            or recheck_wait_seconds <= 0 or not services):
        raise ValueError("parametros invalidos")
    start_budget = monotonic_fn()
    while True:
        outside, readings, rachas = [], {}, {}
        now = now_fn()
        window_start = now - pre_seconds
        for service in services:
            readings[service] = {}
            for metric in (metrics_by_service or {}).get(service, ("cpu", "mem")):
                try:
                    points = range_query_fn(service, metric, window_start, now, step_seconds)
                    values = [v for _, v in sorted(points, key=lambda p: p[0])]
                    if not values:
                        raise ValueError("ventana de rango vacia")
                    band = bands[service][metric]
                    readings[service][metric] = values[-1]
                    racha = max_consecutive_out_of_band(values, band, metric)
                    rachas[f"{service}/{metric}"] = racha
                    if racha >= consecutive_required:
                        outside.append(f"{service}/{metric}")
                except (KeyError, TypeError, ValueError, RuntimeError, OSError):
                    outside.append(f"{service}/{metric}")
                    readings[service][metric] = None
        elapsed = monotonic_fn() - start_budget
        if not outside:
            return {"ok": True, "elapsed_s": elapsed, "fuera_de_banda": [],
                    "valores": readings, "rachas": rachas}
        if elapsed >= max_seconds:
            return {"ok": False, "elapsed_s": elapsed, "fuera_de_banda": outside,
                    "valores": readings, "rachas": rachas}
        sleep_fn(min(recheck_wait_seconds, max_seconds - elapsed))


def wait_for_steady_state(prometheus_query_fn, services: list[str], bands: dict,
                          max_seconds: int, step_seconds: int = 15,
                          consecutive_required: int = 3, *, sleep_fn=time.sleep,
                          monotonic_fn=time.monotonic,
                          metrics_by_service: dict[str, tuple[str, ...]] | None = None) -> dict:
    """Sondea cpu/mem; p95/error_rate se verifican en el exportador, no aqui.

    Datos ausentes/errores de consulta son fuera de banda, nunca ceros. El
    presupuesto incluye el tiempo de consulta; la ultima peticion puede agotarlo.
    metrics_by_service selecciona metricas; servicios sin entrada usan cpu y mem.
    Memoria usa solo el techo de su banda; CPU conserva los dos limites.
    """
    if max_seconds < 0 or step_seconds <= 0 or consecutive_required < 1 or not services:
        raise ValueError("presupuesto, paso, consecutivas o servicios invalidos")
    start = monotonic_fn()
    consecutive = 0
    while True:
        outside, readings = [], {}
        for service in services:
            readings[service] = {}
            for metric in (metrics_by_service or {}).get(service, ("cpu", "mem")):
                try:
                    value = prometheus_query_fn(service, metric)
                    band = bands[service][metric]
                    ok = in_band(value, band, metric=metric)
                    readings[service][metric] = value if isinstance(value, (int, float)) and math.isfinite(value) else None
                except (KeyError, TypeError, ValueError, RuntimeError, OSError):
                    ok = False
                    readings[service][metric] = None
                if not ok:
                    outside.append(f"{service}/{metric}")
        consecutive = 0 if outside else consecutive + 1
        elapsed = monotonic_fn() - start
        if consecutive >= consecutive_required or elapsed >= max_seconds:
            return {"ok": consecutive >= consecutive_required, "elapsed_s": elapsed,
                    "fuera_de_banda": outside, "valores": readings}
        sleep_fn(min(step_seconds, max_seconds - elapsed))
