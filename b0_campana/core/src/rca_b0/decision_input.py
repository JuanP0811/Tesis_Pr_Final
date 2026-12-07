"""Pure, replay-verified Hito-1 boundary and already-authorized proof content.

RuleRun does not embed Facts or receipt bodies. Replaying its pinned dependencies
is necessary to validate reference membership and semantics, not just JSON shape.
"""
import hashlib

from .contracts import reject_private_metadata, strict_json
from .rule_models import clone, comparison_key, digest, integer, require
from .rules import evaluate_catalog, validate_rule_run
from .semantic_registry import SemanticRegistry


def normalize_run(document):
    result = clone(document)
    require(isinstance(result, dict), 'DECISION_INPUT_SCHEMA')
    reject_private_metadata(result)
    require(isinstance(result.get('analytical'), dict), 'DECISION_INPUT_SCHEMA')
    duplicates = {}
    for field, key in (('entities', 'local_key'), ('correlations', 'link_id'),
                       ('evaluations', 'evaluation_id'), ('findings', 'finding_id'),
                       ('invalidations', 'finding_id')):
        rows = result['analytical'].get(field)
        require(isinstance(rows, list), 'DECISION_INPUT_SCHEMA')
        unique = {}
        for row in rows:
            require(isinstance(row, dict) and isinstance(row.get(key), str), 'DECISION_INPUT_SCHEMA')
            name = row[key]
            require(name not in unique or unique[name] == row, 'DECISION_DUPLICATE_CONFLICT')
            unique[name] = row
        duplicates[field] = len(rows)-len(unique)
        result['analytical'][field] = sorted(unique.values(), key=lambda x: x[key])
    limits = result['analytical'].get('correlation_limitations')
    require(isinstance(limits, list), 'DECISION_INPUT_SCHEMA')
    result['analytical']['correlation_limitations'] = sorted(limits, key=digest)
    validate_rule_run(result)
    return result, duplicates


def verify_input(document, catalog, rule_configuration, semantic_registry, *, input_origin):
    run, duplicates = normalize_run(document)
    reject_private_metadata(rule_configuration)
    reject_private_metadata(semantic_registry)
    replay, _ = normalize_run(evaluate_catalog(catalog, rule_configuration, semantic_registry, input_origin=input_origin))
    require(run == replay, 'DECISION_RULE_RUN_REPLAY_MISMATCH')
    registry = SemanticRegistry(semantic_registry, catalog, input_origin=input_origin)
    return run, registry, duplicates


def load_rule_run_bytes(raw, *, sha256, max_artifact_bytes):
    """Pinned bytes only, no paths; strict_json additionally enforces its 1 MiB cap."""
    require(integer(max_artifact_bytes, 1) and type(raw) is bytes and len(raw) <= max_artifact_bytes,
            'DECISION_ARTIFACT_LIMIT')
    require(hashlib.sha256(raw).hexdigest() == sha256, 'DECISION_ARTIFACT_HASH')
    result = strict_json(raw)
    normalize_run(result)
    return result  # full dependency verification remains mandatory at evaluation


def authorized_proofs(run):
    refs = set()
    def visit(obj):
        if isinstance(obj, dict):
            for key, value in obj.items():
                if key in ('proof_refs', 'scoped_semantic_proof_refs'):
                    refs.update(value)
                else:
                    visit(value)
        elif isinstance(obj, list):
            for item in obj:
                visit(item)
    visit(run['analytical'])
    return refs


