"""Opt-in factual correlation and explanations. No scoring or semantic-role inference."""
from collections import Counter, defaultdict
import math

from ..rule_models import digest, require

VERSION = '1.0.0-factual'
REFERENCE_FIELDS = ('fact_refs', 'derived_refs', 'basis_refs', 'evaluation_refs', 'qa_refs', 'finding_refs')
MAX_RECORDS = 1000000
ROW_FIELDS = {'row_index', 'trace_id', 'span_id', 'parent_span_id', 'owner', 'operation', 'timestamp_ns', 'duration'}


def _hash(value):
    return isinstance(value, str) and len(value) == 64 and all(c in '0123456789abcdef' for c in value)


def validate_scope(scope):
    require(type(scope) is dict and set(scope) == {'manifest_sha256', 'source_sha256', 'source_alias', 'windows'}, 'INTERPRETATION_SCOPE')
    require(_hash(scope['manifest_sha256']) and _hash(scope['source_sha256']) and
            isinstance(scope['source_alias'], str) and bool(scope['source_alias']), 'INTERPRETATION_SCOPE')
    windows = scope['windows']
    require(type(windows) is dict and set(windows) == {'reference', 'analysis'}, 'INTERPRETATION_WINDOWS')
    for w in windows.values():
        require(type(w) is dict and set(w) == {'start', 'end_exclusive'} and
                all(type(x) is int for x in w.values()) and 0 <= w['start'] < w['end_exclusive'], 'INTERPRETATION_WINDOWS')
    require(windows['reference']['end_exclusive'] == windows['analysis']['start'], 'INTERPRETATION_WINDOWS')


def _phase(tick, scope):
    if tick is None:
        return None
    for name, phase in (('reference', 'PRE'), ('analysis', 'POST')):
        w = scope['windows'][name]
        if w['start'] * 10**9 <= tick < w['end_exclusive'] * 10**9:
            return phase
    return None


def _identity(value):
    return isinstance(value, str) and bool(value.strip())


def _cycles(parents):
    """Linear functional-graph walk; never recurse on user-sized traces."""
    done, cycles = set(), set()
    for start in parents:
        path, positions = [], {}
        key = start
        while key in parents and key not in done and key not in positions:
            positions[key] = len(path)
            path.append(key)
            key = parents[key]
        if key in positions:
            cycles.update(path[positions[key]:])
        done.update(path)
    return cycles


