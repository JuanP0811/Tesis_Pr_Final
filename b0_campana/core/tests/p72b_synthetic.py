"""Artificial observables + instrument contracts; no case answers reach the method."""
import copy
import json
from pathlib import Path

import pyarrow as pa

from rca_b0.fact_catalog import validate_catalog
from rca_b0.extraction import extract_bundle
from rca_b0.models import ExtractionConfig, LogProfile, TraceProfile
from rca_b0.ranking import evaluate_decision
from rca_b0.rule_models import comparison_key, digest, identifier
from rca_b0.rules import evaluate_catalog
from rca_b0.semantic_registry import RAW_KINDS
from p72_synthetic import (attest, capture, change_parameters, configuration, coverage,
                          profile, registry_for, trace_table)

POLICY = json.loads((Path(__file__).parents[1]/'configs/ranking_synthetic_v1.json').read_text(encoding='utf-8'))


def bind_document(registry, entry, document, contracts):
    old = entry['proof_refs'][0]
    proof = next(p for p in registry['proofs'] if p['proof_id'] == old)
    proof['evidence_sha256'] = digest(document)
    proof['proof_id'] = identifier('proof-', {k: v for k, v in proof.items() if k != 'proof_id'})
    entry['proof_refs'] = [proof['proof_id']]
    contracts[proof['proof_id']] = document


