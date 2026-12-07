"""T01 follow-up boundaries; reuse real synthetic extractor/rules, no ranking changes."""
import copy

import pytest

from rca_b0.rules import evaluate_rules
from p72_synthetic import (change_parameters, configuration, coverage, profile,
                           registry_for, trace_capture)


def impact(anchors):
    return profile('R-IM', 'O', dict(anchor_rule_ids=list(anchors), anchor_endpoint='parent'),
                   'impact', depends_on=anchors)


def test_t01_paired_gap_contrast_cannot_replace_a_deterioration_detector(tmp_path):
    inputs = trace_capture(tmp_path/'capture')
    cfg = configuration(profile('R-PS', 'paired_gap_change',
        dict(**change_parameters(), min_paired_fraction=1.), 'gap-contrast'), impact(['gap-contrast']))
    result = evaluate_rules(*inputs, cfg, registry_for(inputs, dependency=True), input_origin='synthetic')
    assert any(f['rule_id'] == 'gap-contrast' for f in result['analytical']['findings'])
    evaluation, = [e for e in result['analytical']['evaluations'] if e['rule_id'] == 'impact']
    assert (evaluation['eligibility'], evaluation['outcome']) == ('not_assessable', 'blocked_data')
    assert evaluation['reason_codes'] == ['ANCHOR_SEMANTICS_UNSUPPORTED']
    assert not any(f['rule_id'] == 'impact' for f in result['analytical']['findings'])


@pytest.mark.parametrize('protocol', [False, True], ids=['blocked-peer', 'negative-peer'])
def test_t01_positive_change_is_supported_without_using_nonpositive_peer_as_premise(tmp_path, protocol):
    inputs = trace_capture(tmp_path/'capture', post_failure=False)
    cfg = configuration(profile('R-CF', 'E', coverage(), 'failure'),
        profile('R-LA', 'N', change_parameters(), 'change'), impact(['change', 'failure']))
    registry = registry_for(inputs, protocol=protocol, dependency=True)
    result = evaluate_rules(*inputs, cfg, registry, input_origin='synthetic')
    evaluations = result['analytical']['evaluations']
    assert all(e['outcome'] == ('not_triggered' if protocol else 'blocked_data')
               for e in evaluations if e['rule_id'] == 'failure')
    evaluation, = [e for e in evaluations if e['rule_id'] == 'impact']
    assert (evaluation['eligibility'], evaluation['outcome']) == ('assessable', 'triggered')
    finding, = [f for f in result['analytical']['findings'] if f['rule_id'] == 'impact']
    by_id = {f['finding_id']: f for f in result['analytical']['findings']}
    premises = [by_id[r] for r in finding['premise_refs'] if r in by_id]
    assert premises and all(f['rule_id'] == 'change' for f in premises)
    permuted = copy.deepcopy(cfg)
    permuted['profiles'].reverse()
    permuted['profiles'][0]['depends_on'].reverse()
    permuted['profiles'][0]['parameters']['anchor_rule_ids'].reverse()
    again = evaluate_rules(*inputs, permuted, registry, input_origin='synthetic')
    assert again['analytical'] == result['analytical']
