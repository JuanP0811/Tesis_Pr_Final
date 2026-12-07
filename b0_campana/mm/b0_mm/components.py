"""Componentes con la semántica original A/T/F/D."""
from b0_diagnose.rules import entities, service_name
from .profile import MM_PROFILE


def topology_components(local_evidence_by_service, onsets, topology):
    """local_evidence_by_service: {service: bool} (True si A>0 o F==1, SIN mirar trazas).
    Devuelve {service: {"T_topology": 0|1, "D_topology": 0|1}}."""
    result = {}
    for service, has_evidence in local_evidence_by_service.items():
        onset = onsets.get(service)
        callers = [c for c in topology.callers(service) if local_evidence_by_service.get(c, False)]
        comparable = [c for c in callers if onsets.get(c) is not None]
        t = int(bool(has_evidence and onset is not None and comparable
                      and all(onset < onsets[c] for c in comparable)))
        d = int(bool(has_evidence and callers))
        result[service] = {"T_topology": t, "D_topology": d}
    return result


def compute_components(services, ranking, k8s, traces, topology, onsets=None):
    result = {}
    for service in sorted(services):
        grades = [e.get("components", {}).get("A", {}).get("value") or 0
                  for e in entities(ranking) if e.get("eligible") and service_name(e) == service]
        a = max(grades, default=0)
        t = traces["services"][service]
        f = min(MM_PROFILE["caps"]["F"], k8s.get("services", {}).get(service, {}).get("f_flag", 0))
        result[service] = dict(t, A_metrics=a, A=max(a, t["A_trace"]), F_k8s=f,
                               F=min(MM_PROFILE["caps"]["F"], f + t["F_trace"]))
    for service, item in result.items():
        checked = []
        for caller in topology.callers(service):
            c = result.get(caller)
            degraded = any(f["source"] == caller and f["service"] == service for f in traces["findings"])
            symptom = c is not None and c["A"] <= 1 and c["F"] == 0 and c["T"] == 0
            checked.append({"service": caller, "degraded_edge": degraded, "symptom_only": symptom})
        item["callers_checked"] = checked
        item["D"] = int(item["trace_status"] == "assessable" and (item["A"] > 0 or item["F"] > 0)
                        and any(c["degraded_edge"] and c["symptom_only"] for c in checked))
    local_evidence_by_service = {s: item["A"] > 0 or item["F"] > 0 for s, item in result.items()}
    topological = topology_components(local_evidence_by_service, onsets or {}, topology)
    for service, item in result.items():
        item["T_trace"], item["D_trace"] = item["T"], item["D"]
        # Un mapa vacío indica entradas opcionales no disponibles: preservar el cálculo anterior.
        item.update(topological[service] if onsets else {"T_topology": 0, "D_topology": 0})
        item["T"] = max(item["T_trace"], item["T_topology"])
        item["D"] = max(item["D_trace"], item["D_topology"])
        item["total"] = sum(MM_PROFILE["weights"][key] * item[key] for key in MM_PROFILE["weights"])
    return result
