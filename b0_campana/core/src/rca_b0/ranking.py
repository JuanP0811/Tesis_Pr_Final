"""P7.2-B: pure, sufficiency-gated intermediate decisions, never final exports."""
from collections import defaultdict
from importlib.resources import files
import json

from jsonschema import Draft202012Validator

from .decision_input import verify_contracts, verify_input
from .errors import BundleError
from .predicates import evaluate_predicate
from .ranking_policy import GROUPS, REASONS, STRATEGY, validate_policy
from .rule_models import clone, comparison_key, digest, identifier, require
from .rule_profiles import validate_profiles

DECISION_ENGINE_VERSION = '0.1.0-p72b'
DECISION_VERSION = '1.0.0'
DECISION_SCHEMA = json.loads(files('rca_b0').joinpath('resources/ranking-decision.schema.json').read_text(encoding='utf-8'))
DECISION_SCHEMA_SHA256 = digest(DECISION_SCHEMA)


def _classify(finding):
    family, variant = finding['family'], finding['variant']
    if family == 'R-LA':
        return 'local' if variant == 'S' else 'context'
    if family == 'R-CF':
        return 'functional'
    if family == 'R-PS':
        return 'rpc'
    if family == 'R-HC':
        return 'contradiction' if variant == 'refutation' else 'alternative'
    return 'quality' if family == 'R-QA' else 'relational'


def _claim_key(f, profiles):
    # Exact population/recipe and meaning, not effect magnitude or rule multiplicity.
    return digest(dict(scope=f['scope_key'], entity_scope=f['entity_scope'], family=f['family'],
        variant=f['variant'], claim_type=f['claim_type'], value=f['value'],
        fact_refs=sorted(f['factual_refs']), function=f['support_function'],
        predicate_recipe=profiles[f['rule_id']]['parameters'],
        used_premises=sorted(r for r in f['premise_refs'] if not r.startswith('rule_assumption:'))))


def _group(layer, key, members, reason, *, proofs=(), independence='independence_unknown'):
    row = dict(layer=layer, key=key, member_refs=sorted(set(members)), input_count=len(members),
        unique_count=1, reason=reason, proof_refs=sorted(set(proofs)), independence_status=independence)
    return dict(group_id=identifier('dedup-', row), **row)


def _condition(name, state, reason, refs):
    return dict(condition=name, state=state, reason=reason, refs=sorted(set(refs)))


