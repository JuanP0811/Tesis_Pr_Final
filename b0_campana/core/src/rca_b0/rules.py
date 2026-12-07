"""Deterministic P7.2-A rule evaluation. No ranking, final selection, CLI or I/O."""
from collections import defaultdict
from importlib.resources import files
import json

from jsonschema import Draft202012Validator

from .correlation import correlate
from .errors import BundleError
from .fact_catalog import ValidatedFactCatalog, validate_catalog
from .predicates import evaluate_predicate
from .rule_models import (RULE_ENGINE_VERSION, RULE_RUN_VERSION, RuleEvaluation, RuleFinding,
                          clone, comparison_key, digest, finite, identifier, require)
from .rule_profiles import validate_profiles
from .semantic_registry import SemanticRegistry

RULE_RUN_SCHEMA = json.loads(files('rca_b0').joinpath('resources/rule-run.schema.json').read_text(encoding='utf-8'))
RULE_RUN_SCHEMA_SHA256 = digest(RULE_RUN_SCHEMA)

# R-IM.O relates an observed change/failure to L3; context, contrast and impact
# findings are not themselves deterioration detectors (T01).
IMPACT_ANCHOR_VARIANTS = frozenset({('R-LA', 'N'), ('R-LA', 'S'), ('R-CF', 'E'), ('R-CF', 'D')})


def _groups(facts, statistics):
    result = defaultdict(lambda: defaultdict(list))
    for f in facts:
        if f['statistic'] in statistics:
            result[comparison_key(f)][f['phase']].append(f)
    return result


def _pair(parts):
    if len(parts.get('PRE', [])) != 1 or len(parts.get('POST', [])) != 1:
        return None, None
    return parts['PRE'][0], parts['POST'][0]


def _coverage(fact, params, registry, *, status_counts=False, phase=None):
    reasons = []
    if fact is None:
        return ['MISSING_ANALYSIS' if phase == 'POST' else 'MISSING_REFERENCE']
    if status_counts:
        status = fact['value'].get('status')
        if not status:
            return ['FUNCTIONAL_SEMANTICS_UNVERIFIED']
        n, valid = status['records'], status['known_raw_status_values']
    else:
        scope = fact['scopes'][0]
        n, valid = scope['n_rows'], scope['n_valid']
    if n == 0:
        return ['MISSING_REFERENCE' if fact['phase'] == 'PRE' else 'MISSING_ANALYSIS']
    if valid < params['min_valid_samples'] or not n or valid/n < params['min_valid_fraction']:
        reasons.append('INSUFFICIENT_VALID_SAMPLES')
    if params['coverage_basis'] == 'captured_second_bins':
        bins = fact['value'].get('temporal_coverage', {}).get('valid_value_second_bins')
        if bins is None:
            reasons.append('COVERAGE_UNVERIFIED')
        elif bins < params['min_observed_second_bins']:
            reasons.append('INSUFFICIENT_OBSERVED_BINS')
    else:
        proof = registry.lookup('comparability', comparison_key(fact))
        if not proof or proof['payload']['population_basis'] != 'captured_records':
            reasons.append('COVERAGE_UNVERIFIED')
    return reasons


