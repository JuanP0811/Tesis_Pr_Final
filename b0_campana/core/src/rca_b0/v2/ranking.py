"""I2 in-memory ranking over replayed I1 findings; no I3/I4 producers or I/O."""
from collections import defaultdict
from dataclasses import asdict
import json

from ..contracts import reject_private_metadata
from ..errors import BundleError
from ..models import canonical
from ..rule_models import digest, identifier, require
from .aggregation import allocate_support, anchored_bands, support_groups
from .detectors import validate_findings_v2
from .models import signed_document, verify_signed
from .ranking_models import (IdentityBindingV2, RankingDecisionV2, RankingPolicyV2,
    STRATEGY, SupportClaimV2, WEIGHTS, seal, verify_envelope)

_COVERAGE = {'MISSING_PRE','MISSING_POST','INSUFFICIENT_BINS',
             'MISSING_TEMPORAL_BLOCK','INSUFFICIENT_VALID_FRACTION'}


def _unique(rows, key):
    found = {}
    for row in rows:
        k = row[key] if key else digest(row)
        require(k not in found or found[k] == row, 'I2_DUPLICATE_CONFLICT')
        found[k] = row
    return [found[k] for k in sorted(found)]


def normalize_i1_findings(document):
    """Normalize only outer transport lists, then require the unchanged I1 replay."""
    payload = verify_signed(document, 'heuristic-findings-')
    payload = json.loads(canonical(payload))
    raw_count = len(payload['findings']) + len(payload['evaluations']) + len(payload['source_qa'])
    payload['findings'] = _unique(payload['findings'],'finding_id')
    payload['evaluations'] = _unique(payload['evaluations'],'evaluation_id')
    payload['source_qa'] = _unique(payload['source_qa'],None)
    normalized = signed_document(payload,'heuristic-findings-')
    return normalized, raw_count-sum(len(payload[k]) for k in ('findings','evaluations','source_qa'))


def _raw_key(manifest_sha, fact):
    return identifier('raw-entity-', dict(manifest=manifest_sha, alias=fact['source_alias'],
        source_sha256=fact['source_sha256'], raw_kind={'metrics':'metric_owner','logs':'container','traces':'span_owner'}[fact['source']],
        raw_name=fact['entity']))


def _identity(key, fact, manifest_sha):
    return dict(candidate_id=key, scope_kind='raw_local', namespace=[dict(manifest_sha256=manifest_sha,
        source_alias=fact['source_alias'], source_sha256=fact['source_sha256'], source=fact['source'])],
        raw_names=[fact['entity']], raw_member_keys=[key], canonical_service=None, identity_basis_refs=[])