def _compute(run, policy, policy_sha, catalog, registry, documents, profiles):
    a = run['analytical']
    facts = {f['fact_id']: f for f in catalog.document['facts']}
    findings = {f['finding_id']: f for f in a['findings']}
    invalid = {x['finding_id'] for x in a['invalidations']}
    active = {k: f for k, f in findings.items() if k not in invalid}
    evaluations = {ref: e for e in a['evaluations'] for ref in e['finding_refs']}
    links = {l['link_id']: l for l in a['correlations']}
    by_fact, by_claim, by_capture, by_contradiction = defaultdict(list), defaultdict(list), defaultdict(list), defaultdict(list)
    for ref, f in sorted(active.items()):
        by_claim[_claim_key(f, profiles)].append(ref)
        for fact_id in f['factual_refs']:
            by_fact[fact_id].append(ref)
        capture_key = digest(sorted({(facts[k]['source'], facts[k]['source_alias'], facts[k]['source_sha256'])
                                     for k in f['factual_refs']}))
        by_capture[capture_key].append(ref)
        if f['family'] == 'R-HC' and f['value']['material_contradiction']:
            v = f['value']
            by_contradiction[digest([v['hypothesis_id'], v['target_premise_id'] or v['premise_id'], f['scope_key']])].append(ref)
    groups = [_group('fact', k, v, 'same_fact_not_additional_support') for k, v in sorted(by_fact.items())]
    groups += [_group('claim', k, v, 'same_assertion_population_and_meaning') for k, v in sorted(by_claim.items())]
    groups += [_group('provenance', k, v, 'capture_identity_not_statistical_independence') for k, v in sorted(by_capture.items())]
    groups += [_group('contradiction', k, v, 'one_necessary_premise_not_multiple_penalties') for k, v in sorted(by_contradiction.items())]
    event_members, event_proofs, bridged = defaultdict(set), defaultdict(set), set()
    for proof_ref, doc in sorted(documents.items()):
        if doc['kind'] != 'event_population_bridge':
            continue
        k = doc['event_identity_sha256']
        event_members[k].update(doc['fact_refs'])
        event_proofs[k].add(proof_ref)
        bridged.update(doc['fact_refs'])
    # A population cannot be assigned to two different complete single attempts.
    assigned = {}
    for key, members in sorted(event_members.items()):
        for ref in members:
            require(ref not in assigned or assigned[ref] == key, 'DECISION_EVENT_BRIDGE_CONFLICT')
            assigned[ref] = key
        groups.append(_group('event', key, sorted(members), 'receipt_bound_complete_attempt_population',
                             proofs=event_proofs[key], independence='same_event_not_independent_votes'))

    candidates = {}
    for entity in a['entities']:
        key = entity['canonical_key'] if entity['status'] == 'verified' else entity['local_key']
        if key not in candidates:
            candidates[key] = dict(candidate_id=key, service_key=entity['canonical_key'],
                display_name=entity['canonical_name'] or entity['raw_name'], identity_status=entity['status'],
                entity_refs=[], finding_refs=[], excluded_finding_refs=[], correlation_refs=[],
                factual_refs=[], proof_refs=[], support_classes=[], caveats=[], witnesses=[],
                conditions=[], sufficient=False, priority_group='observed_only', tie_group='observed_only',
                serialization_index=0, selection_status='insufficient')
        candidates[key]['entity_refs'].append(entity['local_key'])
        candidates[key]['proof_refs'] += entity['proof_refs']
    def entity_key(entity):
        return entity['canonical_key'] if entity['status'] == 'verified' else entity['local_key']
    for ref, f in findings.items():
        entity = f['entity_scope']['entity']
        owners = {entity_key(entity)} if entity else set()
        link = links.get(f['entity_scope']['link_ref'])
        if link:
            owners |= {entity_key(link[side]) for side in ('parent', 'child') if link[side]}
        for key in sorted(owners):
            row = candidates[key]
            row['excluded_finding_refs' if ref in invalid else 'finding_refs'].append(ref)
    for link in a['correlations']:
        for side in ('parent', 'child'):
            if link[side]:
                candidates[entity_key(link[side])]['correlation_refs'].append(link['link_id'])

    def closure(refs):
        found, pending = set(), list(refs)
        while pending:
            ref = pending.pop()
            if ref in found:
                continue
            found.add(ref)
            if ref in findings:
                f = findings[ref]
                pending += f['factual_refs'] + f['premise_refs'] + f['audit_refs']
                pending += f['provenance']['scoped_semantic_proof_refs']
                pending.append(evaluations[ref]['evaluation_id'])
                if f['entity_scope']['entity']:
                    pending += f['entity_scope']['entity']['proof_refs']
                    pending.append(f['entity_scope']['entity']['local_key'])
                if f['entity_scope']['link_ref']:
                    pending.append(f['entity_scope']['link_ref'])
            elif ref in links:
                pending += links[ref]['fact_refs'] + links[ref]['proof_refs']
        return sorted(found)

    # Positive interaction observations generate one-hop alternatives, never closure
    # from stable means, missing spans or a non-triggered detector.
    alternatives = []
    interaction_open = False
    for claim, members in sorted(by_claim.items()):
        f = active[members[0]]
        if f['family'] not in ('R-CF', 'R-PS'):
            continue
        phenomenon = identifier('phenomenon-', dict(claim=claim, operation=f['entity_scope']['operation']))
        incident = [l for l in links.values() if l['level'] >= 3 and l['phase'] == 'POST' and
                    l['operation'] == f['entity_scope']['operation'] and
                    (f['entity_scope']['link_ref'] == l['link_id'] or f['entity_scope']['entity'] is not None and
                     any(l[s] and entity_key(l[s]) == entity_key(f['entity_scope']['entity']) for s in ('parent', 'child')))]
        ends = {entity_key(l[s]) for l in incident for s in ('parent', 'child') if l[s]}
        if f['entity_scope']['entity']:
            ends.add(entity_key(f['entity_scope']['entity']))
        for key in sorted(ends):
            alternatives.append(dict(phenomenon_id=phenomenon, kind='observed_service', service_key=candidates[key]['service_key'],
                entity_refs=sorted(candidates[key]['entity_refs']), state='open', critical=True,
                reason='interaction_does_not_localize_origin', refs=sorted(set(members + [l['link_id'] for l in incident]))))
        alternatives.append(dict(phenomenon_id=phenomenon, kind='unresolved_origin_component', service_key=None,
            entity_refs=[], state='open', critical=True, reason='transport_proxy_or_unobserved_origin_not_excluded', refs=members))
        interaction_open = True

    accredited_groups = {}
    for key, row in sorted(candidates.items()):
        admitted = [active[k] for k in sorted(row['finding_refs'])]
        own = [f for f in admitted if f['family'] == 'R-LA' and f['variant'] == 'S' and
               f['entity_scope']['entity'] and entity_key(f['entity_scope']['entity']) == key]
        own_all = own + [findings[k] for k in row['excluded_finding_refs'] if findings[k]['family'] == 'R-LA' and findings[k]['variant'] == 'S']
        restriction_refs = [e['evaluation_id'] for e in a['evaluations'] if e['outcome'] != 'triggered' and any(
            facts[r]['entity'] is not None and entity_key(registry.resolve(facts[r]['source_alias'], facts[r]['entity'])) == key
            for r in e['factual_refs'])]
        positive = [f for f in admitted if f['family'] == 'R-HC' and f['variant'] == 'alternative']
        attempted, unresolved = False, False
        for local in own_all:
            for template in policy['witness_templates']:
                same_predicate = [f for f in positive if f['scope_key'] == local['scope_key'] and
                                  f['value']['hypothesis_definition'] == template['predicate'] and
                                  set(f['factual_refs']) == set(local['factual_refs'])]
                if not same_predicate:
                    continue
                attempted = True
                matched = False
                for ref in local['provenance']['scoped_semantic_proof_refs']:
                    doc = documents.get(ref)
                    if not doc or doc['kind'] != 'owned_state_localization' or doc['scope_key'] != local['scope_key']:
                        continue
                    if doc['predicate_sha256'] != digest(template['predicate']):
                        continue
                    matched = True
                    if not (doc['intrinsic_owner_only'] and doc['excludes_remote_outcomes']):
                        continue
                    measure = registry.lookup('measurement', local['scope_key'])
                    if not measure or measure['payload']['ownership'] != 'own' or measure['payload']['owner_kind'] != 'service' or measure['payload']['purpose'] != 'business' or measure['payload']['metric_kind'] != 'gauge':
                        continue
                    if not all(facts[k]['source'] == 'metrics' and facts[k]['population'] == 'metric_time_series' for k in local['factual_refs']):
                        continue
                    parts = {facts[r]['phase'].lower(): facts[r] for r in local['factual_refs']}
                    require(evaluate_predicate(template['predicate'], parts) is True, 'DECISION_WITNESS_PREDICATE')
                    if local['finding_id'] in invalid:
                        continue
                    for pred in same_predicate:
                        refs = closure([local['finding_id'], pred['finding_id']])
                        group = doc['provenance_group']
                        independent = sorted(doc['independent_of'])
                        require(group not in accredited_groups or accredited_groups[group] == independent,
                                'DECISION_PROVENANCE_CONFLICT')
                        accredited_groups[group] = independent
                        w = dict(template_id=template['template_id'], scope_key=local['scope_key'],
                            finding_refs=sorted([local['finding_id'], pred['finding_id']]),
                            factual_refs=sorted(local['factual_refs']), proof_refs=sorted(set([ref]) | set(row['proof_refs'])),
                            provenance_group=group, refs=refs,
                            limitation='bounded_intrinsic_property_not_complete_incident_or_physical_mechanism')
                        w['witness_id'] = identifier('witness-', w)
                        row['witnesses'].append(w)
                if not matched:
                    unresolved = True
        # Equivalent rules cannot manufacture different witness/provenance votes.
        ws = {digest([w['template_id'], w['scope_key'], w['provenance_group']]): w for w in
              sorted(row['witnesses'], key=lambda w: w['witness_id'], reverse=True)}
        row['witnesses'] = sorted(ws.values(), key=lambda w: w['witness_id'])
        prov = sorted({w['provenance_group'] for w in row['witnesses']})
        disjoint = all(not set(x['factual_refs']) & set(y['factual_refs'])
                       for i, x in enumerate(row['witnesses']) for y in row['witnesses'][i+1:]
                       if x['provenance_group'] != y['provenance_group'])
        pairwise = all(y in accredited_groups[x] and x in accredited_groups[y] for i, x in enumerate(prov) for y in prov[i+1:])
        count = len(prov) if disjoint and pairwise else min(1, len(prov))
        provenance_unknown = disjoint and not pairwise and count < policy['minimum_independent_support'] <= len(prov)
        all_refs = closure(row['finding_refs'])
        witness_refs = sorted({r for w in row['witnesses'] for r in w['refs']})
        attempt_refs = sorted({f['finding_id'] for f in own_all+positive} | set(restriction_refs))
        limitation_refs = witness_refs or attempt_refs or row['entity_refs']
        material = bool(row['excluded_finding_refs']) and not row['witnesses'] and attempted
        identity = row['identity_status'] == 'verified' and row['service_key'] is not None and bool(row['proof_refs'])
        cond = [
            _condition('verified_service_identity', 'satisfied' if identity else 'unknown',
                       'scoped_verified_service' if identity else 'identity_not_accredited', row['entity_refs']+row['proof_refs']),
            _condition('own_support', 'satisfied' if own else 'not_satisfied',
                       'own_local_observation' if own else 'no_admissible_own_support', [f['finding_id'] for f in own] or limitation_refs),
            _condition('localization_witness', 'satisfied' if row['witnesses'] else 'unknown' if unresolved else 'not_satisfied',
                       'instrumented_intrinsic_property' if row['witnesses'] else 'specific_localization_not_established', limitation_refs),
            _condition('critical_premises', 'satisfied' if row['witnesses'] else 'unknown' if unresolved else 'not_satisfied',
                       'replayed_scoped_premises' if row['witnesses'] else 'required_witness_premises_missing', limitation_refs),
            _condition('accredited_provenance_minimum', 'satisfied' if count >= policy['minimum_independent_support'] else 'unknown' if provenance_unknown else 'not_satisfied',
                       'provenance_independence_unverified' if provenance_unknown else 'accredited_groups_not_statistical_independence' if prov else 'no_accredited_provenance_group', limitation_refs),
            _condition('material_contradictions', 'not_satisfied' if material else 'satisfied',
                       'critical_support_invalidated' if material else 'no_active_witness_premise_refuted', row['excluded_finding_refs'] or limitation_refs),
            _condition('critical_alternatives', 'satisfied' if row['witnesses'] and not interaction_open else 'unknown' if interaction_open else 'not_satisfied',
                       'intrinsic_property_only_alternatives_closed' if row['witnesses'] and not interaction_open else 'origin_not_distinguished', limitation_refs),
            _condition('auditable_provenance', 'satisfied', 'full_dependency_replay_verified', all_refs or row['entity_refs'])]
        row['conditions'] = cond
        row['sufficient'] = all(c['state'] == 'satisfied' for c in cond)
        row['support_classes'] = sorted({_classify(f) for f in admitted})
        row['factual_refs'] = sorted({r for f in admitted for r in f['factual_refs']})
        row['proof_refs'] = sorted(set(row['proof_refs']) | {p for f in admitted for p in f['provenance']['scoped_semantic_proof_refs']})
        row['caveats'] = sorted({c for f in admitted for c in f['caveats']} | {'no_statistical_independence_from_modalities', 'bounded_localization_not_complete_causality'})
        row['provenance_group_count'] = count
        row['priority_group'] = GROUPS[0] if row['sufficient'] else GROUPS[1] if own else GROUPS[2] if 'functional' in row['support_classes'] else GROUPS[3] if admitted or row['correlation_refs'] else GROUPS[4]
        row['tie_group'] = row['priority_group']
        row['selection_status'] = 'sufficient' if row['sufficient'] else 'exploratory' if not identity else 'insufficient'
        for field in ('entity_refs', 'finding_refs', 'excluded_finding_refs', 'correlation_refs'):
            row[field] = sorted(set(row[field]))
        for local in own:
            phenomenon = identifier('phenomenon-', dict(scope=local['scope_key'], fact_refs=sorted(local['factual_refs'])))
            ws_local = [w for w in row['witnesses'] if w['scope_key'] == local['scope_key']]
            alternatives.append(dict(phenomenon_id=phenomenon, kind='observed_service', service_key=row['service_key'],
                entity_refs=row['entity_refs'], state='resolved_by_independent_localization' if ws_local else 'open',
                critical=True, reason='intrinsic_property_contract' if ws_local else 'local_observation_only',
                refs=sorted({r for w in ws_local for r in w['refs']}) if ws_local else [local['finding_id']]))
            if not ws_local:
                alternatives.append(dict(phenomenon_id=phenomenon, kind='unresolved_origin_component', service_key=None,
                    entity_refs=[], state='not_observed', critical=True, reason='missing_observation_is_not_closure', refs=[local['finding_id']]))

    rows = sorted(candidates.values(), key=lambda c: (GROUPS.index(c['priority_group']), c['candidate_id']))
    for i, row in enumerate(rows, 1):
        row['serialization_index'] = i
    sufficient = [c for c in rows if c['sufficient']]
    reasons = []
    selected = sufficient[0]['service_key'] if len(sufficient) == 1 else None
    required_refs = sorted({r for c in sufficient for w in c['witnesses'] for r in w['refs']})
    selection_refs = required_refs if selected and len(required_refs) <= policy['max_selection_references'] else []
    if selected and not selection_refs:
        selected = None
        reasons.append(REASONS[0])
    if selected is None:
        if any(c['condition'] in ('critical_premises', 'verified_service_identity', 'accredited_provenance_minimum') and c['state'] == 'unknown'
               for row in rows if row['witnesses'] or any(x['condition'] == 'localization_witness' and x['state'] == 'unknown' for x in row['conditions'])
               for c in row['conditions']):
            reasons.append(REASONS[1])
        if interaction_open:
            reasons.append(REASONS[2])
        if len(sufficient) > 1:
            reasons.append(REASONS[3])
        if any(set(c['support_classes']) & {'functional', 'rpc', 'relational', 'context'} for c in rows) and not any('local' in c['support_classes'] for c in rows):
            reasons.append(REASONS[4])
        if not sufficient:
            reasons.append(REASONS[5])
    reasons = sorted(set(reasons), key=REASONS.index)
    for row in rows:
        if selected and row['service_key'] == selected:
            row['selection_status'] = 'selected'
    visible = rows[:policy['top_k']]
    sizes = {group: sum(c['priority_group'] == group for c in rows) for group in GROUPS}
    cut_group = visible[-1]['priority_group'] if visible and len(visible) < len(rows) and rows[len(visible)]['priority_group'] == visible[-1]['priority_group'] else None
    observed_classes = sorted({value for f in active.values() for value in (
        f['value'].get('observable_classes', []) if f['family'] == 'R-CF' else
        ['local_observable_anomaly'] if f['family'] == 'R-LA' and f['variant'] == 'S' else
        ['perspective_mismatch_observed'] if f['family'] == 'R-PS' else [])})
    consolidated_alternatives = {}
    for alternative in alternatives:
        signature = digest({k: v for k, v in alternative.items() if k != 'refs'})
        if signature not in consolidated_alternatives:
            consolidated_alternatives[signature] = clone(alternative)
        else:
            previous = consolidated_alternatives[signature]
            previous['refs'] = sorted(set(previous['refs']) | set(alternative['refs']))
    analytical = dict(decision_engine_version=DECISION_ENGINE_VERSION, strategy=STRATEGY,
        policy_version=policy['policy_version'], policy_id=policy['policy_id'], policy_sha256=policy_sha,
        schema_sha256=DECISION_SCHEMA_SHA256, input_rule_run_analytical_sha256=digest(a),
        technical_contracts_sha256=digest(documents), candidate_services=rows,
        selected_service=selected, abstention_reason=reasons[0] if reasons else None, abstention_reasons=reasons,
        abstention_refs=sorted(set(required_refs) | {r for c in rows for r in c['excluded_finding_refs']} |
                               {r for alt in alternatives if alt['state'] in ('open', 'not_observed') for r in alt['refs']}) if selected is None else [],
        observable_class=observed_classes, fault_family='unknown', mechanism_claim_status='not_established',
        selection_evidence_refs=selection_refs, selection_reference_budget=policy['max_selection_references'],
        alternatives=sorted(consolidated_alternatives.values(), key=digest),
        deduplication_groups=sorted(groups, key=lambda g: g['group_id']),
        invalidations_applied=a['invalidations'],
        not_mergeable_fact_refs=sorted(set(by_fact)-bridged),
        independence_status='independence_unknown_except_explicit_accredited_provenance',
        non_support_evaluations=[dict(evaluation_id=e['evaluation_id'], eligibility=e['eligibility'], outcome=e['outcome'], reason_codes=e['reason_codes'])
                                 for e in a['evaluations'] if e['outcome'] != 'triggered'],
        presentation=dict(candidate_refs=[c['candidate_id'] for c in visible], top_k=policy['top_k'],
            universe_size=len(rows), ranking_truncated=len(rows) > len(visible),
            tie_group_cut=cut_group, complete_group_sizes=sizes,
            serialization_is_not_causal_preference=True))
    return analytical


