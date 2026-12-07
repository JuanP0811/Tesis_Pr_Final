"""Versioned sufficiency policy. No weights or data-derived scientific defaults."""
import re

from .contracts import reject_private_metadata
from .predicates import validate_predicate
from .rule_models import clone, digest, integer, require

STRATEGY = 'sufficiency_gated_groups_v2'
REASONS = ('OUTPUT_PREMISES_INCOMPLETE', 'CRITICAL_PREMISE_UNVERIFIED', 'ORIGIN_AMBIGUOUS',
           'SUBSTANTIVE_TIE', 'ONLY_IMPACT_SUPPORT', 'NO_SUFFICIENT_CANDIDATE')
GROUPS = ('sufficient_localization_hypothesis', 'local_observation_only',
          'functional_interaction_only', 'context_or_impact_only', 'observed_only')


def validate_policy(document, *, input_origin):
    config = clone(document)
    require(isinstance(config, dict), 'CONFIG_INVALID')
    reject_private_metadata(config)
    needed = {'policy_version', 'policy_id', 'purpose', 'approval_status', 'enabled', 'required', 'strategy',
              'witness_templates', 'minimum_independent_support', 'alternative_generation_policy',
              'comparison_policy', 'top_k', 'max_selection_references'}
    require(set(config) <= needed, 'CONFIG_INVALID')
    require(needed <= set(config), 'CONFIG_INCOMPLETE')
    require(config['policy_version'] == '1.0.0' and isinstance(config['policy_id'], str) and
            re.fullmatch(r'[A-Za-z][A-Za-z0-9_.-]{0,63}', config['policy_id']), 'CONFIG_INVALID')
    require(type(config['enabled']) is bool and type(config['required']) is bool and
            config['enabled'] and config['required'], 'CONFIG_INVALID')
    require(input_origin in ('synthetic', 'authorized_capture') and
            config['purpose'] in ('synthetic_only', 'approved_analysis') and
            config['approval_status'] in ('fixture_defined', 'approved', 'pending_approval'), 'CONFIG_INVALID')
    require(config['purpose'] != 'synthetic_only' or input_origin == 'synthetic', 'CONFIG_INVALID')
    approval = 'fixture_defined' if config['purpose'] == 'synthetic_only' else 'approved'
    require(config['approval_status'] == approval, 'CONFIG_INCOMPLETE')
    require(config['strategy'] == STRATEGY and config['comparison_policy'] == 'unique_sufficient_else_abstain' and
            config['alternative_generation_policy'] == 'anchored_one_hop_v2', 'CONFIG_INVALID')
    for field in ('minimum_independent_support', 'top_k', 'max_selection_references'):
        require(integer(config[field], 1), 'CONFIG_INVALID')
    require(isinstance(config['witness_templates'], list) and bool(config['witness_templates']), 'CONFIG_INCOMPLETE')
    ids = set()
    for template in config['witness_templates']:
        keys = {'template_id', 'template_version', 'kind', 'approval_status', 'predicate', 'alternative_closure'}
        require(isinstance(template, dict) and set(template) <= keys, 'CONFIG_INVALID')
        require(keys <= set(template), 'CONFIG_INCOMPLETE')
        require(isinstance(template['template_id'], str) and
                re.fullmatch(r'[A-Za-z][A-Za-z0-9_.-]{0,63}', template['template_id']) and
                template['template_id'] not in ids, 'CONFIG_INVALID')
        ids.add(template['template_id'])
        require(template['template_version'] == '1.0.0' and template['kind'] == 'owned_state_with_positive_predicate' and
                template['alternative_closure'] == 'instrumented_intrinsic_property_only', 'CONFIG_INVALID')
        require(template['approval_status'] in ('fixture_defined', 'approved', 'pending_approval'), 'CONFIG_INVALID')
        require(template['approval_status'] == approval, 'CONFIG_INCOMPLETE')
        validate_predicate(template['predicate'])
    # Only the artificial instrumental template is implemented. Changing status
    # strings cannot manufacture scientific approval of a real-data template.
    require(config['purpose'] == 'synthetic_only', 'CONFIG_INCOMPLETE')
    config['witness_templates'].sort(key=lambda t: t['template_id'])
    return config, digest(config)
