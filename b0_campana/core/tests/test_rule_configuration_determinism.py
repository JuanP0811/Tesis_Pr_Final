import ast
import copy
import hashlib
import json
from pathlib import Path

import pytest

from rca_b0.errors import BundleError
from rca_b0.models import canonical
from rca_b0.predicates import evaluate_predicate, validate_predicate
from rca_b0.rules import evaluate_rules, validate_rule_run
from p72_synthetic import (metric_capture, trace_capture, profile, configuration, registry_for,
                           empty_registry, change_parameters, coverage, refutation, refresh)


@pytest.mark.parametrize('required,outcome', [(True, 'CONFIG_INCOMPLETE'), (False, 'skipped_optional')])
def test_no_threshold_defaults_required_and_optional(tmp_path, required, outcome):
    inputs = metric_capture(tmp_path/'capture')
    config = configuration(profile('R-LA', 'N', {}, required=required))
    if required:
        with pytest.raises(BundleError, match=outcome):
            evaluate_rules(*inputs, config, empty_registry(), input_origin='synthetic')
    else:
        result = evaluate_rules(*inputs, config, empty_registry(), input_origin='synthetic')
        assert not result['audit']['configuration_complete']
        assert result['analytical']['evaluations'][0]['outcome'] == outcome
        assert not result['analytical']['findings']


@pytest.mark.parametrize('case', ['disabled_required', 'bool_min_samples', 'negative_threshold', 'extra_key',
    'direction', 'purpose', 'wrong_origin', 'duplicate_rule', 'cycle', 'future_dependency'])
def test_configuration_rejects_ambiguous_or_invalid_profiles(tmp_path, case):
    inputs = metric_capture(tmp_path/'capture')
    p = profile('R-LA', 'N', change_parameters(), 'one')
    config = configuration(p)
    origin = 'synthetic'
    if case == 'disabled_required': p['enabled'] = False
    elif case == 'bool_min_samples': p['parameters']['min_valid_samples'] = True
    elif case == 'negative_threshold': p['parameters']['min_relative_effect'] = -1
    elif case == 'extra_key': p['parameters']['target_service'] = 'not an input'
    elif case == 'direction': p['parameters']['direction'] = 'infer_from_name'
    elif case == 'purpose': config['purpose'] = 'auto'
    elif case == 'wrong_origin': origin = 'authorized_capture'
    elif case == 'duplicate_rule': config['profiles'].append(copy.deepcopy(p))
    elif case == 'cycle': p['depends_on'] = ['one']
    elif case == 'future_dependency':
        config['profiles'].append(profile('R-QA', 'scope', dict(dimensions=['rule_eligibility']), 'later'))
        p['depends_on'] = ['later']
    with pytest.raises(BundleError, match='CONFIG_INVALID'):
        evaluate_rules(*inputs, config, empty_registry(), input_origin=origin)


def test_pending_approval_cannot_activate_experimental_profile(tmp_path):
    inputs = metric_capture(tmp_path/'capture')
    p = profile('R-LA', 'N', change_parameters())
    p['approval_status'] = 'pending_approval'
    config = configuration(p)
    config['purpose'] = 'approved_analysis'
    with pytest.raises(BundleError, match='CONFIG_INCOMPLETE'):
        evaluate_rules(*inputs, config, empty_registry(), input_origin='authorized_capture')


def test_disabled_rule_is_not_a_negative_result(tmp_path):
    inputs = metric_capture(tmp_path/'capture')
    config = configuration(profile('R-LA', 'N', {}, enabled=False, required=False))
    result = evaluate_rules(*inputs, config, empty_registry(), input_origin='synthetic')
    e = result['analytical']['evaluations'][0]
    assert (e['eligibility'], e['outcome'], e['reason_codes']) == ('not_assessable', 'skipped_disabled', ['RULE_DISABLED'])


def test_deterministic_same_input_and_semantic_permutations(tmp_path):
    inputs = trace_capture(tmp_path/'capture')
    config = configuration(profile('R-CF', 'E', coverage(), 'cf'),
                           profile('R-QA', 'scope', dict(dimensions=['rule_eligibility']), 'quality'))
    reg = registry_for(inputs, protocol=True)
    before = canonical(dict(document=inputs[0], audit=inputs[1], configuration=config, registry=reg))
    first = evaluate_rules(*inputs, config, reg, input_origin='synthetic')
    assert evaluate_rules(*inputs, config, reg, input_origin='synthetic') == first
    assert canonical(dict(document=inputs[0], audit=inputs[1], configuration=config, registry=reg)) == before
    doc, audit, raw = copy.deepcopy(inputs)
    doc['facts'].reverse()
    doc['quality_issues'].reverse()
    audit['sources'].reverse()
    refresh(doc, audit)
    permuted_config = copy.deepcopy(config)
    permuted_config['profiles'].reverse()
    permuted_reg = copy.deepcopy(reg)
    permuted_reg['entries'].reverse()
    permuted_reg['proofs'].reverse()
    second = evaluate_rules(doc, audit, raw, permuted_config, permuted_reg, input_origin='synthetic')
    assert first['analytical'] == second['analytical']
    assert first['audit']['input_analytical_sha256'] != second['audit']['input_analytical_sha256']


