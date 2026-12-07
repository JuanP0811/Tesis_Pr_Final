"""Evidencia local de spans del destino; comparaciones racionales exactas."""
from fractions import Fraction
import re
from . import MmError
from .profile import MM_PROFILE


def rational(value):
    try:
        if isinstance(value, dict):
            if set(value) != {"numerator", "denominator"}:
                raise ValueError
            parts = [value["numerator"], value["denominator"]]
            if not all(type(v) is int or isinstance(v, str) and re.fullmatch(r"[+-]?[0-9]+", v)
                       for v in parts):
                raise ValueError
            return Fraction(int(parts[0]), int(parts[1]))
        return Fraction(str(value))
    except (ValueError, TypeError, ArithmeticError):
        raise MmError("RATIONAL_INVALID") from None


def threshold(value):
    return Fraction(value["n"], value["d"])


def analyze_traces(doc, services):
    p = MM_PROFILE["trace"]
    degraded = doc.get("available") is False or doc.get("partial") is True or doc.get("reliable") is False
    edges = doc.get("edges", [])
    result, findings, fired = {}, [], set()
    qualified = 0
    for service in sorted(services):
        target_edges = [e for e in edges if e.get("target") == service]
        incoming = [e for e in target_edges if not any(
            text in e.get("operation", "") for text in p["exclude_operation_substrings"])]
        assessable = (not degraded and bool(target_edges) and
                      doc.get("service_trace_status", {}).get(service, {}).get("status") == "available")
        result[service] = {"A_trace": 0, "T": 0, "F_trace": 0,
                           "trace_status": "assessable" if assessable else "not_assessable"}
        if not assessable:
            continue
        for index, edge in enumerate(edges):
            if edge not in incoming:
                continue
            pre, post = edge["PRE"], edge["POST"]
            if any(rational(phase["count"]) < p["min_count"] for phase in (pre, post)):
                continue
            qualified += 1
            before, after = rational(pre["p90_ms"]), rational(post["p90_ms"])
            delta, denominator = after - before, after + before
            effect = delta / denominator if denominator else None
            grade = 0
            if effect is not None and delta >= threshold(p["min_abs_increase_ms"]):
                grade = sum(effect >= threshold(cut) for cut in p["latency_effect_cuts"])
            error_effect = rational(post["error_count"]) / rational(post["count"]) - rational(pre["error_count"]) / rational(pre["count"])
            error = error_effect >= threshold(p["error_rate_min_increase"]) and rational(post["error_count"]) >= p["min_error_events"]
            for rule, active, value, g in (("TR-LAT", grade > 0, effect, grade), ("TR-ERR", error, error_effect, None)):
                if not active:
                    continue
                findings.append({"rule": rule, "service": service, "source": edge["source"],
                                 "operation": edge["operation"],
                                  "pre": {k: round(float(rational(pre[k])), MM_PROFILE["decimals"])
                                          if isinstance(pre[k], dict) else pre[k] for k in p["numeric_fields"]},
                                  "post": {k: round(float(rational(post[k])), MM_PROFILE["decimals"])
                                           if isinstance(post[k], dict) else post[k] for k in p["numeric_fields"]},
                                 "effect": round(float(value), MM_PROFILE["decimals"]), "grade": g})
                fired.add(index)
            result[service]["A_trace"] = max(result[service]["A_trace"], grade)
            result[service]["F_trace"] = max(result[service]["F_trace"], int(error))
        result[service]["T"] = int(result[service]["A_trace"] > 0)
    findings.sort(key=lambda x: (x["service"], x["rule"], x["source"], x["operation"]))
    return {"services": result, "findings": findings,
            "caveats": ["TRACES_DEGRADED"] if degraded else [],
            "audit": {"edges_total": len(edges), "edges_qualified": qualified, "edges_triggered": len(fired)}}