def _change(pre, post, params, registry):
    reasons = _coverage(pre, params, registry) + _coverage(post, params, registry, phase='POST')
    if pre is None or post is None:
        return reasons, None, {}
    if comparison_key(pre) != comparison_key(post):
        reasons.append('POPULATION_MISMATCH')
    if not registry.comparable(pre):
        reasons.append('NATIVE_COMPARABILITY_UNVERIFIED')
    if params['reference_guard'] == 'physical_floor' and not(registry.physical(pre) and registry.physical(post)):
        reasons.append('PHYSICAL_UNIT_UNVERIFIED')
    if 'MISSING_REFERENCE' in reasons or 'MISSING_ANALYSIS' in reasons:
        return sorted(set(reasons)), None, {}
    s = params['statistic']
    a, b = pre['value']['statistics'].get(s), post['value']['statistics'].get(s)
    sigma = pre['value']['statistics'].get('std_ddof0')
    if not all(finite(x) for x in (a, b, sigma)):
        reasons.append('NONFINITE_DERIVATION')
    else:
        if a == 0:
            reasons.append('ZERO_REFERENCE_LEVEL')
        if sigma <= 0:
            reasons.append('ZERO_REFERENCE_DISPERSION')
    if reasons:
        return sorted(set(reasons)), None, {}
    delta = b-a
    r, z = delta/abs(a), delta/sigma
    if not all(finite(x) for x in (delta, r, z)):
        return ['NONFINITE_DERIVATION'], None, {}
    direction = params['direction']
    sign = delta > 0 if direction == 'increase' else delta < 0 if direction == 'decrease' else delta != 0
    triggered = sign and abs(r) >= params['min_relative_effect'] and abs(z) >= params['min_standardized_effect']
    if params['reference_guard'] == 'physical_floor':
        triggered = triggered and abs(delta) >= params['min_absolute_effect']
    return [], triggered, dict(reference=a, analysis=b, delta=delta, relative_change=r, standardized_change=z,
                              reference_std_ddof0=sigma, statistic=s, direction=direction)


def _entity_scope(registry, fact=None, link=None):
    return dict(entity=registry.resolve(fact['source_alias'], fact['entity']) if fact else None,
        operation=fact['operation'] if fact else link['operation'] if link else None,
        population=fact['population'] if fact else 'source_or_relation',
        link_ref=link['link_id'] if link else None)


