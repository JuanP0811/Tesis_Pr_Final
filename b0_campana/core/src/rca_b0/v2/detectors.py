"""I1 pure LA/QA evaluation. No candidate aggregation, score, ranking or diagnosis."""
from fractions import Fraction
from .models import FORMAT_VERSION, effect, fraction, rational, signed_document
from .observations import validate_sidecar_v2
from ..rule_models import digest, identifier, require


def _quality(row, policy):
    reasons, flags = [], list(row['limitations'])
    if row['entity_key'] is None:
        reasons.append('RAW_IDENTITY_UNATTRIBUTABLE')
    else:
        flags.append('CANONICAL_IDENTITY_UNRESOLVED')
    if row['native_identity'] is None:
        reasons.append('NATIVE_IDENTITY_MISSING')
    basis = row['basis']['definition']
    if not all(basis[k] for k in ('stable_scale', 'stable_transform', 'stable_filters', 'stable_population')):
        reasons.append('SCALE_OR_POPULATION_MISMATCH')
    if row['unit']['unit'] == 'unknown':
        flags.append('NATIVE_UNIT_UNKNOWN')
    if basis['ownership'] == 'unknown':
        flags.append('OWNERSHIP_NOT_ESTABLISHED')
    if row['metric_kind'] == 'unknown':
        flags.append('COUNTER_NOT_EXCLUDED')
    if row['metric_kind'] == 'counter' and row['recipe']['counter_rate'] is None:
        reasons.append('KNOWN_COUNTER_NO_RECIPE')
    coverage = {}
    for phase in ('PRE', 'POST'):
        p = row['phases'][phase]
        total = sum(p['counts'].values())
        valid_fraction = fraction_ratio = None
        if total:
            fraction_ratio = Fraction(p['counts']['finite'], total)
            valid_fraction = rational(fraction_ratio)
        if p['valid_bins'] == 0:
            reasons.append('MISSING_'+phase)
        if p['valid_bins'] < policy.min_bins:
            reasons.append('INSUFFICIENT_BINS')
        if any(n < policy.min_bins_per_block for n in p['block_bin_counts']):
            reasons.append('MISSING_TEMPORAL_BLOCK')
        if fraction_ratio is None or fraction_ratio < policy.min_valid_fraction:
            reasons.append('INSUFFICIENT_VALID_FRACTION')
        coverage[phase] = dict(counts=p['counts'], valid_fraction=valid_fraction,
            valid_bins=p['valid_bins'], block_bin_counts=p['block_bin_counts'], sampling_coverage=None,
            reset_intervals=p['reset_intervals'], invalid_intervals=p['invalid_intervals'])
    flags.append('CAPTURE_COMPLETENESS_UNKNOWN')
    return sorted(set(reasons)), sorted(set(flags)), coverage


def _numeric(row, policy):
    pre, post = row['phases']['PRE'], row['phases']['POST']
    m0, m1, mad = fraction(pre['median']), fraction(post['median']), fraction(pre['mad'])
    delta = m1-m0
    e = effect(m0, m1)
    z = abs(delta)/mad if mad else None
    block_effects, supporting = [], 0
    for raw in post['block_medians']:
        b = fraction(raw)
        be = effect(m0, b)
        agrees = (b-m0)*delta > 0 and be >= policy.min_effect
        supporting += int(agrees)
        block_effects.append(dict(effect=rational(be), same_direction=agrees))
    reasons = []
    if e < policy.min_effect or delta == 0:
        reasons.append('BELOW_EFFECT')
    if mad and z < policy.min_mad_effect:
        reasons.append('BELOW_MAD_EFFECT')
    if supporting < policy.persistence_blocks:
        reasons.append('PERSISTENCE_NOT_MET')
    if ((policy.direction == 'increase' and delta <= 0) or
            (policy.direction == 'decrease' and delta >= 0)):
        reasons.append('DIRECTION_NOT_MET')
    grade = sum(e >= cut for cut in policy.grade_thresholds) if not reasons else 0
    return dict(reference=rational(m0), analysis=rational(m1), delta=rational(delta),
        symmetric_effect=rational(e), reference_mad=rational(mad), mad_ratio=rational(z),
        zero_mad_fallback=mad == 0, reference_constant=pre['constant'], analysis_constant=post['constant'],
        supporting_post_blocks=supporting, post_block_effects=block_effects,
        direction='increase' if delta > 0 else 'decrease' if delta < 0 else 'unchanged',
        grade=grade, effective_grade=min(grade, 1) if row['basis']['definition']['ownership'] == 'remote' else grade), reasons


