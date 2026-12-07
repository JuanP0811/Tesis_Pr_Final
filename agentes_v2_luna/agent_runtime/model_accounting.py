"""Selección por rol y costes de tokens medidos (sin imputar uso desconocido)."""
import math

ROLES = ('b1', 'metrics', 'logs', 'traces', 'k8s', 'rca')
LEGACY_PRICE = {'input_usd_per_million', 'output_usd_per_million'}
MODEL_PRICE = {'input_usd_per_m', 'output_usd_per_m'}


def effective_models(config):
    mapping = config.get('agent_models', {})
    if not isinstance(mapping, dict):
        raise ValueError('agent_models debe ser un diccionario rol -> model_id')
    for role, model in mapping.items():
        if role not in ROLES:
            raise ValueError(f'agent_models: rol desconocido: {role}')
        if not isinstance(model, str) or not model.strip():
            raise ValueError(f'agent_models: {role} requiere un model_id cadena no vacía')
    return {role: mapping.get(role, config['model_id']) for role in ROLES}


def validate_pricing(pricing):
    def valid(value, keys):
        return (isinstance(value, dict) and set(value) == keys
                and all(type(v) in (int, float) and math.isfinite(v) and v >= 0
                        for v in value.values()))
    if not isinstance(pricing, dict) or not (valid(pricing, LEGACY_PRICE) or all(
            isinstance(model, str) and model.strip() and valid(price, MODEL_PRICE)
            for model, price in pricing.items())):
        raise ValueError('pricing inválido: USD por millón de entrada y salida')


def model_summary(items, config):
    totals = {}
    for item in items:
        usage = item.get('tokens_by_model')
        if usage is None:  # Resultados anteriores a 0.14.0, monomodelo.
            usage = {config['model_id']: item.get('consumption', {})}
        for model, counts in usage.items():
            target = totals.setdefault(model, dict(input_tokens=0, output_tokens=0))
            for key in target:
                target[key] += counts.get(key, 0)
    pricing = config.get('pricing')
    legacy = isinstance(pricing, dict) and set(pricing) == LEGACY_PRICE
    costs = {}
    for model, counts in totals.items():
        price = pricing if legacy else (pricing or {}).get(model)
        suffix = 'million' if legacy else 'm'
        costs[model] = (sum(counts[k + '_tokens'] * price[k + '_usd_per_' + suffix]
                            for k in ('input', 'output')) / 1_000_000 if price else None)
    total = sum(costs.values()) if pricing is not None and all(v is not None for v in costs.values()) else None
    return dict(tokens_by_model=totals, estimated_cost_usd_by_model=costs,
                estimated_cost_usd=total, cost_basis='measured tokens only' if pricing is not None else None)