@pytest.mark.parametrize('statistic', ['mean', 'median', 'p50', 'p90', 'p95', 'p99', 'min', 'max'])
def test_change_is_invariant_to_fixed_positive_scale(tmp_path, statistic):
    a = metric_capture(tmp_path/'a')
    b = metric_capture(tmp_path/'b', pre=(1000., 3000.), post=(5000., 7000.))
    params = change_parameters()
    params['statistic'] = statistic
    config = configuration(profile('R-LA', 'N', params))
    one = evaluate_rules(*a, config, registry_for(a), input_origin='synthetic')['analytical']['evaluations'][0]
    two = evaluate_rules(*b, config, registry_for(b), input_origin='synthetic')['analytical']['evaluations'][0]
    assert one['outcome'] == two['outcome']
    for field in ('relative_change', 'standardized_change'):
        assert one['predicate_results'][field] == pytest.approx(two['predicate_results'][field])


def test_closed_predicate_unknown_is_not_false_or_zero():
    p = refutation()
    validate_predicate(p)
    assert evaluate_predicate(p, {}) is None
    assert evaluate_predicate(dict(op='not', item=p), {}) is None
    for op, constant, expected in [('all', 0., False), ('any', 0., None), ('any', 1., True), ('all', 1., None)]:
        concrete = dict(op='eq', left=dict(constant=constant), right=dict(constant=1.))
        assert evaluate_predicate(dict(op=op, items=[p, concrete]), {}) is expected


@pytest.mark.parametrize('bad', [dict(op='eval', expression='1+1'),
    dict(op='eq', left=dict(slot='post', statistic='arbitrary.path'), right=dict(constant=0)),
    dict(op='not', item=dict(op='le', left=dict(constant=float('inf')), right=dict(constant=1)))])
def test_predicates_reject_code_arbitrary_paths_and_nonfinite(bad):
    with pytest.raises(BundleError, match='CONFIG_INVALID'):
        validate_predicate(bad)


def test_outputs_schema_and_later_stage_fields_are_forbidden(tmp_path):
    inputs = metric_capture(tmp_path/'capture')
    result = evaluate_rules(*inputs, configuration(profile('R-LA', 'N', change_parameters())), registry_for(inputs), input_origin='synthetic')
    validate_rule_run(result)
    invalid = copy.deepcopy(result)
    invalid['selected_service'] = 'not allowed'
    with pytest.raises(BundleError, match='RULE_RUN_SCHEMA'):
        validate_rule_run(invalid)
    invalid = copy.deepcopy(result)
    invalid['analytical']['findings'][0]['value']['fault_family'] = 'not allowed'
    with pytest.raises(BundleError, match='RULE_LATER_STAGE_FIELD'):
        validate_rule_run(invalid)


def test_rule_core_is_pure_after_schema_import(tmp_path, monkeypatch):
    import builtins
    import socket
    inputs = metric_capture(tmp_path/'capture')
    config, reg = configuration(profile('R-LA', 'N', change_parameters())), registry_for(inputs)
    def denied(*args, **kwargs):
        raise AssertionError('Unexpected file/network access in pure rule evaluation')
    monkeypatch.setattr(builtins, 'open', denied)
    monkeypatch.setattr(Path, 'open', denied)
    monkeypatch.setattr(socket, 'socket', denied)
    assert evaluate_rules(*inputs, config, reg, input_origin='synthetic')['analytical']['findings']


def test_new_modules_have_no_production_asserts_or_dynamic_execution():
    import rca_b0
    root = Path(rca_b0.__file__).parent
    names = ['rule_models.py', 'fact_catalog.py', 'semantic_registry.py', 'correlation.py', 'predicates.py', 'rule_profiles.py', 'rules.py']
    for name in names:
        tree = ast.parse((root/name).read_text(encoding='utf-8'))
        assert not any(isinstance(n, ast.Assert) for n in ast.walk(tree))
        assert not any(isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in ('eval', 'exec', '__import__') for n in ast.walk(tree))


def test_synthetic_receipts_cannot_be_reused_as_experimental_proofs(tmp_path):
    inputs = metric_capture(tmp_path/'capture')
    p = profile('R-LA', 'N', change_parameters())
    p['approval_status'] = 'approved'
    config = configuration(p)
    config['purpose'] = 'approved_analysis'
    with pytest.raises(BundleError, match='REGISTRY_SYNTHETIC_PROOF'):
        evaluate_rules(*inputs, config, registry_for(inputs), input_origin='authorized_capture')
