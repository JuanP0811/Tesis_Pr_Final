"""Recuperacion revisable de logs historicos sobre copias de casos existentes.

--dry-run solo lee y describe: no escribe ni consulta Loki. Las rutas por
defecto son las de la campaña; se pueden parametrizar para otra ubicacion.
No se modifica ningun archivo del origen. Un destino existente es un error.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import shutil
import sys

# Importa el paquete hermano sin instalarlo ni crear artefactos fuera del proyecto.
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "exportador"))
from rca_exporter.constants import EXPORTER_VERSION
from rca_exporter.exporter import _missing_summary
from rca_exporter.http import HttpGetter
from rca_exporter.loki import LokiCollector, iter_jsonl, log_missing_signals, log_volume
from rca_exporter.timeutil import Window, iso, parse_utc, to_ns
from rca_exporter.writer import dumps, jsonl_bytes, sha256


TOUCHED = ("logs.jsonl", "metrics.json", "missing_signals.json")


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def fingerprint(data):
    return {"sha256": sha256(data), "bytes": len(data)}


def verify_hashes(case_dir, manifest):
    """Verifica todos los archivos declarados; rechaza rutas fuera del caso."""
    result = {}
    for name, expected in manifest["files"].items():
        path = (case_dir / name).resolve()
        if not path.is_relative_to(case_dir.resolve()) or path == case_dir.resolve():
            raise ValueError("Ruta invalida en manifest.files")
        result[name] = path.is_file() and fingerprint(path.read_bytes()) == {
            "sha256": expected["sha256"], "bytes": expected["bytes"]}
    return result


def historical_selector(service, pods, namespace):
    """Selecciona nombres descubiertos, con pertenencia completa al Deployment."""
    pattern = re.compile(re.escape(service) + r"-[a-z0-9]+-[a-z0-9]{5}")
    names = sorted({name for name in pods if pattern.fullmatch(name)})
    # Kubernetes DNS labels: escapar solo metacaracteres RE2, no escapes Python
    # como \- que no son portables a RE2. LogQL ancla los label matchers.
    def exact_alternation(values):
        return "(" + "|".join(re.sub(r'([.\\+*?\[\]^$(){}|])', r'\\\1', v) for v in values) + ")"
    # Un candidato legitimamente silencioso no tiene pods descubiertos.
    pod_match = exact_alternation(names) if names else "^$"
    return "{namespace=" + json.dumps(namespace) + ', container="server", pod=~' + json.dumps(pod_match) + "}"


def broad_selector(namespace):
    return "{namespace=" + json.dumps(namespace) + ', container="server"}'


def window_rows(collector, query, window):
    """Lectura completa sin el tope por servicio ni limpieza de texto.

    Conserva la identidad cruda usada por el exportador para deduplicar:
    timestamp + todas las etiquetas + linea. Solo comparte transporte/paginacion
    entre descubrimiento y auditoria, nunca asignacion ni selectores por servicio.
    """
    cursor, end = to_ns(window.start), to_ns(window.end) + 1
    seen, boundary = set(), set()
    while True:
        limit = collector.page_size + len(boundary)
        page, _ = collector._page(query, cursor, end, limit)
        new = []
        for ts, labels, line in page:
            if not to_ns(window.start) <= ts < end:
                raise ValueError("Loki devolvio una linea fuera de ventana")
            key = (ts, tuple(sorted(labels.items())), line)
            if key not in seen:
                seen.add(key)
                new.append(key)
                yield ts, labels, line
        if len(page) < limit:
            return
        if not new:
            raise ValueError("Pagina amplia llena sin avance")
        cursor = page[-1][0]
        boundary = {key for key in seen if key[0] == cursor}


def discover_pods(collector, window, namespace):
    return {labels["pod"] for _, labels, _ in
            window_rows(collector, broad_selector(namespace), window) if labels.get("pod")}


def validate_log_counts(collector, window, namespace, candidates, logs_path):
    """Auditoria independiente del selector y de los stats de recuperacion."""
    expected = {svc: {"PRE": 0, "POST": 0} for svc in candidates}
    for ts, labels, _ in window_rows(collector, broad_selector(namespace), window):
        pod = labels.get("pod", "")
        for svc in candidates:
            # No llamar historical_selector ni reutilizar sus pods descubiertos.
            if re.fullmatch(r"^" + re.escape(svc) + r"-[a-z0-9]+-[a-z0-9]{5}$", pod):
                phase = "PRE" if ts < to_ns(window.t_inject) else "POST"
                expected[svc][phase] += 1
    actual = {svc: {"PRE": 0, "POST": 0} for svc in candidates}
    with logs_path.open(encoding="utf-8") as stream:
        for line in stream:
            entry = json.loads(line)
            actual[entry["service"]][entry["phase"]] += 1
    for svc in candidates:
        for phase in ("PRE", "POST"):
            if actual[svc][phase] != expected[svc][phase]:
                raise ValueError(f"Conteo Loki independiente distinto: {svc} {phase}: "
                                 f"export={actual[svc][phase]}, Loki={expected[svc][phase]}")


def plan_case(source, destination, namespace=None):
    if destination.exists():
        raise FileExistsError(f"Destino ya existe: {destination}")
    if source.resolve() == destination.resolve() or source.resolve() in destination.resolve().parents:
        raise ValueError("Destino dentro del origen")
    manifest = read_json(source / "manifest.json")
    if manifest["case_id"] != source.name:
        raise ValueError("case_id no coincide con directorio")
    metrics = read_json(source / "metrics.json")
    candidates = manifest.get("parameters", {}).get("candidates_effective")
    if candidates is None:
        candidates = list(metrics["log_volume"])
    if not candidates or len(candidates) != len(set(candidates)):
        raise ValueError("Lista de candidatos vacia o duplicada")
    excluded = set(manifest.get("parameters", {}).get("always_excluded", []))
    if excluded.intersection(candidates):
        raise ValueError("Candidatos contradicen always_excluded")
    times = manifest["times"]
    start, inject, end = [parse_utc(times[k]) for k in ("start", "t_inject", "end")]
    if not start < inject < end:
        raise ValueError("Ventana invalida")
    # Timedelta admite fracciones; no redondear ni recalcular desde duraciones
    # declaradas si start/end exactos difieren de ellas.
    window = Window(inject, (inject - start).total_seconds(), (end - inject).total_seconds())
    state = read_json(source / "k8s_state.json")
    namespace = namespace or manifest.get("parameters", {}).get("namespace") or state.get("namespace", "online-boutique")
    # Vista previa offline para dry-run; recover_case la reemplaza desde Loki.
    selectors = {svc: historical_selector(svc, [p["pod"] for p in state["pods"] if p.get("pod")], namespace)
                 for svc in candidates}
    checks = verify_hashes(source, manifest)
    if not checks or not all(checks.values()):
        raise ValueError(f"Hashes de origen invalidos: {source.name}")
    for name in TOUCHED:
        if name not in manifest["files"]:
            raise ValueError("Archivo requerido ausente del manifiesto")
    return {"source": source, "destination": destination, "manifest": manifest,
            "metrics": metrics, "window": window, "selectors": selectors, "namespace": namespace}


def recover_case(plan, http, dry_run=False, emit=print, now_fn=lambda: datetime.now(timezone.utc)):
    """Unidad testeable con HTTP inyectado; no se usa HTTP en dry-run."""
    source, destination = plan["source"], plan["destination"]
    # Revalidar para no sobreescribir tampoco si aparecio tras planificar.
    if destination.exists():
        raise FileExistsError(f"Destino ya existe: {destination}")
    case_id = plan["manifest"]["case_id"]
    if dry_run:
        emit(json.dumps({"case_id": case_id, "dry_run": True, "destino": str(destination),
                         "ventana": plan["window"].as_dict(), "selectores": plan["selectors"],
                         "archivos_a_actualizar": [*TOUCHED, "manifest.json"]}, ensure_ascii=False))
        return None
    if EXPORTER_VERSION != "0.3.1":
        raise ValueError("Esta recuperacion requiere exportador 0.3.1")
    # copytree crea el destino de forma exclusiva. Ante error posterior queda
    # una copia parcial para revision; otra ejecucion la rechazara, nunca la borra.
    shutil.copytree(source, destination)
    manifest = read_json(destination / "manifest.json")
    metrics = read_json(destination / "metrics.json")
    missing = read_json(destination / "missing_signals.json")
    previous = {name: fingerprint((destination / name).read_bytes())
                for name in (*TOUCHED, "manifest.json")}
    parameters = manifest["parameters"]
    collector = LokiCollector(http, plan["loki_url"], plan["namespace"],
                              parameters.get("loki_page_size", 1000),
                              parameters.get("loki_max_lines_per_service", 20000),
                              parameters.get("loki_max_line_bytes", 8192))
    all_logs, stats = [], {}
    candidates = set(plan["selectors"])
    discovered = discover_pods(collector, plan["window"], plan["namespace"])
    plan["selectors"] = {svc: historical_selector(svc, discovered, plan["namespace"])
                         for svc in plan["selectors"]}
    # Sustituye solo diagnosticos Loki/logs de los candidatos recuperados.
    missing["missing"] = [m for m in missing["missing"] if not (
        m.get("source") == "loki" and m.get("signal") == "logs" and m.get("service") in candidates)]
    for svc, query in plan["selectors"].items():
        entries, st = collector.collect_selector(query, plan["window"], svc)
        all_logs.extend(entries)
        stats[svc] = st
        metrics.setdefault("log_volume", {})[svc] = log_volume(st)
        manifest.setdefault("truncation", {}).setdefault("loki", {})[svc] = {
            k: st[k] for k in ("lines", "truncated", "lines_cut_to_max_bytes")}
        missing["missing"].extend(log_missing_signals(svc, st))
    missing["summary"] = _missing_summary(missing["missing"])
    manifest["any_truncated"] = any(v.get("truncated", False)
                                    for group in manifest["truncation"].values() for v in group.values())
    payloads = {"logs.jsonl": jsonl_bytes(iter_jsonl(all_logs)), "metrics.json": dumps(metrics),
                "missing_signals.json": dumps(missing)}
    hashes = {}
    for name, payload in payloads.items():
        (destination / name).write_bytes(payload)
        current = fingerprint(payload)
        manifest["files"][name] = current
        hashes[name] = {"anterior": previous[name], "nuevo": current, "alcance": "archivo_completo"}
    # Un hash literal del manifiesto dentro de si mismo seria autorreferencial.
    # Se guarda el hash nuevo del manifiesto SIN logs_recuperados; el anterior
    # si es del archivo completo original. El alcance queda explicito.
    manifest.pop("logs_recuperados", None)
    hashes["manifest.json"] = {"anterior": previous["manifest.json"],
                               "nuevo": fingerprint(dumps(manifest)),
                               "alcance_anterior": "archivo_completo",
                               "alcance_nuevo": "dumps(manifest sin logs_recuperados)"}
    manifest["logs_recuperados"] = {"fecha": iso(now_fn()), "selectores": plan["selectors"],
                                    "exporter_version": EXPORTER_VERSION, "hashes": hashes}
    (destination / "manifest.json").write_bytes(dumps(manifest))
    # Releer el manifiesto y archivos realmente escritos, no solo los buffers.
    checks = verify_hashes(destination, read_json(destination / "manifest.json"))
    validate_log_counts(collector, plan["window"], plan["namespace"], candidates,
                        destination / "logs.jsonl")
    summary = {"case_id": case_id, "servicios": {
        svc: {"PRE": st["pre_lines"], "POST": st["post_lines"], "sin_streams": st["missing"],
              "truncated": st["truncated"], "lines_cut_to_max_bytes": st["lines_cut_to_max_bytes"]}
        for svc, st in stats.items()}, "hashes": checks, "todos_hashes_ok": all(checks.values())}
    emit(json.dumps(summary, ensure_ascii=False))
    if not summary["todos_hashes_ok"]:
        raise ValueError(f"Validacion de hashes fallo: {case_id}")
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=Path(r"C:\rca_runs\export_propios_v2"))
    parser.add_argument("--destination", type=Path, default=Path(r"C:\rca_runs\export_propios_v3"))
    parser.add_argument("--loki-url", default="http://localhost:3100")
    parser.add_argument("--namespace", default=None)
    parser.add_argument("--expected-cases", type=int, default=29)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    try:
        source, destination = args.source.resolve(), args.destination.resolve()
        if source == destination or source in destination.parents or destination in source.parents:
            raise ValueError("Origen y destino deben ser arboles separados")
        cases = sorted(p for p in source.glob("case-20[0-9][0-9]") if p.is_dir())
        if args.expected_cases <= 0 or len(cases) != args.expected_cases:
            raise ValueError("Cantidad de casos distinta de --expected-cases")
        # Todos los destinos/hashes se validan antes de escribir; pods via Loki
        # se descubren durante la recuperacion (dry-run sigue siendo offline).
        plans = [plan_case(p, destination / p.name, args.namespace) for p in cases]
        http = None if args.dry_run else HttpGetter()
        for plan in plans:
            plan["loki_url"] = args.loki_url
            recover_case(plan, http, dry_run=args.dry_run)
    except FileExistsError as exc:
        print(f"ERROR: destino ya existe; no se sobrescribe: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        # No imprimir cuerpos HTTP ni contenido de archivos que pudieran
        # contener metadatos privados. Las rutas/candidatos del plan son neutros.
        print(f"ERROR {type(exc).__name__}: recuperacion detenida; revisar origen/destino y disponibilidad de Loki.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