def decision_fixture(root, *, states=None, intrinsic=('service-a',), identity_status='verified',
                     traces=False, roles=True, protocol=True, duration_unit='ms',
                     logs=0, event_bridge=False, event_ids=True, refute=False, equivalents=1, extra_signals=None):
    states = states if states is not None else {'service-a': (1., 3., 5., 7.)}
    tables = {}
    if states:
        tables['metrics'] = pa.table({'time': pa.array([0, 1, 720, 721], type=pa.int64()),
            **{name+'_state': pa.array(values, type=pa.float64()) for name, values in states.items()},
            **{field: pa.array(values, type=pa.float64()) for field, values in (extra_signals or {}).items()}})
    if traces:
        table = trace_table(roles=roles)
        if event_bridge:
            table = table.take(pa.array([0, 1, 4, 5]))
        tables['traces'] = table
    if logs:
        tables['logs'] = pa.table({'timestamp': pa.array([0]*logs+[720]*logs, type=pa.int64()),
            'container_name': ['service-a']*(2*logs), 'message': ['captured synthetic record']*(2*logs)})
        if event_bridge:
            tables['logs'] = tables['logs'].append_column('eventID', pa.array(['pre-trace-0-CLIENT']*logs+['post-trace-0-CLIENT']*logs))
    inputs = capture(root, tables, metric_kind='gauge', role_column='role' if traces and roles else None,
                     duration_unit=duration_unit)
    if event_bridge:
        doc, audit = extract_bundle(root, config=ExtractionConfig(logs=LogProfile(event_id_column='eventID' if event_ids else None),
            traces=TraceProfile(role_column='role' if roles else None)))
        inputs = doc, audit, inputs[2]
    catalog = validate_catalog(*inputs)
    registry = registry_for(inputs, measurement=False, protocol=protocol, dependency=traces)
    contracts = {}
    predicate = copy.deepcopy(POLICY['witness_templates'][0]['predicate'])
    seen = set()
    for fact in catalog.document['facts']:
        key = comparison_key(fact)
        if fact['statistic'] != 'distribution_summary' or key in seen:
            continue
        seen.add(key)
        trace = fact['source'] == 'traces'
        entry = attest(registry, catalog, 'measurement', dict(key=key, metric_kind='duration' if trace else 'gauge',
            ownership='own' if not trace or fact['population'] in ('server_total', 'paired_server') else 'remote',
            purpose='business' if trace or fact['entity'] in intrinsic else 'resource', owner_kind='service',
            physical_unit=fact['unit']['unit'], physical_status='confirmed' if fact['unit']['unit'] != 'unknown' else 'unknown'),
            [fact['source_alias']])
        if not trace and fact['entity'] in intrinsic:
            doc = dict(contract_version='1.0.0', kind='owned_state_localization',
                manifest_sha256=catalog.document['manifest_sha256'], scope_key=key, predicate_sha256=digest(predicate),
                property_semantics='intrinsic_internal_state_violation', intrinsic_owner_only=True,
                excludes_remote_outcomes=True, provenance_group=identifier('acquisition-', dict(alias=fact['source_alias'], scope=key)),
                independent_of=[])
            bind_document(registry, entry, doc, contracts)
    observed = {}
    for fact in catalog.document['facts']:
        owners = [fact['entity']] + [(fact['relation'] or {}).get(k) for k in ('parent_owner', 'child_owner')]
        for name in owners:
            if name:
                observed.setdefault(name, set()).add((fact['source_alias'], RAW_KINDS[fact['source']]))
    identities = {}
    for name, members in sorted(observed.items()):
        identities[name] = attest(registry, catalog, 'identity', dict(canonical_name=name, canonical_kind='service',
            members=[dict(source_alias=alias, raw_kind=kind, raw_name=name) for alias, kind in sorted(members)]),
            [alias for alias, _ in members], status=identity_status)
    if event_bridge:
        members = [f for f in catalog.document['facts'] if f['phase'] == 'POST' and
                (f['source'] == 'logs' or f['source'] == 'traces' and f['entity'] == 'service-a' and f['population'] == 'client_total')]
        doc = dict(contract_version='1.0.0', kind='event_population_bridge',
            manifest_sha256=catalog.document['manifest_sha256'], fact_refs=sorted(f['fact_id'] for f in members), phase='POST',
            event_identity_sha256=digest(dict(trace_id='post-trace-0', span_id='post-trace-0-CLIENT')),
            coverage='complete_single_attempt_population',
            id_binding=dict(contract='log_event_equals_span_attempt_v1', log_event_id='post-trace-0-CLIENT',
                            trace_id='post-trace-0', span_id='post-trace-0-CLIENT'),
            population_bindings=[dict(fact_id=f['fact_id'], record_count=f['scopes'][0]['n_rows'],
                selection_sha256=f['scopes'][0]['selection_sha256']) for f in sorted(members, key=lambda f: f['fact_id'])])
        bind_document(registry, identities['service-a'], doc, contracts)
    profiles = [profile('R-LA', 'S', change_parameters(), 'local-'+str(i)) for i in range(equivalents)]
    profiles += [profile('R-HC', 'alternative', dict(**coverage(), hypothesis_id='intrinsic-state-observation',
        premise_id='owned-state-predicate', predicate=predicate, require_physical_unit=False), 'positive-state'),
        profile('R-IM', 'C', {}, 'context'),
        profile('R-CF', 'E', dict(min_valid_samples=1, min_valid_fraction=1., coverage_basis='documented_population'), 'functional'),
        profile('R-QA', 'scope', dict(dimensions=['availability', 'rule_eligibility']), 'quality')]
    if refute:
        pred = dict(op='le', left=dict(slot='post', statistic='min'), right=dict(constant=6.))
        params = dict(**coverage(), hypothesis_id='necessary-intrinsic-bound', premise_id='minimum-bound', predicate=pred,
            require_physical_unit=False, target_rule_id='local-0')
        profiles.append(profile('R-HC', 'refutation', params, 'refute'))
        for fact in catalog.document['facts']:
            if fact['statistic'] == 'distribution_summary' and fact['phase'] == 'PRE':
                attest(registry, catalog, 'hypothesis', dict(key=comparison_key(fact), hypothesis_id=params['hypothesis_id'],
                    premise_id=params['premise_id'], refutation_sha256=digest(pred), target_rule_id='local-0',
                    target_premise_id='rule_assumption:local-0'), [fact['source_alias']])
    config = configuration(*profiles)
    rule_run = evaluate_catalog(catalog, config, registry, input_origin='synthetic')
    return dict(inputs=inputs, catalog=catalog, rule_configuration=config, semantic_registry=registry,
                technical_contracts=contracts, rule_run=rule_run, policy=copy.deepcopy(POLICY))


def dependencies(fixture):
    return {k: fixture[k] for k in ('catalog', 'rule_configuration', 'semantic_registry', 'technical_contracts')} | {'input_origin': 'synthetic'}


def decide(fixture, **overrides):
    return evaluate_decision(overrides.get('rule_run', fixture['rule_run']), overrides.get('policy', fixture['policy']),
                             **(dependencies(fixture) | {k: v for k, v in overrides.items() if k not in ('rule_run', 'policy')}))
