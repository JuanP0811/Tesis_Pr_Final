"""Único perfil de constantes de decisión y presentación."""
import hashlib
import json

MM_PROFILE = {
    "weights": {"A": 10, "F": 3, "T": 2, "D": 1},
    "caps": {"F": 1, "T": 1, "D": 1},
    "onset": {
        "signals": ["cpu", "mem"], "mad_multiplier": 3,
        "consecutive_samples": 2, "min_pre_samples": 3,
        "zero_mad_min_effect": {"numerator": 1, "denominator": 5},
    },
    "trace": {
        "min_count": 30,
        "latency_effect_cuts": [{"n": 1, "d": 5}, {"n": 2, "d": 5}, {"n": 3, "d": 5}],
        "min_abs_increase_ms": {"n": 1, "d": 1},
        "error_rate_min_increase": {"n": 1, "d": 20},
        "min_error_events": 3,
        "exclude_operation_substrings": ["grpc.health.v1.Health"],
        "numeric_fields": ["count", "error_count", "p50_ms", "p90_ms"],
    },
    "topology": {
        "file": "topology/topologia.txt",
        "sha256": "8da1876131a9080b2d7f2e31125989169c72a6fadc6a349ee5872c624829d71d",
        "candidate_services": ["adservice", "cartservice", "checkoutservice", "currencyservice",
                               "emailservice", "frontend", "paymentservice", "productcatalogservice",
                               "recommendationservice", "shippingservice"],
    },
    "types": {
        "precedence": ["oom_killed", "crash_loop", "memory", "cpu", "network_loss", "network_delay"],
        "oom_reasons": ["OOMKilled"], "crashloop_waiting_reasons": ["CrashLoopBackOff"],
        "metric_signals": {"mem": "memory", "cpu": "cpu"},
        "metric_rules": {"mem": "V2.LA.NATIVE_SHIFT[mem]", "cpu": "V2.LA.NATIVE_SHIFT[cpu]"},
    },
    "triggered_status": "triggered", "decimals": 6,
    "k8s_rules": ["K1", "K2", "K3", "K4", "K5"],
    "metric_numeric_fields": ["grade", "effective_grade", "supporting_post_blocks", "zero_mad_fallback",
                               "symmetric_effect", "reference", "analysis", "delta", "mad_ratio"],
    "k8s_numeric_fields": ["restarts_pre", "restarts_post", "unready_pre", "unready_post", "samples_pre", "samples_post", "exit_code", "count"],
    "caveats": ["La ausencia de evidencia no es salud.", "La localización no es prueba de causa.",
                "Solo agregados PRE/POST; no persistencia por bloques."],
    "forbidden_fragments": ["Chaos", "ground", "truth"],
    "agent_output": {
        "method": "b0", "repetition": 1, "max_ranking": 3, "max_priority_score": 36,
        "inference_level": "deterministic_rules", "evidence_hex_length": 16,
        "tie_note": "Orden lexicográfico dentro de cada banda solo para serializar; no expresa prioridad. La evaluación de empates usa bandas, no posiciones. Confidence es prioridad normalizada, no probabilidad.",
    },
    "templates": {
        "diagnosed": "Causa raíz: {service} — {type}. Evidencia: {reglas}. Puntuación 10×A({A}) + 3×F({F}) + 2×T({T}) + 1×D({D}) = {total}.",
        "localized_only": "Servicio localizado: {service}; tipo no determinable con la evidencia disponible. Puntuación {total}.",
        "tie": "Sin causa raíz única: empate en la banda superior ({services}).",
        "empty": "Sin candidatos: ninguna evidencia local elegible.",
        "evidence": "Regla {rule} en {service}. Valores estructurados PRE/POST: {numbers}.",
    },
}


def profile_sha256():
    return hashlib.sha256(json.dumps(MM_PROFILE, sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=False, allow_nan=False).encode("utf-8")).hexdigest()