def _evaluate(catalog, config, ordered, incomplete, config_hash, registry):
    doc, audit = catalog.document, catalog.audit
    facts = {f['fact_id']: f for f in doc['facts']}
    links, relation_limits = correlate(catalog, registry)
    groups = _groups(facts.values(), {'distribution_summary'})
    functional = _groups(facts.values(), {'distribution_summary', 'text_record_summary'})
    evaluations, findings = [], []
    provenance = dict(rule_engine_version=RULE_ENGINE_VERSION, catalog_sha256=catalog.catalog_sha256,
        manifest_sha256=doc['manifest_sha256'], registry_sha256=registry.sha256, schema_sha256=RULE_RUN_SCHEMA_SHA256)

    def emit(p, key, refs, reasons=(), triggered=None, value=None, claim=None, function='none', fact=None, link=None, premise_refs=()):
        refs = tuple(sorted(set(refs)))
        require(set(refs) <= set(facts), 'RULE_FACT_REFERENCE')
        reasons = tuple(sorted(set(reasons)))
        checked = ['input_integrity', 'profile_complete']
        if not reasons:
            if p['family'] in ('R-LA', 'R-PS', 'R-HC'):
                checked += ['sample_coverage', 'native_comparability']
            if p['family'] == 'R-LA' and p['variant'] == 'S':
                checked += ['measurement_semantics', 'own_observation_scope']
            if p['family'] == 'R-PS' or p['parameters'].get('reference_guard') == 'physical_floor' or p['parameters'].get('require_physical_unit'):
                checked += ['physical_unit']
            if p['family'] == 'R-CF':
                checked += ['functional_semantics', 'status_coding_coverage']
            if p['family'] == 'R-IM':
                checked += ['observed_parent_child' if p['variant'] == 'C' else 'supported_dependency_and_anchor']
            if p['family'] == 'R-PS':
                checked += ['roles_and_pair_population', 'pairing_coverage']
            if p['family'] == 'R-HC':
                checked += ['scoped_refutation_contract']
        checks = tuple([dict(requirement=x, passed=True) for x in checked] + [dict(requirement=x, passed=False) for x in reasons])
        proof_refs = set(link['proof_refs'] if link else [])
        for ref in refs:
            for kind in ('comparability', 'measurement', 'protocol'):
                entry = registry.lookup(kind, comparison_key(facts[ref]))
                if entry:
                    proof_refs.update(entry['proof_refs'])
            roles_entry = registry.lookup('roles', facts[ref]['source_alias'])
            if roles_entry:
                proof_refs.update(roles_entry['proof_refs'])
        if p['family'] == 'R-HC' and p['parameters'].get('target_rule_id'):
            entry = registry.lookup('hypothesis', (key, p['parameters']['hypothesis_id']))
            if entry:
                proof_refs.update(entry['proof_refs'])
        finding_refs = ()
        if triggered is True and not reasons:
            f = RuleFinding(p['rule_id'], p['family'], p['variant'], 'recorded', claim,
                _entity_scope(registry, fact, link), refs,
                tuple(sorted('source:'+s['alias'] for s in audit['sources'])) if p['family'] == 'R-QA' else (),
                checks, None, ('no_root_cause_or_physical_mechanism_selected',), function, key, config_hash,
                dict(**provenance, profile_sha256=digest(p), scoped_semantic_proof_refs=sorted(proof_refs)), value or {},
                tuple(sorted(set(premise_refs) | {'rule_assumption:'+p['rule_id']}))).to_dict()
            findings.append(f)
            finding_refs = (f['finding_id'],)
        outcome = 'blocked_data' if reasons else 'triggered' if triggered else 'not_triggered'
        evaluations.append(RuleEvaluation(p['rule_id'], p['family'], p['variant'], key,
            'not_assessable' if reasons else 'assessable', outcome, reasons, checks, refs, finding_refs, value or {}).to_dict())

    for p in ordered:
        pid, family, variant, params = p['rule_id'], p['family'], p['variant'], p['parameters']
        if not p['enabled'] or pid in incomplete:
            reason = 'RULE_DISABLED' if not p['enabled'] else 'CONFIG_INCOMPLETE'
            evaluations.append(RuleEvaluation(pid, family, variant, 'configuration', 'not_assessable',
                'skipped_disabled' if not p['enabled'] else 'skipped_optional', (reason,),
                (dict(requirement=reason, passed=False),), (), (), dict(missing_parameters=incomplete.get(pid, []))).to_dict())
            continue
        if family == 'R-LA':
            jobs = [(key, parts) for key, parts in sorted(groups.items()) if
                    next(iter(parts.values()))[0]['population'] not in ('paired_client', 'paired_server', 'paired_gap')]
            for key, parts in jobs:
                pre, post = _pair(parts)
                refs = [f['fact_id'] for xs in parts.values() for f in xs]
                reasons, triggered, value = _change(pre, post, params, registry)
                example = post or pre or next(iter(parts.values()))[0]
                if variant == 'S':
                    entry = registry.lookup('measurement', key)
                    if not entry:
                        reasons.append('METRIC_KIND_UNVERIFIED')
                    else:
                        semantics = entry['payload']
                        if semantics['metric_kind'] == 'counter':
                            reasons.append('COUNTER_ACTIVITY_NOT_ESTABLISHED')
                        elif semantics['metric_kind'] not in ('gauge', 'rate', 'quantile_series', 'duration'):
                            reasons.append('METRIC_KIND_UNVERIFIED')
                        if semantics['ownership'] != 'own' or semantics['owner_kind'] != 'service' or semantics['purpose'] not in ('resource', 'business'):
                            reasons.append('OWN_MEASUREMENT_UNVERIFIED')
                    if example['source'] == 'traces' and (example['population'] != 'server_total' or not registry.roles_verified(example['source_alias'])):
                        reasons.append('ROLES_UNVERIFIED')
                emit(p, key, refs, reasons, triggered, value,
                     'native_signal_change_observed' if variant == 'N' else 'local_observable_anomaly',
                     'none' if variant == 'N' else 'local_support', fact=example)
            if not jobs:
                emit(p, 'no_matching_scope', [], ['NO_MATCHING_FACTS'])
        elif family == 'R-CF':
            jobs = [(key, parts) for key, parts in sorted(functional.items()) if
                    next(iter(parts.values()))[0]['source'] in ('traces', 'logs') and
                    next(iter(parts.values()))[0]['population'] not in ('paired_client', 'paired_server', 'paired_gap')]
            for key, parts in jobs:
                pre, post = _pair(parts)
                if post is None and len(parts.get('POST', [])) == 1:
                    post = parts['POST'][0]
                example = post or pre or next(iter(parts.values()))[0]
                refs = [f['fact_id'] for xs in parts.values() for f in xs]
                reasons = []
                protocol = registry.lookup('protocol', key)
                if not protocol:
                    reasons.append('STATUS_PROTOCOL_UNVERIFIED')
                elif example['source'] != 'traces':
                    reasons.append('FUNCTIONAL_SEMANTICS_UNVERIFIED')
                else:
                    meta = protocol['payload']
                    descriptor = registry.descriptors[example['source_alias']]
                    if meta['attribute'] != descriptor['column_map']['status'] or meta['purpose'] != 'business' or example['filters'].get('purpose') in ('telemetry_export', 'health_check'):
                        reasons.append('FUNCTIONAL_SEMANTICS_UNVERIFIED')
                    if meta['perspective'] != 'unknown' and example['filters'].get('role') != meta['perspective'].upper():
                        reasons.append('STATUS_PERSPECTIVE_MISMATCH')
                reasons += _coverage(post, params, registry, status_counts=True, phase='POST')
                if variant == 'D':
                    reasons += _coverage(pre, params, registry, status_counts=True)
                    if not registry.comparable(example):
                        reasons.append('NATIVE_COMPARABILITY_UNVERIFIED')
                if protocol:
                    for observed in ([post] if variant == 'E' else [pre, post]):
                        if observed and 'status' in observed['value']:
                            status = observed['value']['status']
                            classified = sum(n for code, n in status['raw_status_counts'].items()
                                if protocol['payload']['mapping'].get(code) in ('success', 'functional_failure', 'communication_failure'))
                            if classified < params['min_valid_samples'] or not status['records'] or classified/status['records'] < params['min_valid_fraction']:
                                reasons.append('STATUS_CODING_UNVERIFIED')
                if reasons:
                    emit(p, key, refs, reasons, fact=example)
                    continue
                mapping = protocol['payload']['mapping']
                def failure_count(f):
                    return sum(n for code, n in f['value']['status']['raw_status_counts'].items()
                               if mapping.get(code) in ('functional_failure', 'communication_failure'))
                after = failure_count(post)
                before = failure_count(pre) if variant == 'D' else None
                value = dict(captured_failure_records=after, reference_failure_records=before,
                    protocol=protocol['payload']['protocol'], record_scope='captured_records_not_unique_incidents',
                    unknown_or_missing_status_records=post['value']['status']['records']-sum(n for code, n in post['value']['status']['raw_status_counts'].items()
                        if mapping.get(code) in ('success', 'functional_failure', 'communication_failure')))
                triggered = after > 0 if variant == 'E' else after-before >= params['min_failure_record_increase']
                if variant == 'D':
                    value['record_count_delta'] = after-before
                value['observable_classes'] = sorted({mapping[c] for c, n in post['value']['status']['raw_status_counts'].items()
                    if n and mapping.get(c) in ('communication_failure', 'functional_failure')})
                emit(p, key, refs, (), triggered, value,
                    'functional_failure_observed' if variant == 'E' else 'captured_failure_record_count_increased',
                    'corroboration', fact=example)
            if not jobs:
                emit(p, 'no_matching_scope', [], ['NO_MATCHING_FACTS'])
        elif family == 'R-IM':
            # Change/failure anchors describe analysis, not a PRE-only interaction.
            candidates = [l for l in links if l['level'] == (2 if variant == 'C' else 3)
                          and (variant == 'C' or l['phase'] == 'POST')]
            for link in candidates:
                refs = list(link['fact_refs'])
                if variant == 'C':
                    emit(p, link['scope_key'], refs, (), True, dict(link_ref=link['link_id'], relation_level=2),
                         'parent_child_cooccurrence_context', 'none', link=link)
                    continue
                if link['detail']['parent_phase'] != link['detail']['child_phase'] or link['detail']['parent_phase'] not in ('PRE', 'POST'):
                    emit(p, link['scope_key'], refs, ['RELATION_PHASE_MISMATCH'], link=link)
                    continue
                matches, complete_negative, blocked = [], False, False
                supported_anchor_seen = False
                sides = ('parent', 'child') if params['anchor_endpoint'] == 'either' else (params['anchor_endpoint'],)
                endpoints = [link[side] for side in sides]
                for e in evaluations:
                    if e['rule_id'] not in params['anchor_rule_ids']:
                        continue
                    if (e['family'], e['variant']) not in IMPACT_ANCHOR_VARIANTS:
                        continue
                    supported_anchor_seen = True
                    anchor_facts = [facts[x] for x in e['factual_refs']]
                    matching = []
                    for fact in anchor_facts:
                        owner = registry.resolve(fact['source_alias'], fact['entity'])
                        if owner and fact['operation'] == link['operation'] and any(end and (
                            owner['local_key'] == end['local_key'] or owner['canonical_key'] is not None and owner['canonical_key'] == end['canonical_key']) for end in endpoints):
                            matching.append(fact)
                    if not any(f['phase'] == 'POST' for f in matching):
                        continue
                    refs += [f['fact_id'] for f in matching]
                    if e['eligibility'] == 'not_assessable':
                        blocked = True
                    elif e['outcome'] == 'not_triggered':
                        complete_negative = True
                    elif e['outcome'] == 'triggered':
                        matches += e['finding_refs']
                if matches or complete_negative:
                    reasons = []
                elif not supported_anchor_seen:
                    reasons = ['ANCHOR_SEMANTICS_UNSUPPORTED']
                else:
                    reasons = ['DEPENDENCY_NOT_ASSESSABLE' if blocked else 'IDENTITY_OR_OPERATION_UNRESOLVED']
                emit(p, link['scope_key'], refs, reasons, bool(matches), dict(link_ref=link['link_id'], relation_level=3),
                    'associated_operational_impact', 'impact', link=link, premise_refs=matches)
            if not candidates:
                trace_audit = next((s for s in audit['sources'] if s['source'] == 'traces'), {})
                no_edges = trace_audit.get('details', {}).get('observed_parent_child_links') == 0
                emit(p, 'no_relation', [], [] if variant == 'C' and no_edges else ['RELATION_UNVERIFIED'], False,
                     dict(captured_links=0) if no_edges else {})
        elif family == 'R-PS':
            pairs = defaultdict(dict)
            for link in links:
                if link['level'] == 4:
                    pairs[link['scope_key']][link['phase']] = link
            for key, pair_parts in sorted(pairs.items()):
                refs = sorted({ref for l in pair_parts.values() for ref in l['fact_refs']})
                reasons, counts = [], {}
                if params['pairing_coverage_scope'] != 'source_phase':
                    reasons.append('PAIRING_COVERAGE_SCOPE_UNAVAILABLE')
                for phase in ('PRE', 'POST'):
                    link = pair_parts.get(phase)
                    if not link:
                        reasons.append('PAIRING_AMBIGUOUS')
                        continue
                    coverage = link['detail']['coverage']
                    if coverage is None or coverage['paired_fraction'] is None:
                        reasons.append('PAIRING_COVERAGE_UNKNOWN')
                    elif coverage['paired_fraction'] < params['min_paired_fraction']:
                        reasons.append('INSUFFICIENT_PAIRED_COVERAGE')
                    counts[phase] = link['detail']['valid_pairs']
                if reasons:
                    emit(p, key, refs, reasons, value=dict(valid_pairs=counts))
                    continue
                cp, sp = [facts[pair_parts[phase]['detail']['client_fact']] for phase in ('PRE', 'POST')], [facts[pair_parts[phase]['detail']['server_fact']] for phase in ('PRE', 'POST')]
                four = cp + sp
                if not all(registry.physical(f) for f in four) or len({f['unit']['unit'] for f in four}) != 1:
                    reasons.append('DURATION_UNIT_UNVERIFIED')
                if variant == 'paired_gap_change':
                    gs = [pair_parts[phase]['detail']['gap_fact'] for phase in ('PRE', 'POST')]
                    if any(g is None for g in gs):
                        reasons.append('GAP_FACT_MISSING')
                        emit(p, key, refs, reasons)
                        continue
                    gaps = [facts[g] for g in gs]
                    if not all(registry.physical(f) for f in gaps):
                        reasons.append('DURATION_UNIT_UNVERIFIED')
                    blocked, triggered, value = _change(gaps[0], gaps[1], params, registry)
                    reasons += blocked
                else:
                    blocked, changed, value = _change(cp[0], cp[1], params, registry)
                    reasons += blocked + _coverage(sp[0], params, registry) + _coverage(sp[1], params, registry)
                    if not registry.comparable(sp[0]):
                        reasons.append('NATIVE_COMPARABILITY_UNVERIFIED')
                    a, b = (f['value']['statistics'][params['statistic']] for f in sp)
                    if not finite(a) or not finite(b):
                        reasons.append('NONFINITE_DERIVATION')
                        stable = None
                    else:
                        stable = abs(b-a) <= params['equivalence_tolerance']
                    value['server_equivalent'] = stable
                    triggered = changed and stable
                emit(p, key, refs, reasons, triggered, dict(**value, valid_pairs=counts,
                    pairing_coverage_scope='source_phase_not_operation_capture'),
                     'perspective_mismatch_observed', 'corroboration', fact=cp[1], link=pair_parts['POST'])
            if not pairs:
                aliases = [s['alias'] for s in audit['sources'] if s['source'] == 'traces']
                reason = 'ROLES_UNVERIFIED' if not any(registry.roles_verified(a) for a in aliases) else 'PAIRING_UNVERIFIED'
                extra = [x['reason_code'] for x in relation_limits]
                emit(p, 'no_verified_pairing', [], [reason]+extra, value=dict(pairs_verified=None))
        elif family == 'R-HC':
            for key, parts in sorted(groups.items()):
                pre, post = _pair(parts)
                refs = [f['fact_id'] for xs in parts.values() for f in xs]
                example = post or pre or next(iter(parts.values()))[0]
                reasons = _coverage(pre, params, registry) + _coverage(post, params, registry, phase='POST')
                if not registry.comparable(example):
                    reasons.append('NATIVE_COMPARABILITY_UNVERIFIED')
                if params['require_physical_unit'] and not(registry.physical(example)):
                    reasons.append('PHYSICAL_UNIT_UNVERIFIED')
                target = params.get('target_rule_id')
                contract = registry.lookup('hypothesis', (key, params['hypothesis_id'])) if target else None
                if target and (not contract or contract['payload']['refutation_sha256'] != digest(params['predicate']) or
                               contract['payload']['target_rule_id'] != target or contract['payload']['premise_id'] != params['premise_id'] or
                               contract['payload']['target_premise_id'] != 'rule_assumption:'+target):
                    reasons.append('HYPOTHESIS_UNSPECIFIED')
                truth = evaluate_predicate(params['predicate'], dict(pre=pre, post=post))
                if truth is None:
                    reasons.append('NO_COMPARABLE_REFUTATION')
                value = dict(hypothesis_id=params['hypothesis_id'], premise_id=params['premise_id'],
                    refutation_predicate=params['predicate'], predicate_truth=truth,
                    hypothesis_definition=dict(op='not', item=params['predicate']) if variant == 'refutation' else params['predicate'], target_rule_id=target,
                    target_premise_id=contract['payload']['target_premise_id'] if contract else None,
                    material_contradiction=variant == 'refutation')
                emit(p, key, refs, reasons, truth, value,
                    'weakens_scoped_hypothesis' if variant == 'refutation' else 'supports_scoped_alternative',
                    'contradiction' if variant == 'refutation' else 'corroboration', fact=example)
            if not groups:
                emit(p, 'no_hypothesis_scope', [], ['HYPOTHESIS_UNSPECIFIED'])
        elif family == 'R-QA':
            issues = []
            dims = params['dimensions']
            if 'availability' in dims:
                issues += [dict(reason='SOURCE_NOT_AVAILABLE', source_alias=s['alias'], availability=s['availability'])
                           for s in audit['sources'] if s['availability']['status'] not in ('available', 'partial')]
            if 'input_quality' in dims:
                issues += [dict(reason=q['code'], issue_ref=q['issue_id']) for q in doc['quality_issues']]
            if 'rule_eligibility' in dims:
                issues += [dict(reason=reason, evaluation_ref=e['evaluation_id']) for e in evaluations
                           if e['eligibility'] == 'not_assessable' for reason in e['reason_codes']]
                issues += relation_limits
                issues += [dict(reason='CLAIM_PREMISE_REFUTED', **x) for x in audit_findings(findings, evaluations, set(facts))]
            emit(p, 'quality', [], (), bool(issues), dict(issues=sorted(issues, key=digest)), 'quality_or_scope_limitation', 'quality')

    invalidations = audit_findings(findings, evaluations, set(facts))
    entities = [registry.resolve(alias, name) for alias, kind, name in sorted(registry.observed)]
    analytical = dict(rule_engine_version=RULE_ENGINE_VERSION, catalog_sha256=catalog.catalog_sha256,
        manifest_sha256=doc['manifest_sha256'], configuration_sha256=config_hash, registry_sha256=registry.sha256,
        entities=entities, correlations=links, correlation_limitations=relation_limits,
        evaluations=sorted(evaluations, key=lambda e: e['evaluation_id']),
        findings=sorted(findings, key=lambda f: f['finding_id']), invalidations=invalidations)
    result = dict(rule_run_version=RULE_RUN_VERSION, analytical=analytical,
        audit=dict(input_analytical_sha256=catalog.input_analytical_sha256,
            exact_fact_duplicates_ignored=catalog.exact_duplicates_ignored, purpose=config['purpose'],
            configuration_complete=not incomplete, isolation='OS_ISOLATION_NOT_VERIFIED',
            diagnostic_execution=False, llm_calls=0, llm_tokens=0))
    validate_rule_run(result)
    return result


