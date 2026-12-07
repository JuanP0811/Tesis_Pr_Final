"""Calculo versionado de `ventana_limpia`: instantes v1 e intervalos v2.

Solo recibe timestamps (sin tipo de fallo ni servicio). Regla v1: una ventana es
limpia si, para toda otra inyeccion t_o, |t_inject - t_o| > PRE + POST del caso
evaluado. Con PRE/POST iguales en la campania esto equivale a que las ventanas
[t - PRE, t + POST] no se solapen.

La regla v2 usa intervalos de falla ajenos con cola de recuperacion; ver
evaluate_intervals. Las dos reglas se conservan para compatibilidad.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Iterable, Optional, Tuple

from .timeutil import Window, iso


class WindowCleanlinessUnknown(RuntimeError):
    pass


def evaluate(window: Window, others: Optional[Iterable[datetime]], allow_unknown: bool) -> dict:
    if others is None:
        if not allow_unknown:
            raise WindowCleanlinessUnknown(
                "No se puede comprobar 'ventana_limpia' sin la lista de horas de las otras "
                "inyecciones de la campania. Pase --other-injections T1,T2,... (solo timestamps UTC) "
                "o --other-intervals T1/T2,...; si es un caso aislado, "
                "--allow-unknown-window-cleanliness."
            )
        return {
            "criterio_version": "v1-instantes",
            # Booleano conservador: 'true' exige comprobacion positiva.
            "ventana_limpia": False,
            "estado": "no_comprobada",
            "motivo": "No se pasaron --other-injections; se uso --allow-unknown-window-cleanliness. "
                      "false significa 'no comprobada', no necesariamente 'solapada'.",
            "otras_inyecciones": [],
        }

    required = window.pre_seconds + window.post_seconds
    t0 = window.t_inject
    details = []
    clean = True
    for other in sorted(set(others)):
        delta = (other - t0).total_seconds()
        if delta == 0:
            details.append({"t_inject": iso(other), "delta_s": 0.0, "ignorada": True,
                            "motivo": "coincide con el t_inject del propio caso"})
            continue
        ok = abs(delta) > required
        clean = clean and ok
        details.append({
            "t_inject": iso(other),
            "delta_s": delta,
            "separacion_minima_s": required,
            "solapa": not ok,
        })
    return {
        "criterio_version": "v1-instantes",
        "ventana_limpia": clean,
        "estado": "limpia" if clean else "solapada",
        "regla": "|t_inject - t_otro| > pre_seconds + post_seconds (del caso evaluado)",
        "separacion_minima_s": required,
        "otras_inyecciones": details,
    }


def evaluate_intervals(window: Window,
                       other_intervals: Optional[Iterable[Tuple[datetime, Optional[datetime]]]],
                       allow_unknown: bool, *, window_margin_seconds: int = 120,
                       assumed_fault_duration_seconds: int = 360) -> dict:
    """Compara PRE y POST con fallas ajenas, incluida su cola de recuperacion.

    Sin restauracion: se asumen 360 s de falla (configurables, no una medicion)
    para no tratar una falla de duracion desconocida como instantanea, y DOS
    margenes: la cola normal y otra cola de seguridad por la incertidumbre.
    No garantiza limpieza para fallas que duren mas que esta cota asumida.
    """
    if window_margin_seconds < 0 or assumed_fault_duration_seconds < 0:
        raise ValueError("El margen y la duracion asumida deben ser >= 0")
    if other_intervals is None:
        result = evaluate(window, None, allow_unknown)
        result.update(criterio_version="v2-intervalos",
                      motivo="No se pasaron intervalos; limpieza no comprobada.")
        return result
    details = []
    for injected, restored in other_intervals:
        if restored is not None and restored < injected:
            raise ValueError("t_restaurado no puede ser anterior a t_inject")
        assumed = restored is None
        effective_restore = restored if restored is not None else injected + timedelta(
            seconds=assumed_fault_duration_seconds)
        tail = window_margin_seconds * (2 if assumed else 1)
        end = effective_restore + timedelta(seconds=tail)
        # Tocar un borde (fin_A == inicio_B) es limpio: solo cuenta duracion > 0.
        # PRE y POST se calculan por separado; su union no duplica segundos.
        pre_overlap = max(0.0, (min(window.t_inject, end) - max(window.start, injected)).total_seconds())
        post_overlap = max(0.0, (min(window.end, end) - max(window.t_inject, injected)).total_seconds())
        overlap = pre_overlap + post_overlap
        details.append({
            "t_inject": iso(injected),
            "t_restaurado": iso(restored) if restored is not None else None,
            "restauracion_asumida": assumed,
            "t_restaurado_efectivo": iso(effective_restore),
            "cola_seconds": tail,
            "fin_falla_con_cola": iso(end),
            "solape_pre_s": pre_overlap, "solape_post_s": post_overlap,
            "solape_s": overlap, "solapa": overlap > 0,
        })
    clean = not any(d["solapa"] for d in details)
    return {
        "criterio_version": "v2-intervalos",
        "ventana_limpia": clean,
        "estado": "limpia" if clean else "solapada",
        "regla": "PRE y POST sin interseccion de duracion positiva con [t_otro, restaurado + cola]",
        "window_margin_seconds": window_margin_seconds,
        "assumed_fault_duration_seconds": assumed_fault_duration_seconds,
        "otras_inyecciones": details,
    }