def _adapt_i1(catalog, sidecar, findings, units_context, detector_policy, policy, identity_bindings):
    normalized, duplicates = normalize_i1_findings(findings)
    validate_findings_v2(normalized,catalog,sidecar,units_context,detector_policy)
    observations = sidecar.document['analytical']['series']
    facts = {f['fact_id']:f for f in catalog.document['facts']}
    require(len(observations) <= policy.max_claims and len(normalized['findings']) <= policy.max_claims,
            'I2_CLAIM_LIMIT')
    refs = dict(facts)
    refs.update({r['observation_id']:r for r in observations})
    refs.update({r['basis']['basis_id']:r['basis']['definition'] for r in observations})
    refs.update({e['evaluation_id']:e for e in normalized['evaluations']})
    refs.update({f['finding_id']:f for f in normalized['findings']})
    refs.update({'source:'+q['source_alias']:q for q in normalized['source_qa']})
    manifest_sha = catalog.document['manifest_sha256']
    entities = {}
    for fact in facts.values():
        if fact['entity'] is None:
            continue
        key = _raw_key(manifest_sha,fact)
        if key not in entities:
            entities[key] = dict(service=_identity(key,fact,manifest_sha),
                evaluation_refs=[],qa_refs=[],fact_refs=[],derived_refs=[],basis_refs=[],
                coverage=[],quality_flags=[],reasons=[],assessed_a=False,coverage_failure=False,coverage_checks=[])
        entities[key]['fact_refs'].append(fact['fact_id'])
    require(len(entities) <= policy.max_entities, 'I2_ENTITY_LIMIT')
    la_by_series = {e['comparison_key']:e for e in normalized['evaluations'] if e['family']=='R-LA'}
    qa_by_series = {e['comparison_key']:e for e in normalized['evaluations'] if e['family']=='R-QA'}
    by_series = {r['comparison_key']:r for r in observations}
    for row in observations:
        key = row['entity_key']
        if key is None:
            continue
        entity = entities[key]
        la,qa = la_by_series[row['comparison_key']],qa_by_series[row['comparison_key']]
        entity['evaluation_refs'].append(la['evaluation_id'])
        entity['qa_refs'].append(qa['evaluation_id'])
        entity['derived_refs'].append(row['observation_id'])
        entity['basis_refs'].append(row['basis']['basis_id'])
        entity['coverage'].append(dict(series_key=row['comparison_key'],coverage=la['coverage']))
        entity['quality_flags'] += la['quality_flags']
        entity['reasons'] += la['reason_codes']
        entity['assessed_a'] |= la['status'] != 'not_assessable'
        entity['coverage_checks'].append(bool(_COVERAGE & set(la['reason_codes'])))
    resolution = {k:k for k in entities}
    binding_docs = []
    occupied, canonical_keys = set(), set()
    for binding in identity_bindings:
        require(isinstance(binding,IdentityBindingV2),'I2_IDENTITY_BINDING')
        b = binding.to_dict()
        members = b['member_keys']
        require(b['manifest_sha256'] == manifest_sha and set(members) <= set(entities) and
                not occupied.intersection(members) and b['canonical_name'] in
                {name for k in members for name in entities[k]['service']['raw_names']}, 'I2_IDENTITY_SCOPE')
        occupied.update(members)
        canonical_key = identifier('canonical-candidate-v2-',dict(manifest_sha256=manifest_sha,name=b['canonical_name']))
        require(canonical_key not in canonical_keys,'I2_IDENTITY_CONFLICT')
        canonical_keys.add(canonical_key)
        for k in members:
            resolution[k] = canonical_key
        binding_docs.append(b)
        refs[b['binding_id']] = b
    merged = {}
    for key,e in sorted(entities.items()):
        target = resolution[key]
        if target not in merged:
            merged[target] = json.loads(canonical(e))
            merged[target]['service']['candidate_id'] = target
        elif target != key:
            m = merged[target]
            for k in ('evaluation_refs','qa_refs','fact_refs','derived_refs','basis_refs','coverage','quality_flags','reasons','coverage_checks'):
                m[k] += e[k]
            m['assessed_a'] |= e['assessed_a']
            m['coverage_failure'] |= e['coverage_failure']
            for k in ('namespace','raw_names','raw_member_keys'):
                m['service'][k] += e['service'][k]
    for b in binding_docs:
        target = resolution[b['member_keys'][0]]
        s = merged[target]['service']
        s.update(scope_kind='canonical',canonical_service=dict(key=target,name=b['canonical_name']),
                 identity_basis_refs=[b['binding_id']])
        merged[target]['basis_refs'].append(b['binding_id'])
    claims = []
    for f in normalized['findings']:
        row = by_series[f['comparison_key']]
        target = resolution[f['entity_key']]
        # Same binned values/recipe/population under another sensor do not add votes.
        redundant = digest(dict(entity=target,recipe=row['recipe_sha256'],population=row['population'],
            phases={p:row['phases'][p]['bins'] for p in ('PRE','POST')}))
        claims.append(SupportClaimV2(claim_id=f['claim_id'],entity_key=target,
            series_key=f['comparison_key'],recipe_key=row['recipe_sha256'],
            population_key=digest([row['population'],[row['phases'][p]['window'] for p in ('PRE','POST')]]),
            meaning=f['claim_type'],fact_refs=tuple(f['fact_refs']),derived_refs=tuple(f['derived_refs']),
            finding_refs=(f['finding_id'],),basis_refs=tuple(f['semantic_basis_refs']),
            a=f['derived_values']['effective_grade'],redundancy_tokens=(redundant,)))
    for e in merged.values():
        for k in ('evaluation_refs','qa_refs','fact_refs','derived_refs','basis_refs','quality_flags','reasons'):
            e[k] = sorted(set(e[k]))
        for k in ('namespace',):
            e['service'][k] = _unique(e['service'][k],None)
        for k in ('raw_names','raw_member_keys'):
            e['service'][k] = sorted(set(e['service'][k]))
        e['coverage'] = sorted(e['coverage'],key=lambda c:c['series_key'])
        e['coverage_failure'] = bool(e['coverage_checks']) and all(e['coverage_checks'])
        if not e['evaluation_refs']:
            e['reasons'].append('PRODUCER_NOT_IMPLEMENTED_I2')
            e['quality_flags'].append('MODALITY_OUTSIDE_METRICS_I2')
    return dict(entities=merged,claims=claims,refs=refs,capabilities={k:() for k in merged},
        contexts={},alternatives=[],observation_count=len(facts),
        source_qa=normalized['source_qa'],source_availability=[dict(source=s['source'],source_alias=s['alias'],
            availability=s['availability']) for s in catalog.manifest['sources']],
        provenance=dict(mode='i1_metrics',manifest_sha256=manifest_sha,catalog_sha256=catalog.catalog_sha256,
            sidecar_sha256=sidecar.document['analytical_sha256'],findings_sha256=normalized['analytical_sha256'],
            detector_policy_sha256=digest(detector_policy.to_dict()),units_context_sha256=units_context.sha256,
            identity_bindings_sha256=digest(sorted(binding_docs,key=lambda b:b['binding_id']))),
        audit=dict(exact_transport_duplicates_ignored=duplicates))