def audit_findings(findings, evaluations, fact_ids):
    """Independent reference/ID audit, with finite transitive invalidation of used premises."""
    by_id = {f['finding_id']: f for f in findings}
    require(len(by_id) == len(findings), 'RULE_DUPLICATE_FINDING')
    for f in findings:
        require(f['finding_id'] == identifier('finding-', {k: v for k, v in f.items() if k != 'finding_id'}), 'RULE_FINDING_HASH')
        require(set(f['factual_refs']) <= fact_ids, 'RULE_FACT_REFERENCE')
    for e in evaluations:
        require(set(e['finding_refs']) <= set(by_id), 'RULE_FINDING_REFERENCE')
        require(e['evaluation_id'] == identifier('evaluation-', {k: v for k, v in e.items() if k != 'evaluation_id'}), 'RULE_EVALUATION_HASH')
    invalid = {}
    for refutation in findings:
        value = refutation['value']
        if refutation['family'] != 'R-HC' or not value.get('material_contradiction') or not value.get('target_rule_id'):
            continue
        for target in findings:
            if target['rule_id'] == value['target_rule_id'] and target['scope_key'] == refutation['scope_key'] and value['target_premise_id'] in target['premise_refs']:
                invalid.setdefault(target['finding_id'], set()).add(refutation['finding_id'])
    pending = set(by_id)
    while pending:
        ready = sorted(k for k in pending if not set(by_id[k]['premise_refs']) & pending)
        require(bool(ready), 'RULE_PREMISE_CYCLE')
        for key in ready:
            inherited = set().union(*(invalid.get(p, set()) for p in by_id[key]['premise_refs']))
            if inherited:
                invalid.setdefault(key, set()).update(inherited)
            pending.remove(key)
    return [dict(finding_id=k, status='invalidated', contradiction_refs=sorted(refs)) for k, refs in sorted(invalid.items())]


