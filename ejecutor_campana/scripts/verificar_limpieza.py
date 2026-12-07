"""Verificacion offline independiente: nunca usa limpieza como entrada al calculo.

CPU en cores, mem en bytes. El esquema exportado usa services[servicio].series
con cpu_usage_cores/memory_working_set_bytes y grupos con points [unix, valor].
PRE se recorta con window.start <= unix < window.t_inject. Tambien admite
services[servicio].PRE.cpu/mem o services[servicio].cpu/mem.PRE ya recortados.
La guarda aplica la regla preregistrada (PREREGISTRO_recampana_29_v2.md:112):
una metrica falla (c) solo si hay una racha de >= consecutive_required pasos
de 15s CONSECUTIVOS fuera de banda en CUALQUIER punto de todo el PRE (no solo
los ultimos N puntos) -- un punto aislado fuera de banda nunca falla por si
solo, evita falsos positivos. Ordenados por timestamp (listas sin tiempo:
orden dado). Esquemas desconocidos/muestras ausentes fallan cerrados.
p95/error_rate no forman parte de la guarda CPU/mem; no se inventan valores a
partir de resumenes.
"""
from __future__ import annotations

import argparse
import datetime as dt
import inspect
import json
from pathlib import Path
import sys

# Permite tambien la invocacion directa: python scripts/verificar_limpieza.py.
if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ejecutor.runner import SIGNAL_METRICS_BY_SERVICE
from ejecutor.signal_check import (band_from_baseline, in_band, wait_for_steady_state,
                                   max_consecutive_out_of_band, metric_values,
                                   SERIES_BY_METRIC)


# _signal del runner no sobreescribe este parametro: usa el default compartido.
DEFAULT_CONSECUTIVE_REQUIRED = inspect.signature(wait_for_steady_state).parameters["consecutive_required"].default


def timestamp(value):
    parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.utcoffset() != dt.timedelta(0):
        raise ValueError("timestamp debe ser UTC")
    return parsed


def recalculate(case_id, record, history, baseline, metrics, pre, tail,
                consecutive_required=DEFAULT_CONSECUTIVE_REQUIRED):
    if not isinstance(consecutive_required, int) or isinstance(consecutive_required, bool) or consecutive_required < 1:
        raise ValueError("consecutive_required debe ser un entero positivo")
    injection = timestamp(record["t_inject"])
    start = injection - dt.timedelta(seconds=pre)
    overlaps, separations, missing = [], [], []
    for other in history:
        if other is record or not other.get("t_inject"):
            continue
        other_inject = timestamp(other["t_inject"])
        # Solo intentos previos; futuras inyecciones se revisan en su propio PRE.
        if other_inject > injection:
            continue
        if not other.get("t_restaurado"):
            missing.append(other.get("case_id"))
            continue
        restored = timestamp(other["t_restaurado"])
        separations.append((injection - restored).total_seconds())
        overlap = (min(injection, restored + dt.timedelta(seconds=tail)) - max(start, other_inject)).total_seconds()
        overlaps.append(max(0, overlap))
    separation = min(separations) if separations else None
    temporal_ok = not missing and not any(overlaps) and (separation is None or separation >= pre + tail)
    outside = []
    rachas = {}
    if not baseline:
        outside.append("linea_base_ausente")
    for service, samples in baseline.items():
        for metric in SIGNAL_METRICS_BY_SERVICE.get(service, ("cpu", "mem")):
            try:
                band = band_from_baseline(samples[metric])
                values = metric_values(metrics, service, metric)
                if len(values) < consecutive_required:
                    raise ValueError("lecturas PRE insuficientes")
                # Regla preregistrada: falla solo con >= consecutive_required
                # pasos CONSECUTIVOS fuera de banda en todo el PRE, no con un
                # punto aislado (PREREGISTRO_recampana_29_v2.md:112).
                racha = max_consecutive_out_of_band(values, band, metric)
                rachas[f"{service}/{metric}"] = racha
                if racha >= consecutive_required:
                    outside.append(f"{service}/{metric}")
            except (KeyError, TypeError, ValueError, IndexError):
                outside.append(f"{service}/{metric}:sin_datos")
    return {"case_id": case_id, "a_temporal_ok": temporal_ok, "c_senal_ok": not outside,
            "separacion_s": separation, "solape_maximo_s": max(overlaps, default=0),
            "metricas_fuera_de_banda": outside, "restauraciones_ausentes": missing,
            "rachas_fuera_de_banda": rachas}


