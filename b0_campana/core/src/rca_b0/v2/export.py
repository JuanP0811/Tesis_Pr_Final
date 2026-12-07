"""I3 public evidence mapping with explicit support/context/alternative roles."""
from ..rule_models import digest, identifier, require
from .contracts import PUBLIC_SCHEMA_SHA256, VERSION, validate_schema


def export_evidence_v2(catalog, observations, findings, decision, references, policy):
    a = decision.document['analytical']
    candidates = {c['candidate_id']:c for c in a['complete_observed_entities']}
    groups = {g['group_id']:g for g in a['dedup_groups']}
    scoring = {}
    for c in a['ranked_candidates']:
        for assignment in c['support_assignment']['assignments']:
            category = assignment['category']
            group = groups[assignment['group_id']]
            for claim in a['normalized_claims']:
                if claim['normalized_claim_id'] in group['member_refs'] and claim[category.lower()]==c['components'][category]['value']:
                    for ref in claim['finding_refs']:
                        scoring.setdefault(ref,[]).append(category)
    findings_by_observation = {}
    for f in findings:
        for ref in f['derived_refs']:
            findings_by_observation.setdefault(ref,[]).append(f)
    windows = {k:dict(start=w['start'],end=w['end_exclusive']) for k,w in catalog.manifest['observation_windows'].items()}
    rows, mandatory = [], set()
    for observation in observations:
        oid = observation['observation_id']
        related = findings_by_observation.get(oid,[])
        facts = [references[r] for r in observation['source_fact_refs']]
        require(bool(facts),'V2_EVIDENCE_PROVENANCE')
        f = facts[0]
        candidate_refs = sorted(k for k,c in candidates.items() if oid in c['derived_refs'])
        covered = set(observation['source_fact_refs'])|{oid,observation['basis']['basis_id']}
        # Include raw comparison and QA/evaluation refs, not just triggered findings.
        covered |= {r for r,v in references.items() if isinstance(v,dict) and (
            v.get('comparison_key')==observation['comparison_key'] or
            oid in v.get('derived_refs',[]))}
        for k in candidate_refs:
            c = candidates[k]
            covered |= set(c['basis_refs'])
            covered |= {r for r in c['fact_refs'] if references[r].get('signal')==observation['signal']}
        components = sorted({name for finding in related for name in scoring.get(finding['finding_id'],[])})
        alternatives = [alt['alternative_id'] for alt in a['open_alternatives'] if covered.intersection(alt['refs'])]
        roles = ['score_support'] if components else ['context']
        if alternatives:
            roles.append('open_alternative')
        source = f['source']
        raw_name = observation['entity'] or catalog.manifest['system_entity']['name']
        service = candidates[candidate_refs[0]]['candidate_service'] if candidate_refs else None
        canonical = service['canonical_service'] if service else None
        item = dict(source=source,entity=dict(type='service' if canonical else 'other',name=canonical['name'] if canonical else raw_name),
            signal=dict(name=observation['signal'],kind='derived_native_observation',category='telemetry'),
            observation=dict(summary='Captured '+observation['signal']+'; population='+observation['population']+
                '; PRE/POST derived observation, not proven cause; exact statistics and recipe in audit.'),
            interpretation=dict(inference_level='inferred',diagnostic_function=['context']),
            provenance=dict(dataset=catalog.manifest['dataset_alias'],case_id=catalog.manifest['case_id'],
                source_file=observation['source_alias'],time_window=windows))
        item['evidence_id'] = identifier('evidence-v2-',dict(payload=item,observation_id=oid))
        locator = dict(manifest_sha256=catalog.document['manifest_sha256'],source_sha256=observation['source_sha256'],
            source_alias=observation['source_alias'],raw_entity=observation['entity'],candidate_services=[candidates[k]['candidate_service'] for k in candidate_refs],
            field=observation['field'],operation=observation.get('operation'),population=observation['population'],
            windows=windows,recipe=observation['recipe'],recipe_sha256=observation['recipe_sha256'],
            selection_digests={p:observation['phases'][p]['selection_sha256'] for p in ('PRE','POST')},
            exact_derived_statistics=observation['phases'],unit=observation['unit'])
        binding = dict(evidence_id=item['evidence_id'],evidence_sha256=digest(item),roles=sorted(roles),
            candidate_refs=candidate_refs,component_refs=components,fact_refs=sorted(r for r in covered if r in {f['fact_id'] for f in catalog.document['facts']}),
            finding_refs=sorted(f['finding_id'] for f in related),derived_refs=[oid],basis_refs=sorted(r for r in covered if 'basis-' in r or 'identity-binding-' in r),
            represented_refs=sorted(covered),locator=locator)
        rows.append((item,binding))
        if any(candidates[k]['eligible'] for k in candidate_refs):
            mandatory.add(item['evidence_id'])
    require(len(mandatory)<=policy['max_evidences'],'EXPORT_PREMISES_INCOMPLETE_V2')
    rows.sort(key=lambda pair:(pair[0]['evidence_id'] not in mandatory,pair[0]['evidence_id']))
    kept,omitted = rows[:policy['max_evidences']],rows[policy['max_evidences']:]
    required = {r for c in a['ranked_candidates'] for field in ('fact_refs','derived_refs','basis_refs','evaluation_refs','qa_refs','finding_refs') for r in c[field]}
    represented = {r for _,b in kept for r in b['represented_refs']}
    # Source availability refs are administrative and resolve in the reference catalog.
    require(required <= represented,'EXPORT_PREMISES_INCOMPLETE_V2')
    package = dict(schema_version='1.0.0-rc.1',evidences=sorted([i for i,_ in kept],key=lambda i:i['evidence_id']),
        signal_availability=[dict(source=s['source'],entity=catalog.manifest['system_entity'],status=s['availability']['status'],
            reason=s['availability']['reason_code']+'; declared availability, not event absence') for s in catalog.manifest['sources']])
    audit = dict(version=VERSION,bindings=sorted([b for _,b in kept],key=lambda b:b['evidence_id']),
        omitted_context_refs=sorted(i['evidence_id'] for i,_ in omitted),required_ranked_refs=sorted(required),
        represented_ranked_refs=sorted(required & represented),reference_catalog_sha256=digest(references),
        window_end_semantics='exclusive',external_evaluation_status='not_performed',public_schema_sha256=PUBLIC_SCHEMA_SHA256)
    validate_schema('evidence_package.json',package)
    validate_schema('evidence_audit_v2.json',audit)
    return package,audit
