"""Neutral, deterministic Evidence Package adapter; original candidate Schema pinned."""
from collections import defaultdict

from . import final_contracts as contracts
from .rule_models import clone, comparison_key, digest, finite, identifier, require


def _comparison(pre, post, statistic, registry):
    if not pre or not post or not registry.comparable(pre) or comparison_key(pre) != comparison_key(post):
        return None
    a = pre['value'].get('statistics', {}).get(statistic)
    b = post['value'].get('statistics', {}).get(statistic)
    if not finite(a) or not finite(b) or not finite(b-a):
        return None
    row = dict(scope='operation' if post['operation'] else 'entity', statistic=statistic,
               reference_value=a, analysis_value=b, absolute_change=b-a)
    if a != 0 and finite((b-a)/abs(a)):
        row['relative_change'] = (b-a)/abs(a)
    if registry.physical(pre) and registry.physical(post) and pre['unit']['unit'] == post['unit']['unit']:
        row['unit'] = post['unit']['unit']
    return row


def build_evidence(catalog, run, decision, registry, policy, *, semantic_registry, technical_contracts):
    contracts.ensure_public_schema()
    facts = {f['fact_id']: f for f in catalog.document['facts']}
    a = run['analytical']
    invalid = {r['finding_id'] for r in a['invalidations']}
    findings = {f['finding_id']: f for f in a['findings']}
    evals = {ref: e['evaluation_id'] for e in a['evaluations'] for ref in e['finding_refs']}
    required = set(decision['analytical']['selection_evidence_refs'])
    required_findings, required_facts = required & set(findings), required & set(facts)
    rows, rejected, covered = [], [], set()
    manifest = catalog.manifest
    windows = {name: dict(start=w['start'], end=w['end_exclusive']) for name, w in manifest['observation_windows'].items()}

    def emit(group, finding=None):
        own = sorted(group, key=lambda f: f['fact_id'])
        if not own or not any(s['n_rows'] for f in own for s in f['scopes']):
            return
        aliases = {f['source_alias'] for f in own}
        if len(aliases) != 1 or any(f['provenance']['manifest_sha256'] != catalog.document['manifest_sha256'] for f in own):
            rejected.append(dict(finding_id=finding['finding_id'] if finding else None, reason='evidence_rejected_missing_provenance'))
            return
        f = next((f for f in own if f['phase'] == 'POST'), own[0])
        entity = registry.resolve(f['source_alias'], f['entity']) if f['entity'] else None
        if entity:
            owner = dict(type='service' if entity['status'] == 'verified' else 'other', name=entity['canonical_name'] or entity['raw_name'])
        else:
            owner = manifest['system_entity']
        function = 'context'
        if finding:
            function = 'exclusion' if finding['support_function'] == 'contradiction' else 'impact' if finding['support_function'] == 'impact' else 'context'
            if finding['finding_id'] in required_findings:
                function = 'localization'
        interpretation = dict(inference_level='inferred' if finding else 'direct', diagnostic_function=[function])
        summary = 'Captured '+f['statistic']+'; population='+f['population']+'; '
        summary += '; '.join(x['phase']+': rows='+str(x['scopes'][0]['n_rows'])+', valid='+str(x['scopes'][0]['n_valid']) for x in own)
        if finding:
            summary += '. Rule observation: '+finding['claim_type']+'. No physical mechanism established.'
        measurement = registry.lookup('measurement', comparison_key(f))
        category = 'application' if measurement and measurement['payload']['purpose'] == 'business' else 'resource' if measurement and measurement['payload']['purpose'] == 'resource' else 'telemetry'
        row = dict(source=f['source'], entity=owner,
            signal=dict(name=f['signal'], kind=f['statistic'], category=category),
            observation=dict(summary=summary), interpretation=interpretation,
            provenance=dict(dataset=manifest['dataset_alias'], case_id=manifest['case_id'], source_file=f['source_alias'], time_window=windows))
        parts = {x['phase']: x for x in own if x['statistic'] == 'distribution_summary'}
        comparisons = []
        # Direct comparable summaries are factual; rules only compare quantities they actually used.
        statistics = [finding['value']['statistic']] if finding and 'statistic' in finding['value'] else ['mean'] if not finding else []
        if finding and finding['family'] == 'R-HC':
            def operands(node):
                if isinstance(node, dict):
                    if 'slot' in node and not node['statistic'].startswith('n_'):
                        statistics.append(node['statistic'])
                    for v in node.values(): operands(v)
                elif isinstance(node, list):
                    for v in node: operands(v)
            operands(finding['value']['hypothesis_definition'])
        for statistic in sorted(set(statistics)):
            comp = _comparison(parts.get('PRE'), parts.get('POST'), statistic, registry)
            if comp:
                comparisons.append(comp)
        if comparisons:
            row['comparisons'] = comparisons
        row['evidence_id'] = identifier('evidence-', dict(payload=row, facts=[x['fact_id'] for x in own], finding=finding['finding_id'] if finding else None))
        refs = {x['fact_id'] for x in own}
        finding_ids = [finding['finding_id']] if finding else []
        if finding:
            refs |= set(finding['factual_refs']) | set(finding['premise_refs']) | set(finding['provenance']['scoped_semantic_proof_refs'])
            refs.add(finding['finding_id'])
            refs.add(evals[finding['finding_id']])
            if finding['entity_scope']['entity']:
                refs.update(finding['entity_scope']['entity']['proof_refs'])
                refs.add(finding['entity_scope']['entity']['local_key'])
            if finding['entity_scope']['link_ref']:
                refs.add(finding['entity_scope']['link_ref'])
        binding = dict(evidence_id=row['evidence_id'], evidence_sha256=digest(row), fact_ids=[x['fact_id'] for x in own],
            finding_ids=finding_ids, represented_refs=sorted(refs), source_alias=f['source_alias'], source_sha256=f['source_sha256'],
            manifest_sha256=catalog.document['manifest_sha256'], recipes=[dict(fact_id=x['fact_id'], phase=x['phase'],
                population=x['population'], filters=x['filters'], unit=x['unit'], scopes=x['scopes']) for x in own])
        rows.append((row, binding))
        covered.update(x['fact_id'] for x in own)

    ordered = sorted(findings.values(), key=lambda f: (f['finding_id'] not in required_findings, f['finding_id']))
    for finding in ordered:
        if finding['finding_id'] in invalid:
            rejected.append(dict(finding_id=finding['finding_id'], reason='invalidated_claim_not_exported_as_support'))
            continue
        if not finding['factual_refs']:
            rejected.append(dict(finding_id=finding['finding_id'], reason='evidence_rejected_missing_provenance'))
            continue
        groups = defaultdict(list)
        for ref in finding['factual_refs']:
            groups[facts[ref]['source_alias']].append(facts[ref])
        for group in groups.values():
            emit(group, finding)
    groups = defaultdict(list)
    for f in facts.values():
        if f['fact_id'] not in covered and f['statistic'] in ('distribution_summary', 'text_record_summary'):
            groups[comparison_key(f)].append(f)
    for _, group in sorted(groups.items()):
        emit(group)
    rows.sort(key=lambda pair: (not bool(set(pair[1]['finding_ids']) & required_findings), pair[0]['evidence_id']))
    kept, omitted = rows[:policy['max_evidences']], rows[policy['max_evidences']:]
    represented = {ref for _, binding in kept for ref in binding['represented_refs']}
    require(required <= represented, 'EXPORT_PREMISES_INCOMPLETE')
    package = dict(schema_version='1.0.0-rc.1', evidences=sorted([r for r, _ in kept], key=lambda r: r['evidence_id']),
        signal_availability=[dict(source=s['source'], entity=manifest['system_entity'], status=s['availability']['status'],
            reason=s['availability']['reason_code']+'; manifest declaration, not absence of events') for s in manifest['sources']])
    contracts.validate_json(package, contracts.PUBLIC_SCHEMA, 'EVIDENCE_SCHEMA')
    snapshot = clone(semantic_registry)
    snapshot['entries'].sort(key=lambda e: e['entry_id'])
    snapshot['proofs'].sort(key=lambda p: p['proof_id'])
    for entry in snapshot['entries']:
        entry['proof_refs'].sort()
    audit = dict(evidence_audit_version='1.0.0', schema_sha256=contracts.PUBLIC_SCHEMA_SHA256,
        bindings=sorted([b for _, b in kept], key=lambda b: b['evidence_id']), rejected=sorted(rejected, key=digest),
        omitted_evidence_ids=sorted(r['evidence_id'] for r, _ in omitted), max_evidences=policy['max_evidences'],
        required_selection_refs=sorted(required), all_selection_premises_represented=required <= represented,
        window_end_semantics='exclusive', no_statistical_independence_asserted=True,
        semantic_registry_snapshot=snapshot, technical_contracts_snapshot=clone(technical_contracts))
    return package, audit


def validate_evidence(package, audit, catalog, run, decision, registry, policy, *, semantic_registry, technical_contracts):
    contracts.ensure_public_schema()
    contracts.validate_json(package, contracts.PUBLIC_SCHEMA, 'EVIDENCE_SCHEMA')
    expected = build_evidence(catalog, run, decision, registry, policy, semantic_registry=semantic_registry, technical_contracts=technical_contracts)
    require((package, audit) == expected, 'EVIDENCE_MAPPING_MISMATCH')