def verify(export_dir, truth_log, state_path, baseline_path, private_dir, pre=300, tail=120,
           consecutive_required=DEFAULT_CONSECUTIVE_REQUIRED, execution_log=None):
    history = [json.loads(line) for line in Path(truth_log).read_text(encoding="utf-8").splitlines() if line.strip()]
    state = json.loads(Path(state_path).read_text(encoding="utf-8")) if state_path else {}
    for record in history:
        if not record.get("t_restaurado"):
            candidate = state.get("last_restored", {}).get(record.get("service"), {})
            if candidate.get("case_id") == record.get("case_id"):
                record["t_restaurado"] = candidate.get("t_restaurado")
    # Un intento en state puede existir sin linea de verdad si hubo corte tras restaurar.
    for record in state.get("case_history", []):
        if not any(r.get("case_id") == record.get("case_id") and r.get("t_inject") == record.get("t_inject") for r in history):
            history.append(record)
    baseline = json.loads(Path(baseline_path).read_text(encoding="utf-8"))
    latest = {r["case_id"]: r for r in history if r.get("t_inject")}
    # Export sin verdad y excluidos sin inyeccion tambien deben figurar como error.
    case_ids = set(latest) | set(state.get("completed_case_ids", []))
    case_ids.update(path.parent.name for path in Path(export_dir).glob("*/manifest.json"))
    # El runner usa como referencia de separacion el maximo entre TODAS las
    # restauraciones conocidas Y los reinicios defensivos de higiene (p.ej.
    # currencyservice, ver ejecutor.runner._wait_separation). Sin esto, el
    # verificador subestima la cercania real del evento perturbador mas
    # reciente y calcula una separacion mayor (mas optimista) que el runner.
    # Se agregan DESPUES de fijar case_ids/latest para no inventar "casos" a
    # verificar a partir de estos pseudo-eventos.
    if execution_log:
        for line in Path(execution_log).read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            event = json.loads(line)
            if event.get("fase") != "higiene_reinicio" or not event.get("ready_at"):
                continue
            stamp = event["ready_at"]
            history.append({
                "case_id": f"higiene::{event.get('restarted_service')}::{stamp}",
                "t_inject": stamp, "t_restaurado": stamp,
                "service": event.get("restarted_service"),
            })
    rows = []
    for case_id in sorted(case_ids):
        errors = []
        try:
            metrics = json.loads((Path(export_dir) / case_id / "metrics.json").read_text(encoding="utf-8"))
            row = recalculate(case_id, latest[case_id], history, baseline, metrics, pre, tail,
                              consecutive_required=consecutive_required)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            row = {"case_id": case_id, "a_temporal_ok": False, "c_senal_ok": False,
                   "separacion_s": None, "solape_maximo_s": None, "metricas_fuera_de_banda": ["sin_datos"]}
            errors.append(f"datos insuficientes: {exc}")
        # Solo aqui se lee el bloque, DESPUES de recalcular.
        try:
            saved = json.loads((Path(private_dir) / case_id / "limpieza.json").read_text(encoding="utf-8"))
            for key, actual in (("a_temporal", row["a_temporal_ok"]), ("c_senal", row["c_senal_ok"])):
                if saved.get(key, {}).get("ok") != actual:
                    errors.append(f"discrepancia {key}")
            if row["separacion_s"] is not None and saved.get("a_temporal", {}).get("separacion_s") != row["separacion_s"]:
                errors.append("discrepancia separacion_s")
            if saved.get("a_temporal", {}).get("minimo_s") != pre + tail:
                errors.append("discrepancia minimo_s")
            saved_outside = sorted(saved.get("c_senal", {}).get("metricas_fuera_de_banda", []))
            if saved_outside != sorted(row["metricas_fuera_de_banda"]):
                errors.append("discrepancia metricas_fuera_de_banda")
            if saved.get("parametros", {}).get("pre_s") != pre or saved.get("parametros", {}).get("cola_s") != tail:
                errors.append("discrepancia parametros PRE/COLA")
            # (b) no es reconstruible a partir de metrics: requiere evidencia de verdad.
            record = latest.get(case_id, {})
            cluster_ok = (record.get("restore_result") == "ok" and record.get("contaminado") is False
                          and record.get("b_cluster_ok") is True)
            if saved.get("b_cluster", {}).get("ok") is not cluster_ok:
                errors.append("discrepancia b_cluster")
            base_ok = row["a_temporal_ok"] and cluster_ok and record.get("export_result") == "ok"
            if not base_ok:
                row["estado"] = "no_comprobado"
            elif not row["c_senal_ok"]:
                row["estado"] = "dudoso"
            else:
                row["estado"] = "limpio"
            if saved.get("estado") != row["estado"]:
                errors.append("discrepancia estado")
        except (OSError, ValueError) as exc:
            errors.append(f"bloque privado ausente/invalido: {exc}")
            row["estado"] = "no_comprobado"
        row["errores"] = errors
        rows.append(row)
    return {"criterio_version": "v2-intervalos", "casos": rows,
            "ok": bool(rows) and all(r["estado"] == "limpio" and not r["errores"] for r in rows)}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("export_dir")
    parser.add_argument("--truth-log", required=True)
    parser.add_argument("--state")
    parser.add_argument("--baseline", required=True)
    parser.add_argument("--private-dir", required=True, help="carpeta privada que contiene <case_id>/limpieza.json")
    parser.add_argument("--pre-seconds", type=int, default=300)
    parser.add_argument("--tail-seconds", type=int, default=120)
    parser.add_argument("--consecutive-required", type=int, default=DEFAULT_CONSECUTIVE_REQUIRED,
                        help="lecturas finales PRE dentro de banda (default: igual al runner, %(default)s)")
    parser.add_argument("--report-dir", help="default: carpeta del truth log (privada)")
    parser.add_argument("--execution-log",
                        help="registro.ejecucion.log: aporta los reinicios defensivos de higiene "
                             "(fase=higiene_reinicio) como referencia adicional de separacion, "
                             "igual que ejecutor.runner._wait_separation")
    args = parser.parse_args(argv)
    if args.consecutive_required < 1:
        parser.error("--consecutive-required debe ser positivo")
    report = verify(args.export_dir, args.truth_log, args.state, args.baseline, args.private_dir,
                    args.pre_seconds, args.tail_seconds, consecutive_required=args.consecutive_required,
                    execution_log=args.execution_log)
    out = Path(args.report_dir or Path(args.truth_log).parent)
    out.mkdir(parents=True, exist_ok=True)
    (out / "informe_limpieza_v2.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    lines = ["# Informe de limpieza v2", "", "| Caso | Estado | Separación s | Solape máximo s | Métricas fuera de banda | Errores |",
             "|---|---|---:|---:|---|---|"]
    for row in report["casos"]:
        lines.append(f"| {row['case_id']} | {row['estado']} | {row['separacion_s']} | {row['solape_maximo_s']} | {', '.join(row['metricas_fuera_de_banda'])} | {'; '.join(row['errores'])} |")
    (out / "informe_limpieza_v2.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