def correlate_spans(records, scope, *, checkpoint=lambda: None):
    """Reconstruct same-source ID links, including explicit reasons for unusable links.

    IDs/owners/operations are literal. Linked events are not automatically RPCs,
    CLIENT/SERVER spans, independent support or physical network-time measurements.
    """
    validate_scope(scope)
    require(type(records) is list and len(records) <= MAX_RECORDS, 'INTERPRETATION_RECORD_LIMIT')
    nodes, row_indices, issues = {}, set(), []
    duplicate_rows = 0
    for count, row in enumerate(records):
        if count % 1024 == 0:
            checkpoint()
        require(type(row) is dict and set(row) == ROW_FIELDS, 'INTERPRETATION_ROW')
        index = row['row_index']
        require(type(index) is int and index >= 0 and index not in row_indices, 'INTERPRETATION_ROW_LOCATOR')
        row_indices.add(index)
        require(all(row[k] is None or isinstance(row[k], str) for k in
                    ('trace_id', 'span_id', 'parent_span_id', 'owner', 'operation')), 'INTERPRETATION_ID_TYPE')
        require(row['timestamp_ns'] is None or type(row['timestamp_ns']) is int, 'INTERPRETATION_CLOCK_TYPE')
        duration = row['duration']
        require(duration is None or type(duration) in (int, float), 'INTERPRETATION_DURATION_TYPE')
        valid = duration is not None and (type(duration) is int or math.isfinite(duration)) and duration >= 0
        duration_status = 'missing' if duration is None else 'finite_nonnegative' if valid else 'invalid'
        payload = {k: v for k, v in row.items() if k not in ('row_index', 'duration')}
        payload.update(duration=duration if valid else None, duration_status=duration_status,
                       invalid_duration_token=repr(duration) if duration_status == 'invalid' else None)
        if not _identity(row['trace_id']) or not _identity(row['span_id']):
            issues.append(dict(row_indices=[index], reason='MISSING_EVENT_ID', event_ref=None))
            continue
        key = (row['trace_id'], row['span_id'])
        signature = digest(payload)
        if key in nodes:
            require(nodes[key]['signature'] == signature, 'INTERPRETATION_EVENT_ID_CONFLICT')
            nodes[key]['rows'].append(index)
            duplicate_rows += 1
            continue
        event = digest([scope['source_sha256'], *key])
        nodes[key] = dict(payload=payload, signature=signature, rows=[index], event_ref='event-' + event,
                          phase=_phase(row['timestamp_ns'], scope))
    parents, children = {}, defaultdict(list)
    for key, node in nodes.items():
        parent_id = node['payload']['parent_span_id']
        if _identity(parent_id):
            parent = (key[0], parent_id)
            if parent in nodes:
                parents[key] = parent
                children[parent].append(key)
            else:
                issues.append(dict(row_indices=sorted(node['rows']), reason='PARENT_NOT_CAPTURED_IN_SAME_TRACE', event_ref=node['event_ref']))
        if node['phase'] is None:
            issues.append(dict(row_indices=sorted(node['rows']), reason='MISSING_OR_OUTSIDE_WINDOW_TIMESTAMP', event_ref=node['event_ref']))
    cycles = _cycles(parents)
    links = []
    for count, child in enumerate(sorted(parents)):
        if count % 1024 == 0:
            checkpoint()
        parent = parents[child]
        p, c = nodes[parent], nodes[child]
        pp, cp = p['payload'], c['payload']
        reasons = []
        if parent == child:
            reasons.append('SELF_PARENT')
        if child in cycles:
            reasons.append('CYCLIC_PARENTAGE')
        if p['phase'] is None or c['phase'] is None:
            reasons.append('MISSING_OR_OUTSIDE_WINDOW_TIMESTAMP')
        elif p['phase'] != c['phase']:
            reasons.append('CROSS_PHASE_LINK')
        if pp['timestamp_ns'] is not None and cp['timestamp_ns'] is not None and pp['timestamp_ns'] > cp['timestamp_ns']:
            reasons.append('CHILD_STARTS_BEFORE_PARENT')
        unique_child = len(children[parent]) == 1
        rows_p, rows_c = sorted(p['rows']), sorted(c['rows'])
        link = dict(parent_event_ref=p['event_ref'], child_event_ref=c['event_ref'],
            parent_rows=rows_p, child_rows=rows_c, trace_id=child[0], parent_span_id=parent[1], child_span_id=child[1],
            parent_owner=pp['owner'], child_owner=cp['owner'], parent_operation=pp['operation'], child_operation=cp['operation'],
            parent_phase=p['phase'], child_phase=c['phase'],
            same_literal_operation=bool(_identity(pp['operation']) and pp['operation'] == cp['operation']),
            unique_child_for_parent=unique_child, parent_child_count=len(children[parent]),
            status='consistent_id_link' if not reasons else 'not_assessable', reason_codes=sorted(reasons),
            support_atoms=sorted([p['event_ref'], c['event_ref']]),
            overlap_scope_id='captured-trace-' + digest([scope['source_sha256'], child[0]]),
            parent_duration_native=pp['duration'], child_duration_native=cp['duration'],
            parent_duration_status=pp['duration_status'], child_duration_status=cp['duration_status'],
            role_status='unknown', rpc_direction_status='not_established',
            duration_difference_status='not_assessable', duration_difference=None,
            duration_difference_reason='CROSS_SPAN_UNIT_SCALE_AND_INSTRUMENTATION_NOT_ACCREDITED',
            independence_status='not_established', score_contribution=0)
        link['link_id'] = 'id-link-' + digest(link)
        links.append(link)
    for node in nodes.values():
        if node['payload']['duration_status'] != 'finite_nonnegative':
            issues.append(dict(row_indices=sorted(node['rows']), reason='DURATION_' + node['payload']['duration_status'].upper(), event_ref=node['event_ref']))
    issues.sort(key=lambda x: (x['row_indices'], x['reason']))
    scope_copy = dict(scope, windows={k: dict(v) for k, v in scope['windows'].items()})
    return dict(scope=scope_copy, input_rows=len(records), unique_events=len(nodes), duplicate_rows=duplicate_rows,
        links=sorted(links, key=lambda x: x['link_id']), issues=issues,
        coverage=dict(resolved_id_links=len(links), consistent_id_links=sum(l['status'] == 'consistent_id_link' for l in links),
            parents_with_multiple_children=sum(len(v) > 1 for v in children.values()), cyclic_events=len(cycles),
            linked_unique_atoms=len({a for l in links for a in l['support_atoms']})),
        semantic_status='factual_only_not_rpc_or_causality', scored=False)