def verify_contracts(documents, run, catalog, semantic_registry):
    """Dereference receipt evidence hashes; cannot introduce a new proof or service.

These documents describe instrumentation, never a case answer. Receipt binding
does not itself certify the physical truth or scientific approval of a document.
"""
    docs = clone(documents)
    require(isinstance(docs, dict), 'DECISION_CONTRACT_SCHEMA')
    reject_private_metadata(docs)
    allowed = authorized_proofs(run)
    proofs = {p['proof_id']: p for p in semantic_registry['proofs']}
    facts = {f['fact_id']: f for f in catalog.document['facts']}
    authorized_facts = {ref for e in run['analytical']['evaluations'] for ref in e['factual_refs']}
    authorized_facts |= {ref for link in run['analytical']['correlations'] for ref in link['fact_refs']}
    result = {}
    common = {'contract_version', 'kind', 'manifest_sha256'}
    owned = {'scope_key', 'predicate_sha256', 'property_semantics', 'intrinsic_owner_only',
             'excludes_remote_outcomes', 'provenance_group', 'independent_of'}
    bridge = {'fact_refs', 'event_identity_sha256', 'phase', 'coverage', 'id_binding', 'population_bindings'}
    for ref, doc in docs.items():
        require(ref in allowed and ref in proofs, 'DECISION_UNAUTHORIZED_PROOF')
        proof = proofs[ref]
        require(digest(doc) == proof['evidence_sha256'], 'DECISION_CONTRACT_HASH')
        require(isinstance(doc, dict) and doc.get('contract_version') == '1.0.0' and
                doc.get('manifest_sha256') == run['analytical']['manifest_sha256'], 'DECISION_CONTRACT_SCOPE')
        kind = doc.get('kind')
        require(kind in ('owned_state_localization', 'event_population_bridge'), 'DECISION_CONTRACT_SCHEMA')
        require(set(doc) == common | (owned if kind == 'owned_state_localization' else bridge), 'DECISION_CONTRACT_SCHEMA')
        if kind == 'owned_state_localization':
            require(proof['kind'] == 'measurement', 'DECISION_CONTRACT_SCOPE')
            require(doc['property_semantics'] == 'intrinsic_internal_state_violation' and
                    type(doc['intrinsic_owner_only']) is bool and type(doc['excludes_remote_outcomes']) is bool,
                    'DECISION_CONTRACT_SCHEMA')
            require(isinstance(doc['predicate_sha256'], str) and len(doc['predicate_sha256']) == 64 and
                    all(c in '0123456789abcdef' for c in doc['predicate_sha256']), 'DECISION_CONTRACT_SCHEMA')
            require(isinstance(doc['provenance_group'], str) and bool(doc['provenance_group']) and
                    isinstance(doc['independent_of'], list) and all(isinstance(x, str) and x for x in doc['independent_of']) and
                    len(set(doc['independent_of'])) == len(doc['independent_of']) and
                    doc['provenance_group'] not in doc['independent_of'], 'DECISION_CONTRACT_SCHEMA')
            entries = [e for e in semantic_registry['entries'] if ref in e['proof_refs'] and e['kind'] == 'measurement']
            require(any(e['payload']['key'] == doc['scope_key'] for e in entries), 'DECISION_CONTRACT_SCOPE')
        else:
            require(isinstance(doc['fact_refs'], list) and bool(doc['fact_refs']) and
                    len(set(doc['fact_refs'])) == len(doc['fact_refs']) and set(doc['fact_refs']) <= set(facts) & authorized_facts,
                    'DECISION_CONTRACT_REFERENCE')
            require(doc['coverage'] == 'complete_single_attempt_population' and doc['phase'] == 'POST',
                    'DECISION_CONTRACT_SCHEMA')
            require(isinstance(doc['event_identity_sha256'], str) and len(doc['event_identity_sha256']) == 64 and
                    all(c in '0123456789abcdef' for c in doc['event_identity_sha256']), 'DECISION_CONTRACT_SCHEMA')
            require(all(facts[k]['phase'] == doc['phase'] and facts[k]['source_alias'] in proof['scope']['source_aliases']
                        for k in doc['fact_refs']), 'DECISION_CONTRACT_SCOPE')
            # Aggregate sample examples are never used as a complete event bridge.
            require(len({facts[k]['operation'] for k in doc['fact_refs'] if facts[k]['operation'] is not None}) <= 1,
                    'DECISION_CONTRACT_SCOPE')
            binding = doc['id_binding']
            require(isinstance(binding, dict) and set(binding) == {'contract', 'log_event_id', 'trace_id', 'span_id'} and
                    binding['contract'] == 'log_event_equals_span_attempt_v1' and
                    all(isinstance(binding[k], str) and binding[k] for k in ('log_event_id', 'trace_id', 'span_id')) and
                    binding['log_event_id'] == binding['span_id'], 'DECISION_EVENT_BRIDGE_UNVERIFIED')
            require(doc['event_identity_sha256'] == digest(dict(trace_id=binding['trace_id'], span_id=binding['span_id'])),
                    'DECISION_EVENT_BRIDGE_UNVERIFIED')
            require(isinstance(doc['population_bindings'], list), 'DECISION_EVENT_BRIDGE_UNVERIFIED')
            populations = {}
            for population in doc['population_bindings']:
                require(isinstance(population, dict) and set(population) == {'fact_id', 'record_count', 'selection_sha256'} and
                        population['fact_id'] in doc['fact_refs'] and population['fact_id'] not in populations,
                        'DECISION_EVENT_BRIDGE_UNVERIFIED')
                populations[population['fact_id']] = population
            require(set(populations) == set(doc['fact_refs']), 'DECISION_EVENT_BRIDGE_UNVERIFIED')
            kinds = set()
            for fact_id in doc['fact_refs']:
                f, pop = facts[fact_id], populations[fact_id]
                scope, value = f['scopes'][0], f['value']
                require(integer(pop['record_count'], 1) and pop['record_count'] == scope['n_rows'] and
                        pop['selection_sha256'] == scope['selection_sha256'], 'DECISION_EVENT_BRIDGE_UNVERIFIED')
                if f['source'] == 'logs':
                    kinds.add('logs')
                    require(f['filters']['event_id_column'] is not None and value['unique_verified_event_ids'] == 1 and
                            value['records_with_event_id'] == scope['n_rows'] and value['records_without_event_id'] == 0,
                            'DECISION_EVENT_BRIDGE_UNVERIFIED')
                else:
                    kinds.add('traces')
                    require(f['source'] == 'traces' and f['population'] == 'client_total' and scope['n_rows'] == 1 and
                            len(value.get('id_examples', [])) == 1 and
                            value['id_examples'][0]['trace_id'] == binding['trace_id'] and
                            value['id_examples'][0]['span_id'] == binding['span_id'], 'DECISION_EVENT_BRIDGE_UNVERIFIED')
            require(kinds == {'logs', 'traces'}, 'DECISION_EVENT_BRIDGE_UNVERIFIED')
        result[ref] = doc
    return result
