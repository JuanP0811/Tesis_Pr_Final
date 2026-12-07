"""Closed, three-valued numeric predicates; no expressions, imports or arbitrary paths."""
from .rule_models import finite, require
from .statistics import STATISTICS

OPERANDS = set(STATISTICS) | {'n_rows', 'n_valid', 'n_null', 'n_invalid'}


def validate_predicate(node, depth=0):
    require(depth <= 16 and isinstance(node, dict), 'CONFIG_INVALID')
    op = node.get('op')
    require(op in ('eq', 'le', 'ge', 'all', 'any', 'not'), 'CONFIG_INVALID')
    if op in ('all', 'any'):
        require(set(node) == {'op', 'items'} and isinstance(node['items'], list) and bool(node['items']), 'CONFIG_INVALID')
        for x in node['items']:
            validate_predicate(x, depth+1)
    elif op == 'not':
        require(set(node) == {'op', 'item'}, 'CONFIG_INVALID')
        validate_predicate(node['item'], depth+1)
    else:
        require(set(node) == {'op', 'left', 'right'}, 'CONFIG_INVALID')
        for x in (node['left'], node['right']):
            require(isinstance(x, dict), 'CONFIG_INVALID')
            if set(x) == {'constant'}:
                require(finite(x['constant']), 'CONFIG_INVALID')
            else:
                require(set(x) == {'slot', 'statistic'} and x['slot'] in ('pre', 'post') and x['statistic'] in OPERANDS, 'CONFIG_INVALID')


def evaluate_predicate(node, context):
    op = node['op']
    if op in ('all', 'any'):
        vals = [evaluate_predicate(x, context) for x in node['items']]
        if op == 'all':
            return False if False in vals else None if None in vals else True
        return True if True in vals else None if None in vals else False
    if op == 'not':
        value = evaluate_predicate(node['item'], context)
        return None if value is None else not value
    def value(x):
        if 'constant' in x:
            return x['constant']
        fact = context.get(x['slot'])
        if not fact:
            return None
        stat = x['statistic']
        result = fact['value'].get(stat) if stat.startswith('n_') else fact['value'].get('statistics', {}).get(stat)
        return result if finite(result) else None
    left, right = value(node['left']), value(node['right'])
    if left is None or right is None:
        return None
    return {'eq': lambda: left == right, 'le': lambda: left <= right, 'ge': lambda: left >= right}[op]()
