"""Scoped technical attestations. Hash binding verifies transport, not real-world truth."""
from collections import defaultdict

from .rule_models import EntityResolution, clone, comparison_key, digest, identifier, local_entity_key, pair_key, require

RAW_KINDS = {'metrics': 'metric_owner', 'logs': 'container', 'traces': 'span_owner'}
PAYLOAD_KEYS = {
    'identity': {'canonical_name', 'canonical_kind', 'members'},
    'comparability': {'key', 'stable_scale', 'stable_transform', 'stable_aggregation', 'stable_filters', 'stable_population', 'population_basis'},
    'measurement': {'key', 'metric_kind', 'ownership', 'purpose', 'owner_kind', 'physical_unit', 'physical_status'},
    'protocol': {'key', 'protocol', 'attribute', 'mapping', 'perspective', 'purpose', 'terminal'},
    'roles': {'source_alias', 'column', 'mapping'},
    'dependency': {'relation_fact_id', 'level'},
    'pairing': {'pair_key'},
    'hypothesis': {'key', 'hypothesis_id', 'premise_id', 'refutation_sha256', 'target_rule_id', 'target_premise_id'},
}


def entry_claim(entry):
    return {k: entry[k] for k in ('kind', 'version', 'scope', 'payload')}


class SemanticRegistry:
    def __init__(self, document, catalog, *, input_origin):
        doc = clone(document)
        require(set(doc) == {'registry_version', 'entries', 'proofs'} and doc['registry_version'] == '1.0.0', 'REGISTRY_SCHEMA')
        require(isinstance(doc['entries'], list) and isinstance(doc['proofs'], list), 'REGISTRY_SCHEMA')
        self.catalog = catalog
        self.facts = {f['fact_id']: f for f in catalog.document['facts']}
        self.descriptors = {s['alias']: s for s in catalog.manifest['sources']}
        self.manifest_sha = catalog.document['manifest_sha256']
        self.source_audits = {s['alias']: s for s in catalog.audit['sources']}
        keys = defaultdict(set)
        self.observed = set()
        for f in self.facts.values():
            keys[comparison_key(f)].add(f['source_alias'])
            if f['entity']:
                self.observed.add((f['source_alias'], RAW_KINDS[f['source']], f['entity']))
            for name in ('parent_owner', 'child_owner'):
                owner = (f['relation'] or {}).get(name)
                if owner:
                    self.observed.add((f['source_alias'], RAW_KINDS[f['source']], owner))
        proofs = {}
        for proof in doc['proofs']:
            require(set(proof) == {'proof_id', 'kind', 'scope', 'claim_sha256', 'evidence_sha256', 'origin', 'basis'}, 'REGISTRY_PROOF_SCHEMA')
            require(proof['kind'] in PAYLOAD_KEYS and isinstance(proof['basis'], str) and bool(proof['basis']), 'REGISTRY_PROOF_SCHEMA')
            require(proof['origin'] in ('synthetic_fixture', 'instrumentation_contract', 'technical_documentation'), 'REGISTRY_PROOF_SCHEMA')
            require(input_origin == 'synthetic' or proof['origin'] != 'synthetic_fixture', 'REGISTRY_SYNTHETIC_PROOF')
            self._scope(proof['scope'])
            for key in ('claim_sha256', 'evidence_sha256'):
                require(isinstance(proof[key], str) and len(proof[key]) == 64 and all(c in '0123456789abcdef' for c in proof[key]), 'REGISTRY_PROOF_SCHEMA')
            require(proof['proof_id'] == identifier('proof-', {k: v for k, v in proof.items() if k != 'proof_id'}), 'REGISTRY_PROOF_HASH')
            require(proof['proof_id'] not in proofs, 'REGISTRY_DUPLICATE_PROOF')
            proofs[proof['proof_id']] = proof
        self._entries = []
        self.identities = {}
        self.proposals = set()
        seen = set()
        slots = set()
        for entry in doc['entries']:
            require(set(entry) == {'entry_id', 'version', 'kind', 'status', 'scope', 'payload', 'proof_refs'}, 'REGISTRY_ENTRY_SCHEMA')
            require(entry['kind'] in PAYLOAD_KEYS and entry['version'] == '1.0.0' and
                    entry['status'] in ('verified', 'proposed', 'unresolved'), 'REGISTRY_ENTRY_SCHEMA')
            require(isinstance(entry['payload'], dict) and set(entry['payload']) == PAYLOAD_KEYS[entry['kind']], 'REGISTRY_ENTRY_SCHEMA')
            self._scope(entry['scope'])
            require(entry['entry_id'] == identifier('entry-', entry_claim(entry)), 'REGISTRY_ENTRY_HASH')
            require(entry['entry_id'] not in seen, 'REGISTRY_DUPLICATE_ENTRY')
            seen.add(entry['entry_id'])
            require(isinstance(entry['proof_refs'], list) and len(set(entry['proof_refs'])) == len(entry['proof_refs']), 'REGISTRY_PROOF_REFERENCE')
            for ref in entry['proof_refs']:
                require(ref in proofs and proofs[ref]['kind'] == entry['kind'] and proofs[ref]['scope'] == entry['scope'] and
                        proofs[ref]['claim_sha256'] == digest(entry_claim(entry)), 'REGISTRY_PROOF_REFERENCE')
            require(entry['status'] != 'verified' or bool(entry['proof_refs']), 'REGISTRY_PROOF_REQUIRED')
            p = entry['payload']
            if entry['kind'] in ('comparability', 'measurement', 'protocol', 'hypothesis'):
                require(p['key'] in keys and keys[p['key']] <= set(entry['scope']['source_aliases']), 'REGISTRY_SCOPE_MISMATCH')
            if entry['kind'] == 'comparability':
                require(all(type(p[k]) is bool for k in ('stable_scale', 'stable_transform', 'stable_aggregation', 'stable_filters', 'stable_population')), 'REGISTRY_ENTRY_SCHEMA')
                require(p['population_basis'] in ('captured_records', 'unverified'), 'REGISTRY_ENTRY_SCHEMA')
            elif entry['kind'] == 'measurement':
                require(p['metric_kind'] in ('gauge', 'counter', 'rate', 'quantile_series', 'duration', 'unknown') and
                        p['ownership'] in ('own', 'remote', 'unknown') and p['owner_kind'] in ('service', 'container', 'unknown') and
                        p['purpose'] in ('resource', 'business', 'telemetry_export', 'health_check', 'unclassified') and
                        p['physical_status'] in ('confirmed', 'proposed', 'unknown', 'not_applicable') and isinstance(p['physical_unit'], str), 'REGISTRY_ENTRY_SCHEMA')
                if entry['status'] == 'verified':
                    for f in self.facts.values():
                        if comparison_key(f) == p['key'] and f['filters'].get('metric_kind', 'unknown') != 'unknown':
                            require(f['filters']['metric_kind'] == p['metric_kind'], 'CONFIG_INVALID')
                        if comparison_key(f) == p['key'] and f['source'] == 'traces' and f['statistic'] == 'distribution_summary':
                            require(p['metric_kind'] in ('duration', 'unknown'), 'CONFIG_INVALID')
            elif entry['kind'] == 'protocol':
                require(isinstance(p['protocol'], str) and bool(p['protocol']) and isinstance(p['attribute'], str) and
                        isinstance(p['mapping'], dict) and type(p['terminal']) is bool and
                        p['perspective'] in ('client', 'server', 'unknown') and
                        p['purpose'] in ('business', 'telemetry_export', 'health_check', 'unclassified'), 'REGISTRY_ENTRY_SCHEMA')
                require(all(isinstance(k, str) and k.lstrip('-').isdigit() and v in ('success', 'functional_failure', 'communication_failure', 'unknown') for k, v in p['mapping'].items()), 'REGISTRY_ENTRY_SCHEMA')
            elif entry['kind'] == 'roles':
                require(p['source_alias'] in entry['scope']['source_aliases'] and isinstance(p['column'], str) and
                        isinstance(p['mapping'], dict) and all(v in ('CLIENT', 'SERVER', 'UNKNOWN') for v in p['mapping'].values()), 'REGISTRY_ENTRY_SCHEMA')
            elif entry['kind'] == 'dependency':
                require(p['relation_fact_id'] in self.facts and self.facts[p['relation_fact_id']]['statistic'] == 'relation_record_count' and
                        self.facts[p['relation_fact_id']]['source_alias'] in entry['scope']['source_aliases'] and p['level'] == 3, 'REGISTRY_DEPENDENCY')
            elif entry['kind'] == 'pairing':
                require(p['pair_key'] in {pair_key(f) for f in self.facts.values() if f['population'] in ('paired_client', 'paired_server', 'paired_gap')}, 'REGISTRY_PAIRING')
            elif entry['kind'] == 'hypothesis':
                require(all(isinstance(p[k], str) and bool(p[k]) for k in p), 'REGISTRY_ENTRY_SCHEMA')
            if entry['kind'] == 'identity':
                self._identity(entry)
            elif entry['status'] == 'verified':
                slot = (entry['kind'], p.get('key', p.get('source_alias', p.get('relation_fact_id', p.get('pair_key')))), p.get('hypothesis_id'))
                require(slot not in slots, 'CONFIG_INVALID')
                slots.add(slot)
            self._entries.append(entry)
            entry['proof_refs'].sort()
        doc['entries'] = sorted(doc['entries'], key=lambda x: x['entry_id'])
        doc['proofs'] = sorted(doc['proofs'], key=lambda x: x['proof_id'])
        self.sha256 = digest(doc)

    def _scope(self, scope):
        require(isinstance(scope, dict) and set(scope) == {'manifest_sha256', 'source_aliases'} and
                scope['manifest_sha256'] == self.manifest_sha and isinstance(scope['source_aliases'], list) and
                bool(scope['source_aliases']) and len(set(scope['source_aliases'])) == len(scope['source_aliases']) and
                set(scope['source_aliases']) <= set(self.descriptors), 'REGISTRY_SCOPE_MISMATCH')

    def _identity(self, entry):
        p = entry['payload']
        require(p['canonical_kind'] == 'service' and isinstance(p['canonical_name'], str) and bool(p['canonical_name']) and
                isinstance(p['members'], list) and bool(p['members']), 'REGISTRY_IDENTITY')
        members = []
        for m in p['members']:
            require(set(m) == {'source_alias', 'raw_kind', 'raw_name'} and m['source_alias'] in entry['scope']['source_aliases'], 'REGISTRY_IDENTITY')
            descriptor = self.descriptors[m['source_alias']]
            require(descriptor['source'] in RAW_KINDS and m['raw_kind'] == RAW_KINDS[descriptor['source']] and isinstance(m['raw_name'], str), 'REGISTRY_IDENTITY')
            key = (m['source_alias'], m['raw_kind'], m['raw_name'])
            if entry['status'] == 'verified':
                require(key in self.observed, 'REGISTRY_IDENTITY_NOT_OBSERVED')
            members.append(key)
        require(p['canonical_name'] in {m[2] for m in members}, 'REGISTRY_IDENTITY_NOT_OBSERVED')
        if entry['status'] != 'verified':
            self.proposals.update(members)
            return
        canonical_key = identifier('service-', dict(manifest_sha256=self.manifest_sha, name=p['canonical_name'], kind='service'))
        for member in members:
            require(member not in self.identities or self.identities[member][0] == canonical_key, 'CONFIG_INVALID')
            old_refs = self.identities.get(member, (None, None, ()))[2]
            self.identities[member] = (canonical_key, p['canonical_name'], tuple(sorted(set(old_refs) | set(entry['proof_refs']))))

    def resolve(self, source_alias, raw_name):
        if raw_name is None:
            return None
        d = self.descriptors[source_alias]
        raw_kind = RAW_KINDS[d['source']]
        member = (source_alias, raw_kind, raw_name)
        canonical_key, name, refs = self.identities.get(member, (None, None, ()))
        return EntityResolution(local_entity_key(self.manifest_sha, source_alias, d['sha256'], raw_kind, raw_name),
            raw_name, raw_kind, source_alias, canonical_key, name,
            'verified' if canonical_key else 'proposed' if member in self.proposals else 'unresolved', refs).to_dict()

    def lookup(self, kind, key):
        for e in self._entries:
            if e['kind'] == kind and e['status'] == 'verified':
                p = e['payload']
                if kind == 'hypothesis' and isinstance(key, tuple):
                    if (p['key'], p['hypothesis_id']) == key:
                        return clone(e)
                elif key in (p.get('key'), p.get('source_alias'), p.get('relation_fact_id'), p.get('pair_key')):
                    return clone(e)
        return None

    def comparable(self, fact):
        e = self.lookup('comparability', comparison_key(fact))
        return bool(e and all(e['payload'][k] for k in ('stable_scale', 'stable_transform', 'stable_aggregation', 'stable_filters', 'stable_population')))

    def physical(self, fact):
        e = self.lookup('measurement', comparison_key(fact))
        return bool(e and e['payload']['physical_status'] == 'confirmed' and fact['unit']['unit'] != 'unknown' and
                    fact['unit']['status'] == 'documented' and e['payload']['physical_unit'] == fact['unit']['unit'] and
                    e['payload']['metric_kind'] != 'unknown')

    def roles_verified(self, alias):
        e = self.lookup('roles', alias)
        if not e:
            return False
        column = e['payload']['column']
        config = self.catalog.document['semantic_config']['traces']
        return (column == config['role_column'] and column in {c['name'] for c in self.descriptors[alias]['schema_columns']} and
                e['payload']['mapping'].get('CLIENT') == 'CLIENT' and e['payload']['mapping'].get('SERVER') == 'SERVER')