def validate_rule_run(result):
    require(not list(Draft202012Validator(RULE_RUN_SCHEMA).iter_errors(result)), 'RULE_RUN_SCHEMA')
    forbidden = {'selected_service', 'candidate_services', 'ranking', 'fault_family', 'mechanism_claim_status', 'diagnosis'}
    def check(obj):
        if isinstance(obj, dict):
            require(not forbidden & set(obj), 'RULE_LATER_STAGE_FIELD')
            for value in obj.values():
                check(value)
        elif isinstance(obj, list):
            for value in obj:
                check(value)
    check(result)
    a = result['analytical']
    findings = {f['finding_id']: f for f in a['findings']}
    require(len(findings) == len(a['findings']), 'RULE_DUPLICATE_FINDING')
    links = {l['link_id']: l for l in a['correlations']}
    require(len(links) == len(a['correlations']), 'RULE_DUPLICATE_LINK')
    for link in a['correlations']:
        require(link['link_id'] == identifier('link-', {k: v for k, v in link.items() if k != 'link_id'}), 'RULE_LINK_HASH')
        require(link['level'] < 3 or bool(link['proof_refs']), 'RULE_LINK_PROOF_REQUIRED')
    for e in a['evaluations']:
        require((e['outcome'] in ('triggered', 'not_triggered')) == (e['eligibility'] == 'assessable'), 'RULE_EVALUATION_STATE')
        require(bool(e['finding_refs']) == (e['outcome'] == 'triggered'), 'RULE_EVALUATION_STATE')
        require(e['eligibility'] != 'not_assessable' or bool(e['reason_codes']), 'RULE_EVALUATION_STATE')
        for ref in e['finding_refs']:
            require(ref in findings and findings[ref]['rule_id'] == e['rule_id'] and findings[ref]['scope_key'] == e['scope_key'] and
                    set(findings[ref]['factual_refs']) <= set(e['factual_refs']), 'RULE_FINDING_REFERENCE')
    require(set(findings) == {ref for e in a['evaluations'] for ref in e['finding_refs']}, 'RULE_FINDING_REFERENCE')
    for f in a['findings']:
        require(f['finding_id'] == identifier('finding-', {k: v for k, v in f.items() if k != 'finding_id'}), 'RULE_FINDING_HASH')
        require(f['config_hash'] == a['configuration_sha256'] and f['provenance']['registry_sha256'] == a['registry_sha256'] and
                f['provenance']['catalog_sha256'] == a['catalog_sha256'], 'RULE_FINDING_PROVENANCE')
        require(f['entity_scope']['link_ref'] is None or f['entity_scope']['link_ref'] in links, 'RULE_LINK_REFERENCE')
    for x in a['invalidations']:
        require(x['finding_id'] in findings and all(ref in findings and findings[ref]['support_function'] == 'contradiction' for ref in x['contradiction_refs']), 'RULE_INVALIDATION_REFERENCE')
    factual_ids = {ref for e in a['evaluations'] for ref in e['factual_refs']}
    require(audit_findings(a['findings'], a['evaluations'], factual_ids) == a['invalidations'], 'RULE_INVALIDATION_REFERENCE')
    clone(result)