def explain_publication(views, *, publication_sha256, correlation=None):
    """Explain every ranked candidate using existing references; never recompute S."""
    require(_hash(publication_sha256), 'INTERPRETATION_PUBLICATION_PIN')
    rank_doc = views['ranking_decision_v2']
    rank = rank_doc['analytical']
    evidence = views['evidence_audit_v2']
    represented = {r for b in evidence['bindings'] for r in b['represented_refs']}
    public = {i['evidence_id']: i for i in views['evidence_package']['evidences']}
    fields_by_observation = defaultdict(set)
    for b in evidence['bindings']:
        require(b['evidence_id'] in public and digest(public[b['evidence_id']]) == b['evidence_sha256'], 'INTERPRETATION_EVIDENCE_HASH')
        for ref in b['derived_refs']:
            fields_by_observation[ref].add(b['locator']['field'])
    findings = views['heuristic_findings_v2']
    evaluations = findings['metrics']['evaluations'] + findings['evaluations']
    by_ref = {e.get('evaluation_id', e.get('finding_id')): e for e in evaluations}
    facts = {f['fact_id']: f for f in views['facts']['facts']}
    explanations = []
    for candidate in rank['ranked_candidates']:
        refs = {r for field in REFERENCE_FIELDS for r in candidate[field]}
        require(refs <= represented, 'INTERPRETATION_SUPPORT_INCOMPLETE')
        observations = []
        for ref in sorted(set(candidate['evaluation_refs']) | set(candidate['qa_refs'])):
            e = by_ref.get(ref)
            if e is None:
                continue
            observations.append(dict(evaluation_ref=ref, family=e['family'],
                status=e.get('status', e.get('local_eligibility', 'unknown')),
                reason_codes=e.get('reason_codes', []),
                coverage=e.get('coverage', {}), quality_flags=e.get('quality_flags', []),
                fields=sorted({field for ref in e['derived_refs'] for field in fields_by_observation[ref]} or
                              {facts[f]['filters'].get('field', facts[f]['unit']['field']) for f in e['fact_refs'] if f in facts}),
                operation=e.get('operation'), derived_values=e.get('derived_values', {}),
                fact_refs=e['fact_refs'], derived_refs=e['derived_refs']))
        binding_ids = sorted(b['evidence_id'] for b in evidence['bindings'] if refs.intersection(b['represented_refs']))
        components = candidate['components']
        require(candidate['heuristic_score'] == sum(c['contribution'] for c in components.values()), 'INTERPRETATION_SCORE_MIRROR')
        explanations.append(dict(candidate_id=candidate['candidate_id'], identity=candidate['candidate_service'],
            rank_min=candidate['rank_min'], rank_max=candidate['rank_max'], score=candidate['heuristic_score'],
            components=components, required_reference_ids=sorted(refs), evidence_ids=binding_ids, observations=observations,
            baseline_reason_codes=candidate['reason_codes'],
            component_requirements=dict(F='ACCREDITED_TYPED_OWN_FAILURE_AND_EVENT_IDENTITY',
                T='ADDITIONAL_ACCREDITED_SERVER_POPULATION_WITH_DISTINGUISHABLE_SUPPORT',
                D='ACCREDITED_DIRECTED_OPERATION_CONSUMER_SYMPTOM_AND_POSITIVE_SERVER_PRODUCER'),
            unavailable_components=[k for k, v in sorted(components.items()) if v['status'] == 'unavailable'],
            interpretation_level='descriptive_native_not_causal', physical_fault_family='unknown',
            caveats=['RAW_IDENTITIES_NOT_MERGED_BY_SPELLING', 'NOMINAL_FIELDS_DO_NOT_CERTIFY_PHYSICAL_UNITS',
                     'CONTEXT_IS_NOT_ADDITIONAL_INDEPENDENT_SUPPORT', 'ABSENCE_OR_NO_TRIGGER_IS_NOT_HEALTH']))
    catalog = views['facts']
    populations = defaultdict(list)
    for f in facts.values():
        if f['statistic'] == 'distribution_summary':
            key = (f['source_alias'], f['entity'], f['operation'], f['signal'])
            populations[key].append(f['fact_id'])
    # Same declared windows establish only temporal scope, never cross-source identity/causality.
    temporal = [dict(source_alias=key[0], raw_entity=key[1], operation=key[2], signal=key[3], fact_refs=sorted(refs),
                     relation='same_declared_windows_only', canonical_binding_status='not_established')
                for key, refs in sorted(populations.items(), key=lambda item: digest(item[0]))]
    report = dict(version=VERSION, purpose='interpretation_only_no_scoring',
        baseline_completion_sha256=publication_sha256, baseline_analytical_sha256=rank_doc['analytical_sha256'],
        baseline_manifest_sha256=catalog['manifest_sha256'], selected_service=rank['selected_service'],
        observation_windows=views['run_report_v2']['source_adapter_receipt']['windows'],
        abstention_reason=rank['abstention_reason'], presentation=rank['presentation'],
        observed_entity_inventory=[dict(candidate_id=c['candidate_id'], identity=c['candidate_service'],
            eligible=c['eligible'], status=c['status'], reason_codes=c['reason_codes'])
            for c in rank['complete_observed_entities']],
        evaluation_coverage=dict(Counter('/'.join(sorted({facts[f]['source'] for f in e['fact_refs'] if f in facts}))
            + ':' + e['family'] + ':' + e.get('status', e.get('local_eligibility', 'unknown')) for e in evaluations)),
        candidate_explanations=explanations, temporal_scopes=temporal, correlation=correlation,
        evidence_roles=dict(Counter(role for b in evidence['bindings'] for role in b['roles'])),
        newly_accredited_contracts=0, scoring_changed=False,
        limitations=['NO_NEW_HISTORICAL_ROLE_UNIT_PROTOCOL_OR_IDENTITY_AUTHORITY',
                     'ID_PARENTAGE_IS_NOT_CLIENT_SERVER_OR_DEPENDENCY',
                     'PAIRED_NATIVE_DIFFERENCE_IS_NOT_NETWORK_TIME',
                     'DISTINCT_HASHES_DO_NOT_PROVE_INDEPENDENCE'])
    return report


