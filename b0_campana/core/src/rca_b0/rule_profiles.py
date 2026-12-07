"""Explicit, versioned rule profiles with no scientific defaults."""
import re

from .predicates import validate_predicate
from .rule_models import clone, digest, finite, integer, require

VARIANTS = {'R-LA': {'N', 'S'}, 'R-IM': {'C', 'O'},
    'R-PS': {'client_change_server_equivalent', 'paired_gap_change'},
    'R-HC': {'refutation', 'alternative'}, 'R-CF': {'E', 'D'}, 'R-QA': {'scope'}}
STAGES = {'R-LA': 0, 'R-CF': 0, 'R-IM': 1, 'R-PS': 1, 'R-HC': 2, 'R-QA': 3}
BASE = {'min_valid_samples', 'min_valid_fraction', 'coverage_basis'}
CHANGE = BASE | {'statistic', 'direction', 'min_relative_effect', 'min_standardized_effect', 'reference_guard'}


def validate_profiles(document, *, input_origin):
    config = clone(document)
    require(set(config) == {'config_version', 'purpose', 'profiles'} and config['config_version'] == '1.0.0', 'CONFIG_INVALID')
    require(config['purpose'] in ('synthetic_only', 'approved_analysis') and input_origin in ('synthetic', 'authorized_capture'), 'CONFIG_INVALID')
    require(config['purpose'] != 'synthetic_only' or input_origin == 'synthetic', 'CONFIG_INVALID')
    require(isinstance(config['profiles'], list), 'CONFIG_INVALID')
    by_id, incomplete = {}, {}
    for p in config['profiles']:
        require(isinstance(p, dict) and set(p) == {'rule_id', 'profile_version', 'family', 'variant', 'enabled', 'required', 'approval_status', 'parameters', 'depends_on'}, 'CONFIG_INVALID')
        require(isinstance(p['rule_id'], str) and re.fullmatch(r'[A-Za-z][A-Za-z0-9_.-]{0,63}', p['rule_id']) and p['rule_id'] not in by_id, 'CONFIG_INVALID')
        require(p['profile_version'] == '1.0.0' and p['family'] in VARIANTS and p['variant'] in VARIANTS[p['family']], 'CONFIG_INVALID')
        require(type(p['enabled']) is bool and type(p['required']) is bool and not(p['required'] and not p['enabled']), 'CONFIG_INVALID')
        require(p['approval_status'] in ('fixture_defined', 'approved', 'pending_approval'), 'CONFIG_INVALID')
        require(isinstance(p['parameters'], dict) and isinstance(p['depends_on'], list) and all(isinstance(x, str) for x in p['depends_on']), 'CONFIG_INVALID')
        require(len(set(p['depends_on'])) == len(p['depends_on']), 'CONFIG_INVALID')
        p['depends_on'].sort()
        params = p['parameters']
        family, variant = p['family'], p['variant']
        needed = set()
        if family == 'R-LA' or family == 'R-PS':
            needed |= CHANGE
        elif family == 'R-CF':
            needed |= BASE
            if variant == 'D':
                needed.add('min_failure_record_increase')
        elif family == 'R-HC':
            needed |= BASE | {'hypothesis_id', 'premise_id', 'predicate', 'require_physical_unit'}
        elif family == 'R-IM' and variant == 'O':
            needed |= {'anchor_rule_ids', 'anchor_endpoint'}
        elif family == 'R-QA':
            needed |= {'dimensions'}
        if family == 'R-PS':
            needed.add('min_paired_fraction')
            needed.add('pairing_coverage_scope')
            if variant == 'client_change_server_equivalent':
                needed.add('equivalence_tolerance')
        if params.get('coverage_basis') == 'captured_second_bins':
            needed.add('min_observed_second_bins')
        if params.get('reference_guard') == 'physical_floor':
            needed.add('min_absolute_effect')
        optional = {'min_observed_second_bins', 'min_absolute_effect'} if family in ('R-LA', 'R-PS') else set()
        if family in ('R-CF', 'R-HC'):
            optional.add('min_observed_second_bins')
        if family == 'R-HC':
            optional.add('target_rule_id')
        require(set(params) <= needed | optional, 'CONFIG_INVALID')
        for key, value in params.items():
            if key in ('min_valid_samples', 'min_observed_second_bins', 'min_failure_record_increase'):
                require(integer(value, 1), 'CONFIG_INVALID')
            elif key in ('min_valid_fraction', 'min_paired_fraction'):
                require(finite(value) and 0 <= value <= 1, 'CONFIG_INVALID')
            elif key in ('min_relative_effect', 'min_standardized_effect', 'min_absolute_effect'):
                require(finite(value) and value > 0, 'CONFIG_INVALID')
            elif key == 'equivalence_tolerance':
                require(finite(value) and value >= 0, 'CONFIG_INVALID')
            elif key == 'statistic':
                require(value in ('mean', 'median', 'p50', 'p90', 'p95', 'p99', 'min', 'max'), 'CONFIG_INVALID')
            elif key == 'direction':
                require(value in ('increase', 'decrease', 'two_sided'), 'CONFIG_INVALID')
            elif key == 'reference_guard':
                require(value in ('native_only', 'physical_floor'), 'CONFIG_INVALID')
            elif key == 'pairing_coverage_scope':
                require(value in ('source_phase', 'operation'), 'CONFIG_INVALID')
            elif key == 'coverage_basis':
                require(value in ('captured_second_bins', 'documented_population'), 'CONFIG_INVALID')
            elif key == 'predicate':
                validate_predicate(value)
            elif key == 'require_physical_unit':
                require(type(value) is bool, 'CONFIG_INVALID')
            elif key == 'anchor_endpoint':
                require(value in ('parent', 'child', 'either'), 'CONFIG_INVALID')
            elif key == 'anchor_rule_ids':
                require(isinstance(value, list) and bool(value) and all(isinstance(x, str) for x in value), 'CONFIG_INVALID')
                params[key] = sorted(set(value))
            elif key == 'dimensions':
                require(isinstance(value, list) and bool(value) and set(value) <= {'availability', 'input_quality', 'rule_eligibility'}, 'CONFIG_INVALID')
                params[key] = sorted(set(value))
            else:
                require(isinstance(value, str) and bool(value), 'CONFIG_INVALID')
        approval = p['approval_status'] == ('fixture_defined' if config['purpose'] == 'synthetic_only' else 'approved')
        missing = sorted(needed - set(params))
        if not approval:
            missing.append('approval_status')
        if p['enabled'] and missing:
            require(not p['required'], 'CONFIG_INCOMPLETE')
            incomplete[p['rule_id']] = missing
        by_id[p['rule_id']] = p
    for p in by_id.values():
        for dep in p['depends_on']:
            require(dep in by_id and by_id[dep]['enabled'] and STAGES[by_id[dep]['family']] <= STAGES[p['family']], 'CONFIG_INVALID')
        if p['family'] == 'R-IM' and p['variant'] == 'O' and 'anchor_rule_ids' in p['parameters']:
            require(set(p['parameters']['anchor_rule_ids']) <= set(p['depends_on']), 'CONFIG_INVALID')
        if p['family'] == 'R-HC' and 'target_rule_id' in p['parameters']:
            require(p['parameters']['target_rule_id'] in by_id, 'CONFIG_INVALID')
            require(STAGES[by_id[p['parameters']['target_rule_id']]['family']] < STAGES['R-HC'], 'CONFIG_INVALID')
    ordered, pending = [], set(by_id)
    while pending:
        ready = sorted((x for x in pending if not set(by_id[x]['depends_on']) & pending), key=lambda x: (STAGES[by_id[x]['family']], x))
        require(bool(ready), 'CONFIG_INVALID')
        for key in ready[:1]:
            ordered.append(by_id[key])
            pending.remove(key)
    ancestors = {}
    for p in ordered:
        ancestors[p['rule_id']] = set(p['depends_on']) | set().union(*(ancestors[x] for x in p['depends_on']))
        if p['family'] == 'R-HC' and p['parameters'].get('target_rule_id'):
            require(p['parameters']['target_rule_id'] not in ancestors[p['rule_id']], 'CONFIG_INVALID')
    config['profiles'] = sorted(by_id.values(), key=lambda x: x['rule_id'])
    return config, ordered, incomplete, digest(config)
