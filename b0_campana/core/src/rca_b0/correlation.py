"""Levels of captured relation. No graph score propagation, network inference or I/O."""
from collections import defaultdict

from .rule_models import CorrelationLink, identifier, pair_key


def correlate(catalog, registry):
    facts = catalog.document['facts']
    links, limitations = [], []
    examples = defaultdict(dict)
    for f in facts:
        for e in f['value'].get('id_examples', []):
            if e.get('trace_id') and e.get('span_id'):
                examples[f['source_alias'], e['trace_id']][e['row_index']] = dict(
                    row_index=e['row_index'], span_id=e['span_id'], owner=f['entity'], fact_id=f['fact_id'])
    for (alias, trace_id), records in sorted(examples.items()):
        if len(records) < 2:
            continue
        rows = [records[k] for k in sorted(records)]
        links.append(CorrelationLink(1, 'examples_only', None, None, None, None,
            tuple(sorted({r['fact_id'] for r in rows})), (), identifier('trace-examples-', [alias, trace_id]),
            dict(record_examples=rows, trace_id=trace_id, direction='not_established'),
            ('examples_only_not_full_trace_coverage', 'same_trace_not_RPC')).to_dict())
    for f in facts:
        if f['statistic'] != 'relation_record_count' or not f['value']['links']:
            continue
        parent = registry.resolve(f['source_alias'], f['relation']['parent_owner'])
        child = registry.resolve(f['source_alias'], f['relation']['child_owner'])
        key = identifier('relation-', dict(fact=f['fact_id'], parent=parent, child=child))
        detail = dict(links=f['value']['links'], parent_phase=f['value']['parent_phase'], child_phase=f['phase'])
        links.append(CorrelationLink(2, 'aggregate_population', parent, child, f['operation'], f['phase'],
            (f['fact_id'],), (), key, detail, ('parent_child_not_automatically_RPC_or_causal',)).to_dict())
        entry = registry.lookup('dependency', f['fact_id'])
        if entry:
            links.append(CorrelationLink(3, 'aggregate_population', parent, child, f['operation'], f['phase'],
                (f['fact_id'],), tuple(sorted(entry['proof_refs'])), key, detail,
                ('instrumented_dependency_not_causality',)).to_dict())
    groups = defaultdict(lambda: defaultdict(list))
    for f in facts:
        if f['population'] in ('paired_client', 'paired_server', 'paired_gap'):
            groups[pair_key(f)][f['phase'], f['population']].append(f)
    for key, parts in sorted(groups.items()):
        cert = registry.lookup('pairing', key)
        all_facts = [f for group in parts.values() for f in group]
        alias = all_facts[0]['source_alias']
        source_audit = registry.source_audits[alias]
        verified_roles = registry.roles_verified(alias)
        if not cert or not verified_roles or source_audit.get('details', {}).get('pairing_status') != 'assessed_for_explicit_known_roles_only':
            limitations.append(dict(scope_key=key, reason_code='ROLES_UNVERIFIED' if not verified_roles else 'PAIRING_UNVERIFIED'))
            continue
        for phase in ('PRE', 'POST'):
            cs, ss = parts[phase, 'paired_client'], parts[phase, 'paired_server']
            if len(cs) != 1 or len(ss) != 1:
                limitations.append(dict(scope_key=key, phase=phase, reason_code='PAIRING_AMBIGUOUS'))
                continue
            c, s = cs[0], ss[0]
            cd, sd = c['filters'].get('paired_valid_duration_population_sha256'), s['filters'].get('paired_valid_duration_population_sha256')
            counts = ('n_rows', 'n_valid', 'n_null', 'n_invalid')
            valid = cd is not None and cd == sd and all(c['value'][k] == s['value'][k] for k in counts)
            valid = valid and c['filters'].get('join') == s['filters'].get('join') == 'trace_id_and_server_parent_equals_client_span'
            gaps = parts[phase, 'paired_gap']
            if gaps:
                valid = valid and len(gaps) == 1 and gaps[0]['filters'].get('paired_valid_duration_population_sha256') == cd
                valid = valid and all(gaps[0]['value'][k] == c['value'][k] for k in counts)
            if not valid:
                limitations.append(dict(scope_key=key, phase=phase, reason_code='POPULATION_MISMATCH'))
                continue
            coverage = next((x for x in source_audit.get('details', {}).get('coverage_by_phase', []) if x['phase'] == phase), None)
            refs = [c['fact_id'], s['fact_id']] + [g['fact_id'] for g in gaps]
            role_proof = registry.lookup('roles', alias)
            links.append(CorrelationLink(4, 'aggregate_population',
                registry.resolve(alias, c['relation']['caller']), registry.resolve(alias, c['relation']['callee']),
                c['operation'], phase, tuple(sorted(refs)), tuple(sorted(set(cert['proof_refs']) | set(role_proof['proof_refs']))), key,
                dict(valid_pairs=c['value']['n_valid'], identity_pairs=c['value']['n_rows'], pair_digest=cd,
                     client_fact=c['fact_id'], server_fact=s['fact_id'], gap_fact=gaps[0]['fact_id'] if gaps else None,
                     coverage=coverage), ('certified_extractor_population_not_reconstructed_examples', 'not_RTT_or_packet_loss')).to_dict())
    unique = {l['link_id']: l for l in links}
    return sorted(unique.values(), key=lambda l: l['link_id']), sorted(limitations, key=lambda x: identifier('', x))