def _compute(inputs, policy, display_aliases):
    policy.validate()
    entities,claims,refs = inputs['entities'],inputs['claims'],inputs['refs']
    require(len(entities) <= policy.max_entities and len(claims) <= policy.max_claims and
            len(refs) <= policy.max_references,'I2_RESOURCE_LIMIT')
    known_refs = set(refs)
    require(set(inputs['contexts']) <= set(entities) and set(inputs['capabilities']) <= set(entities),
            'I2_ENTITY_REFERENCE')
    require(all(type(caps) is tuple and set(caps) <= {'F','T','D'}
                for caps in inputs['capabilities'].values()),'I2_CAPABILITIES')
    require(type(display_aliases) is dict and set(display_aliases) <= set(entities),'I2_DISPLAY_ALIAS')
    require(all(type(v) is str and bool(v) for v in display_aliases.values()),'I2_DISPLAY_ALIAS')
    reject_private_metadata(display_aliases)
    by_entity = defaultdict(list)
    for c in claims:
        c.validate()
        require(c.entity_key in entities,'I2_ENTITY_REFERENCE')
        require(set(c.fact_refs+c.derived_refs+c.finding_refs+c.basis_refs) <= known_refs,'I2_REFERENCE')
        allowed = inputs['capabilities'].get(c.entity_key,())
        require((not c.f or 'F' in allowed) and (not c.t or 'T' in allowed),'I2_PRODUCER_UNAVAILABLE')
        by_entity[c.entity_key].append(c)
    universe,rankable,all_groups,normalized = [],[],[],[]
    for key,e in sorted(entities.items()):
        require(e['service']['candidate_id'] == key,'I2_IDENTITY_SCOPE')
        for field in ('evaluation_refs','qa_refs','fact_refs','derived_refs','basis_refs'):
            require(set(e[field]) <= known_refs,'I2_REFERENCE')
        groups,norm = support_groups(by_entity[key])
        allocation = allocate_support(groups)
        all_groups += groups
        normalized += norm
        values = allocation['values']
        d = inputs['contexts'].get(key)
        context_value = 1 if d else 0
        allowed = inputs['capabilities'].get(key,())
        require(not d or 'D' in allowed,'I2_PRODUCER_UNAVAILABLE')
        if d:
            require(d['producer_key']==key and d['consumer_key'] in entities and d['consumer_key']!=key and
                    d['phase']=='POST' and d['direction']=='consumer_to_producer' and
                    type(d['operation']) is str and bool(d['operation']) and
                    d['producer_local_typed'] is True and d['consumer_symptom_only'] is True and
                    values[0]>0 and bool(d['refs']) and set(d['refs']) <= known_refs, 'I2_CONTEXT_CONTRACT')
            require(d.get('edge_ref') in known_refs and d['edge_ref'] in d['refs'],'I2_CONTEXT_CONTRACT')
            edge = refs[d['edge_ref']]
            require(edge.get('kind')=='directed_dependency' and all(edge.get(k)==d[k] for k in
                    ('producer_key','consumer_key','phase','direction','operation')) and
                    not any(c.a>1 or c.f or c.t for c in by_entity[d['consumer_key']]), 'I2_CONTEXT_CONTRACT')
        context_refs = sorted(set(d['refs'])) if d else []
        components = {}
        for i,name in enumerate('AFTD'):
            value = values[i] if i<3 else context_value
            assessed = (e['assessed_a'] or values[0]>0) if name=='A' else name in allowed
            used = [a['group_id'] for a in allocation['assignments'] if a['category']==name]
            components[name] = dict(status='assessed' if assessed else 'unavailable',
                value=value if assessed else None,contribution=WEIGHTS[i]*value,
                support_group_refs=used,context_refs=context_refs if name=='D' else [])
        eligible = values[0]>0 or values[1]>0
        score = allocation['score_without_context']+context_value
        reasons = sorted(set(e['reasons']))
        status = 'rankable' if eligible else 'no_trigger' if e['assessed_a'] else 'not_assessable'
        caveats = sorted(set(e['quality_flags']) | {'OBSERVED_UNIVERSE_PARTIAL','HEURISTIC_PRIORITY_NOT_PROBABILITY',
            'CANDIDATE_MAY_BE_SYMPTOM','NO_STATISTICAL_INDEPENDENCE_ASSERTED'} |
            {reason for g in groups for reason in g['reasons'] if reason=='OVERLAP_UNKNOWN'})
        if e['service']['scope_kind']=='canonical':
            caveats = [c for c in caveats if c!='CANONICAL_IDENTITY_UNRESOLVED']
        local_observations = [dict(series_key=c.series_key,grade=c.a,
            signals=sorted({refs[r].get('signal',c.series_key) for r in c.fact_refs}),
            finding_refs=sorted(set(c.finding_refs)),derived_refs=sorted(set(c.derived_refs)))
            for c in by_entity[key] if c.a]
        local_observations = _unique(local_observations,None)
        row = dict(candidate_id=key,candidate_service=e['service'],status=status,components=components,
            heuristic_score=score,eligible=eligible,rank_min=None,rank_max=None,tie_group_id=None,
            finding_refs=sorted({r for c in by_entity[key] for r in c.finding_refs}),
            fact_refs=e['fact_refs'],derived_refs=e['derived_refs'],basis_refs=e['basis_refs'],
            evaluation_refs=e['evaluation_refs'],qa_refs=e['qa_refs'],coverage=e['coverage'],
            reason_codes=reasons,caveats=caveats,support_assignment=allocation,
            local_observations=local_observations,
            context_reuses_anchor=bool(d),context_refs=context_refs,
            fault_family_hypothesis='unknown',mechanism_claim_status='not_established')
        row['explanation'] = ('Servicio '+','.join(e['service']['raw_names'])+'; prioridad heurística '+str(score)+
            '; cambios observados en '+','.join(sorted({s for o in local_observations for s in o['signals']}))+
            '; A/F/T/D='+','.join(str(components[n]['value']) for n in 'AFTD')+
            '; soporte local referenciado; puede ser síntoma; mecanismo no establecido.')
        universe.append(row)
        if eligible:
            rankable.append(row)
    ranked,bands = anchored_bands(rankable,policy.tie_margin_delta)
    if ranked:
        reason = 'TOP_PRIORITY_TIE' if len(bands[0]['candidate_refs'])>1 else None
    elif inputs['observation_count']==0:
        reason = 'NO_OBSERVED_ENTITIES'
    elif not entities:
        reason = 'IDENTITY_UNATTRIBUTABLE'
    elif all(e['coverage_failure'] and not e['assessed_a'] for e in entities.values()):
        reason = 'INSUFFICIENT_COVERAGE_ALL'
    else:
        reason = 'NO_USABLE_CANDIDATE'
    selected = ranked[0]['candidate_service'] if ranked and reason is None else None
    visible = [c for c in ranked if c['rank_min'] <= policy.top_k]
    alternatives = list(inputs['alternatives'])
    for row in ranked:
        body = dict(kind='observed_service',entity_refs=[row['candidate_id']],state='open',relevance='unknown',
            reason='prioritization_does_not_close_competitors',refs=row['finding_refs']+row['derived_refs'])
        alternatives.append(dict(**body,alternative_id=identifier('alternative-v2-',body)))
    if ranked:
        body = dict(kind='unresolved_origin',entity_refs=[],state='unknown',relevance='unknown',
            reason='unobserved_origin_not_excluded',refs=sorted({r for c in ranked for r in c['derived_refs']}))
        alternatives.append(dict(**body,alternative_id=identifier('alternative-v2-',body)))
    for alt in alternatives:
        require(set(alt['refs']) <= known_refs and set(alt['entity_refs']) <= set(entities) and
                alt['state'] in ('open','unknown') and alt['relevance'] in ('unknown','observed_link'),'I2_ALTERNATIVE_REFERENCE')
    alternatives = _unique(alternatives,'alternative_id')
    analytical = dict(strategy=STRATEGY,purpose='synthetic_only',approval_status='fixture_defined',
        policy=policy.to_dict(),policy_sha256=digest(policy.to_dict()),input_provenance=inputs['provenance'],
        complete_observed_entities=universe,ranked_candidates=ranked,tie_groups=bands,top_k=policy.top_k,
        presentation=dict(candidate_refs=[c['candidate_id'] for c in visible],requested_top_k=policy.top_k,
            returned_count=len(visible),tie_boundary_expanded=len(visible)>policy.top_k,
            universe_size=len(universe),eligible_universe_size=len(ranked),truncated=len(visible)<len(ranked),
            serialization_is_not_causal_preference=True),selected_service=selected,abstention_reason=reason,
        open_alternatives=alternatives,fault_family_hypothesis='unknown',mechanism_claim_status='not_established',
        dedup_groups=sorted(all_groups,key=lambda g:g['group_id']),normalized_claims=sorted(normalized,key=lambda c:c['normalized_claim_id']),
        reference_catalog_sha256=digest(refs),required_reference_ids=sorted({r for e in universe for k in
            ('fact_refs','derived_refs','basis_refs','evaluation_refs','qa_refs','finding_refs','context_refs') for r in e[k]} |
            {r for alt in alternatives for r in alt['refs']} |
            {r for q in inputs.get('source_qa',[]) for r in q['audit_refs']}),
        source_qa=inputs.get('source_qa',[]),source_availability=inputs.get('source_availability',[]),
        uncertainty=['OBSERVED_UNIVERSE_PARTIAL','OPEN_ALTERNATIVES_DO_NOT_VETO_HEURISTIC_RANKING'])
    return RankingDecisionV2(canonical(seal(analytical,'ranking-decision-v2-',audit=inputs['audit'],display_aliases=display_aliases)))