def _validate_shape(result):
    require(not list(Draft202012Validator(DECISION_SCHEMA).iter_errors(result)), 'DECISION_SCHEMA')
    require(result['analytical_sha256'] == digest(result['analytical']), 'DECISION_ANALYTICAL_HASH')
    require(result['decision_id'] == identifier('decision-', result['analytical']), 'DECISION_ID')


def evaluate_decision(rule_run, policy, *, catalog, rule_configuration, semantic_registry, technical_contracts, input_origin):
    """Validated RuleRun -> observed candidates -> sufficiency -> unique/null.

    All dependencies are in-memory snapshots/bytes delivered by the caller. No
    Parquet reading, path discovery, network, CLI or final diagnosis is performed.
    """
    try:
        run, registry, duplicates = verify_input(rule_run, catalog, rule_configuration, semantic_registry, input_origin=input_origin)
        config, config_sha = validate_policy(policy, input_origin=input_origin)
        require(run['audit']['purpose'] == config['purpose'], 'CONFIG_INVALID')
        docs = verify_contracts(technical_contracts, run, catalog, semantic_registry)
        rule_config, _, _, _ = validate_profiles(rule_configuration, input_origin=input_origin)
        profiles = {p['rule_id']: p for p in rule_config['profiles']}
        analytical = _compute(run, config, config_sha, catalog, registry, docs, profiles)
        result = dict(decision_version=DECISION_VERSION, decision_id=identifier('decision-', analytical),
            analytical_sha256=digest(analytical), analytical=analytical,
            audit=dict(input_document_sha256=digest(rule_run), input_audit_sha256=digest(run['audit']),
                exact_duplicates_ignored=duplicates, purpose=config['purpose'], input_origin=input_origin,
                dependency_replay_verified=True, isolation='OS_ISOLATION_NOT_VERIFIED',
                experimental_policy_approved=False, final_export_performed=False, llm_calls=0, llm_tokens=0))
        _validate_shape(result)
        return result
    except BundleError:
        raise
    except (KeyError, TypeError, ValueError, OverflowError, RecursionError, AttributeError) as exc:
        raise BundleError('DECISION_INPUT_OR_CONFIG_INVALID') from exc


def validate_decision(result, rule_run, policy, **dependencies):
    """Validate schema, content IDs, all references and decision semantics by replay."""
    _validate_shape(result)
    expected = evaluate_decision(rule_run, policy, **dependencies)
    require(result == expected, 'DECISION_REPLAY_MISMATCH')