def evaluate_findings_v2(catalog, sidecar, units_context, detector_policy):
    """Validated sidecar -> descriptive local findings and quality evaluations only."""
    a = validate_sidecar_v2(sidecar, catalog, detector_policy, units_context)
    evaluations, findings, source_qa = [], [], []
    for source in a['source_qa']:
        availability = source['availability']
        code = ('SOURCE_NOT_COLLECTED_DECLARED' if availability['status'] == 'not_collected' else
                'SOURCE_UNKNOWN' if availability['status'] == 'unknown' else 'SOURCE_'+availability['status'].upper())
        source_qa.append(dict(rule_id='V2.QA.SCOPE', rule_version=FORMAT_VERSION,
            source_alias=source['source_alias'], availability=availability, reason_codes=[code],
            audit_refs=['source:'+source['source_alias']], absence_is_not_health=True))
    for row in a['series']:
        reasons, flags, coverage = _quality(row, detector_policy)
        derived = {}
        if not reasons:
            derived, reasons = _numeric(row, detector_policy)
            status = 'not_triggered' if reasons else 'triggered'
            if derived['zero_mad_fallback']:
                flags.append('ZERO_MAD_NATIVE_FALLBACK')
        else:
            status = 'not_assessable'
        base = dict(rule_id='V2.LA.NATIVE_SHIFT', rule_version=FORMAT_VERSION, family='R-LA',
            comparison_key=row['comparison_key'], entity=row['entity'], entity_key=row['entity_key'],
            operation=None, population=row['population'], phase_scope=['PRE', 'POST'],
            status=status, reason_codes=sorted(reasons or ['PERSISTENT_NATIVE_SHIFT']),
            derived_values=derived, quality_flags=sorted(set(flags)), coverage=coverage,
            fact_refs=row['source_fact_refs'], derived_refs=[row['observation_id']],
            semantic_basis_refs=[row['basis']['basis_id']], claim_level='DESCRIPTIVE_NATIVE',
            caveats=['observed_anomaly_not_cause', 'no_physical_or_protocol_inference'])
        evaluation = dict(**base, evaluation_id=identifier('evaluation-v2-', base))
        evaluations.append(evaluation)
        if status == 'triggered':
            claim = identifier('claim-v2-', dict(series=row['comparison_key'], recipe=row['recipe_sha256'],
                claim_type='observed_anomaly', fact_refs=row['source_fact_refs'], derived=derived))
            finding = dict(**base, claim_id=claim, claim_type='observed_anomaly',
                lineage=dict(evaluation_id=evaluation['evaluation_id'], observation_id=row['observation_id']))
            findings.append(dict(**finding, finding_id=identifier('finding-v2-', finding)))
        qa = dict(rule_id='V2.QA.SCOPE', rule_version=FORMAT_VERSION, family='R-QA',
            comparison_key=row['comparison_key'], fact_refs=row['source_fact_refs'],
            derived_refs=[row['observation_id']], quality_flags=sorted(set(flags)), coverage=coverage,
            local_eligibility='not_assessable' if status == 'not_assessable' else 'assessable',
            reason_codes=base['reason_codes'] if status == 'not_assessable' else ['QUALITY_MINIMUM_MET'])
        evaluations.append(dict(**qa, evaluation_id=identifier('evaluation-v2-', qa)))
    payload = dict(version=FORMAT_VERSION, engine_version='2.0.0-i1', input_origin='synthetic',
        catalog_sha256=catalog.catalog_sha256, sidecar_sha256=sidecar.document['analytical_sha256'],
        policy_sha256=digest(detector_policy.to_dict()), units_context_sha256=units_context.sha256,
        evaluations=sorted(evaluations, key=lambda r: r['evaluation_id']),
        findings=sorted(findings, key=lambda r: r['finding_id']), source_qa=source_qa,
        fault_family_hypothesis='unknown', mechanism_claim_status='not_established')
    return signed_document(payload, 'heuristic-findings-')


def validate_findings_v2(document, catalog, sidecar, units_context, detector_policy):
    require(document == evaluate_findings_v2(catalog, sidecar, units_context, detector_policy), 'V2_FINDINGS_REPLAY')