def render_interpretation(report):
    """Human explanation derived exclusively from the pinned report, never an LLM."""
    def text(value):
        return str(value).replace('\r', ' ').replace('\n', ' ').replace('|', '\\|').replace('`', '\\`')
    selected = report['selected_service']
    selected_label = 'ninguna'
    if selected is not None:
        selected_label = ', '.join(text(n) for n in selected.get('raw_names', []))
        selected_label += ' [' + ', '.join(sorted({text(n['source']) for n in selected.get('namespace', [])})) + ']'
    lines = ['# Interpretación de B0 — correlación factual optativa', '',
        'Este informe explica el resultado existente. No modifica puntuaciones ni acredita una causa.',
        'Las unidades físicas, roles y bindings no demostrados permanecen unknown.', '',
        '## Selección y cobertura', '',
        '- Selección heredada: ' + selected_label + '.',
        '- Abstención: `' + (text(report['abstention_reason']) if report['abstention_reason'] is not None else 'sin abstención') + '`.',
        '- Entidades observadas: ' + str(len(report['observed_entity_inventory'])) + '.',
        '- Candidatos rankeados: ' + str(len(report['candidate_explanations'])) + '.',
        '- Contratos nuevos acreditados: 0.', '',
        'not_triggered significa comparación válida sin disparo; not_assessable significa premisa o cobertura insuficiente.',
        'unavailable no equivale a cero observado. Ausencia/no_trigger no prueba salud.', '',
        '## Explicación de todos los candidatos', '']
    for candidate in report['candidate_explanations']:
        identity = candidate['identity']
        names = ', '.join(text(n) for n in identity['raw_names'])
        sources = ', '.join(sorted({text(n['source']) for n in identity['namespace']}))
        lines += ['### ' + names + ' [' + sources + ']', '',
            '- Banda de rango: ' + str(candidate['rank_min']) + '–' + str(candidate['rank_max']) + '.',
            '- Score heredado: ' + str(candidate['score']) + ' = 10A + 3F + 2T + D.',
            '- Familia física: unknown. Cambio nativo no demuestra mecanismo.',
            '- Referencias imprescindibles representadas: ' + str(len(candidate['required_reference_ids'])) + '.',
            '- Evidencias relacionadas: ' + str(len(candidate['evidence_ids'])) + '.', '',
            '| Componente | Valor | Estado | Contribución |', '|---|---|---|---|']
        for name in ('A', 'F', 'T', 'D'):
            c = candidate['components'][name]
            lines.append('| ' + name + ' | ' + ('no evaluable' if c['value'] is None else str(c['value'])) +
                         ' | ' + text(c['status']) + ' | ' + str(c['contribution']) + ' |')
        lines += ['', 'F requiere fallo propio tipado; T requiere población SERVER adicional distinguible;',
            'D requiere dependencia/operación acreditadas y las premisas locales del método.', '',
            '| Campo / operación | Evaluación | Estado | Fundamento |', '|---|---|---|---|']
        for o in candidate['observations']:
            label = ', '.join(o['fields']) + (' / ' + str(o['operation']) if o['operation'] is not None else '')
            lines.append('| ' + text(label) + ' | ' + text(o['family']) + ' | ' + text(o['status']) +
                         ' | ' + text(', '.join(o['reason_codes'])) + ' |')
        lines += ['', 'Las cifras derivadas, cobertura, quality_flags y enlaces Fact/Finding/evidence exactos están en el JSON.', '']
    lines += ['## Enlaces entre spans', '']
    correlation = report['correlation']
    if correlation is None:
        lines += ['NOT_RUN_NO_NEW_AUTHORIZATION: no se reabrió la fuente de Traces; no hay enlaces nuevos calculados.']
    else:
        lines += ['- Enlaces por IDs resueltos: ' + str(correlation['coverage']['resolved_id_links']) + '.',
            '- Enlaces consistentes con el scope temporal: ' + str(correlation['coverage']['consistent_id_links']) + '.',
            '- Filas duplicadas sin votos nuevos: ' + str(correlation['duplicate_rows']) + '.',
            '- Padres con múltiples hijos: ' + str(correlation['coverage']['parents_with_multiple_children']) + '.',
            '- Eventos en ciclos: ' + str(correlation['coverage']['cyclic_events']) + '.', '',
            'Los IDs prueban parentesco capturado, no roles CLIENT/SERVER, llamada RPC o causalidad.',
            'No se calcula diferencia física de duraciones: unidades/escalas/instrumentación no acreditadas.',
            'Las aristas comparten átomos; no añaden puntuación ni demuestran independencia.', '',
            '| Owner padre | Owner hijo | Estado | Hijos del padre | Motivo |', '|---|---|---|---|---|']
        for link in correlation['links'][:200]:
            lines.append('| ' + text(link['parent_owner']) + ' | ' + text(link['child_owner']) + ' | ' +
                text(link['status']) + ' | ' + str(link['parent_child_count']) + ' | ' + text(', '.join(link['reason_codes'])) + ' |')
        if len(correlation['links']) > 200:
            lines += ['', 'Vista textual limitada a 200 enlaces; el JSON conserva todos los enlaces y locators sin truncarlos.']
    return '\n'.join(lines) + '\n'