def rank_v2(catalog, sidecar, findings_v2, ranking_policy_v2, *, units_context, detector_policy,
            identity_bindings=(), display_aliases=None, input_origin='synthetic'):
    """Actual I1 Metrics-only adapter. F/T/D cannot be injected through this API."""
    try:
        require(input_origin=='synthetic' and isinstance(ranking_policy_v2,RankingPolicyV2),'I2_SYNTHETIC_ONLY_REQUIRED')
        ranking_policy_v2.validate()
        require(type(identity_bindings) is tuple,'I2_IDENTITY_BINDING')
        require(len(findings_v2['findings'])+len(findings_v2['evaluations']) <= ranking_policy_v2.max_claims,
                'I2_CLAIM_LIMIT')
        inputs = _adapt_i1(catalog,sidecar,findings_v2,units_context,detector_policy,ranking_policy_v2,identity_bindings)
        return _compute(inputs,ranking_policy_v2,{} if display_aliases is None else display_aliases)
    except BundleError:
        raise
    except (KeyError,TypeError,ValueError,AttributeError,StopIteration) as exc:
        raise BundleError('I2_INPUT_INVALID') from exc


def validate_decision_v2(decision, catalog, sidecar, findings_v2, ranking_policy_v2, **dependencies):
    require(isinstance(decision,RankingDecisionV2),'I2_DOCUMENT')
    verify_envelope(decision.document,'ranking-decision-v2-')
    expected = rank_v2(catalog,sidecar,findings_v2,ranking_policy_v2,**dependencies)
    require(decision.document == expected.document,'I2_DECISION_REPLAY')