def _run_catalog(catalog, configuration, semantic_registry, input_origin):
    try:
        config, ordered, incomplete, config_hash = validate_profiles(configuration, input_origin=input_origin)
        registry = SemanticRegistry(semantic_registry, catalog, input_origin=input_origin)
        return _evaluate(catalog, config, ordered, incomplete, config_hash, registry)
    except BundleError:
        raise
    except (KeyError, TypeError, ValueError, OverflowError, RecursionError, AttributeError) as exc:
        raise BundleError('RULE_INPUT_OR_CONFIG_INVALID') from exc


def evaluate_catalog(catalog, configuration, semantic_registry, *, input_origin):
    """Consume a byte-validated catalog without discarding its original transport hash."""
    require(isinstance(catalog, ValidatedFactCatalog), 'FACT_CATALOG_TYPE')
    require(digest(catalog.document) == catalog.catalog_sha256, 'FACT_CATALOG_HASH')
    verified = validate_catalog(json.loads(catalog.original_document_json), catalog.audit, catalog.manifest_bytes)
    require(verified.catalog_sha256 == catalog.catalog_sha256 and verified.input_analytical_sha256 == catalog.input_analytical_sha256,
            'FACT_CATALOG_HASH')
    return _run_catalog(verified, configuration, semantic_registry, input_origin)


def evaluate_rules(document, audit, manifest_bytes, configuration, semantic_registry, *, input_origin):
    """In-memory Hito-1 boundary: factual extractor output -> intermediate findings."""
    catalog = validate_catalog(document, audit, manifest_bytes)
    return _run_catalog(catalog, configuration, semantic_registry, input_origin)
