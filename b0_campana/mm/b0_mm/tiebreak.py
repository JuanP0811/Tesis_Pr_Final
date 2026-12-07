"""Desempate secundario de la banda superior, sin inventar evidencia nueva."""


def resolve_variant_tie(variant, components, traces):
    """Si la banda superior de `variant` tiene más de un servicio empatado, intenta
    resolverlo con evidencia secundaria ya calculada por `compute_components`/`analyze_traces`.

    Nunca muta `variant`; devuelve (variant_nuevo_o_igual, tie_record_o_None).
    """
    bands = variant["bands"]
    if not bands or len(bands[0]["services"]) <= 1:
        return variant, None
    top = bands[0]["services"]
    counts = {s: 0 for s in top}
    for finding in traces["findings"]:
        if finding["service"] in counts:
            counts[finding["service"]] += 1
    metric = {s: {"A_metrics": components[s]["A_metrics"], "trace_finding_count": counts[s]} for s in top}
    with_direct_evidence = sorted(s for s in top if metric[s]["A_metrics"] > 0)
    # Desempate "limpio" por evidencia directa solo cuando esa evidencia por sí sola ya
    # deja un único candidato (nunca cuando varios comparten evidencia directa: en ese
    # caso el verdadero criterio que decide es el de hallazgos de traza, más abajo).
    if len(with_direct_evidence) == 1:
        winner, rule = with_direct_evidence[0], "DIRECT_METRIC_EVIDENCE"
    else:
        pool = with_direct_evidence if with_direct_evidence else list(top)
        max_count = max(metric[s]["trace_finding_count"] for s in pool)
        winners = sorted(s for s in pool if metric[s]["trace_finding_count"] == max_count)
        if len(winners) != 1:
            return variant, None
        winner, rule = winners[0], "TRACE_FINDING_FANIN"
    rest = sorted(s for s in top if s != winner)
    top_band = bands[0]
    new_bands = [
        {"rank_min": top_band["rank_min"], "rank_max": top_band["rank_min"],
         "score": top_band["score"], "services": [winner]},
        {"rank_min": top_band["rank_min"] + 1, "rank_max": top_band["rank_max"],
         "score": top_band["score"], "services": rest},
    ] + bands[1:]
    new_variant = dict(variant, bands=new_bands, selected_service=winner, abstention_reason=None)
    tie = {"winner": winner, "rule": rule, "tied_services": sorted(top), "metric": metric}
    return new_variant, tie
