"""Build per-field operational decisions without assigning unverified SI units."""
from collections import Counter
import csv
import hashlib
import json
from pathlib import Path

OUT = Path(__file__).resolve().parent
ROOT = OUT.parents[2]
V1 = OUT.parent / 'P7_units_v1'


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def dump(name, data):
    with (OUT / name).open('x', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=2, allow_nan=False)
        f.write('\n')


v1 = json.loads((V1 / 'units_registry.v1.json').read_text(encoding='utf-8'))
v1_index = json.loads((V1 / 'source_index.json').read_text(encoding='utf-8'))
evidence = json.loads((V1 / 'evidence.json').read_text(encoding='utf-8'))['evidence']
manifests = {r['path']: json.loads((ROOT / r['path']).read_text(encoding='utf-8')) for r in v1['manifest_references']}
local_evidence = []
for key, rel, ranges in (
    ('metrics', 'b0_baseline/src/rca_b0/metrics.py', [[22, 60]]),
    ('statistics', 'b0_baseline/src/rca_b0/statistics.py', [[10, 36], [39, 54]]),
    ('traces', 'b0_baseline/src/rca_b0/traces.py', [[34, 42], [87, 104], [105, 127], [194, 206]]),
    ('facts_format', 'b0_baseline/schemas/FACTS_FORMAT.md', [[33, 49], [66, 99]]),
):
    p = ROOT / rel
    target = OUT / 'sources' / ('local_' + key + '.txt')
    with target.open('xb') as f:
        f.write(p.read_bytes())
    lines = target.read_text(encoding='utf-8').splitlines()
    local_evidence.append(dict(id='L_' + key, source_path=rel, snapshot=target.relative_to(OUT).as_posix(),
        sha256=sha(p), excerpts=[dict(lines=[a, b], text='\n'.join(lines[a - 1:b])) for a, b in ranges]))
dump('local_technical_evidence.json', local_evidence)

# These describe possible native instruments, not confirmed field mappings.
instrument_candidates = {
    'cpu': [dict(metric='container_cpu_usage_seconds_total', unit='CPU.s', kind='counter')],
    'memory': [dict(metric='container_memory_usage_bytes / working_set_bytes / rss', unit='By', kind='gauge')],
    'latency': [dict(metric='istio_request_duration_milliseconds', unit='ms', kind='histogram')],
    'workload': [dict(metric='istio_requests_total', unit='{request}', kind='counter')],
    'error': [dict(metric='istio_requests_total with an unverified status selector', unit='{request}', kind='counter')],
    'socket': [dict(metric='container_sockets', unit='{socket}', kind='gauge')],
    'diskio': [dict(metric='container_fs_* (byte/operation/time variants)', unit='multiple', kind='multiple')],
    'metrics_timestamp': [dict(metric='Prometheus HTTP query result timestamp', unit='s', kind='unix_epoch')],
    'span_start': [dict(metric='Jaeger JSON/ES startTime', unit='us', kind='unix_epoch')],
    'span_start_millis': [dict(metric='Jaeger ES startTimeMillis', unit='ms', kind='unix_epoch')],
    'span_duration': [dict(metric='Jaeger JSON/ES duration', unit='us', kind='duration')],
}

fields = []
for old in v1['fields']:
    family = old['family']
    status = 'not_applicable' if family == 'status_code' else old['status']
    verified = old['verified_unit'] if status == 'confirmed' else None if status == 'not_applicable' else 'unknown'
    if family in ('metrics_timestamp', 'logs_timestamp', 'span_start'):
        kind = 'primary_timestamp'
        units = sorted({a['contract_unit'] for a in old['observed_in']})
        if len(units) != 1 or units[0] not in ('s', 'ms', 'us', 'ns'):
            raise ValueError('Ambiguous timestamp contract')
        op = dict(representation=units[0], authority='dataset_documentation_and_current_contract' if status == 'confirmed' else 'current_contract_only',
            interpretation='Unix epoch, UTC, as declared by the existing descriptor',
            implemented_operations=['existing_descriptor_based_time_window_selection'],
            prospective_operations=[], unit_sensitive_operations_pending=[] if status == 'confirmed' else ['independent_exporter_unit_corroboration'],
            note='La selección temporal existente depende de que la declaración del descriptor sea correcta; no es corroboración independiente del exportador.')
    elif family == 'span_start_millis':
        kind = 'auxiliary_timestamp'
        op = dict(representation='native_unresolved', authority='no_active_timestamp_mapping',
            interpretation='Auxiliary numeric value; ms remains a proposal',
            implemented_operations=['retain_raw_column'], prospective_operations=[],
            unit_sensitive_operations_pending=['convert_or_replace_primary_timestamp'],
            note='No sustituir startTime ni normalizar este auxiliar usando únicamente la convención Jaeger.')
    elif family == 'trace_display_time':
        kind = 'unparsed_temporal_text'
        op = dict(representation='literal_text', authority='captured_column_type', interpretation='Temporal encoding and timezone unresolved',
            implemented_operations=['retain_raw_column'], prospective_operations=[],
            unit_sensitive_operations_pending=['parse_timezone_or_temporal_join'], note='No se usa para seleccionar ventanas.')
    elif family == 'status_code':
        kind = 'categorical_code'
        op = dict(representation='category_code', authority='code_is_not_a_physical_magnitude',
            interpretation='Raw code; protocol and success/failure mapping unknown',
            implemented_operations=['raw_code_frequency_counts', 'missing_known_code_counts', 'raw_nonzero_counts_without_error_label'],
            prospective_operations=[], unit_sensitive_operations_pending=['HTTP_or_RPC_success_failure_interpretation'],
            note='La frecuencia tiene unidad registros; el valor del código no tiene unidad física. No calcular media o porcentaje de error a partir de códigos no interpretados.')
    else:
        kind = 'native_numeric_signal'
        implemented = ['captured_sample_distribution_in_native_scale', 'valid_null_invalid_counts']
        prospective = []
        if old['source'] == 'metrics':
            implemented.append('same_capture_same_field_PRE_POST_native_comparison')
        else:
            prospective.append('same_capture_same_operation_same_population_PRE_POST_native_comparison')
        op = dict(representation='source_scoped_native_numeric', authority='exact_capture_and_field_identity',
            interpretation='Numeric level of the captured field; physical unit and metric kind not inferred',
            implemented_operations=implemented, prospective_operations=prospective,
            unit_sensitive_operations_pending=['physical_conversion', 'physical_absolute_threshold', 'rate_reset_or_increase_derivation',
                'cross_field_physical_comparison', 'physical_time_integration'],
            note='Comparación descriptiva del mismo campo/fuente/población. No interpreta utilización, tasa de solicitudes, fracción de errores ni percentil global de requests.')
    occurrences = []
    for a in old['observed_in']:
        manifest = manifests[a['manifest']]
        source = next(s for s in manifest['sources'] if s['alias'] == a['source_alias'])
        scope = dict(manifest_sha256=sha(ROOT / a['manifest']), source_sha256=source['sha256'],
                     source_alias=source['alias'], field=old['field'])
        native_id = 'native-' + hashlib.sha256(json.dumps(scope, sort_keys=True, separators=(',', ':')).encode()).hexdigest()[:24]
        occurrences.append(dict(**a, native_scope=scope, native_identity=native_id if kind == 'native_numeric_signal' else None))
    refs = []
    for key in old['evidence_ids']:
        source_id = evidence[key]['source_id']
        s = next(s for s in v1_index['sources'] if s['id'] == source_id)
        refs.append(dict(evidence_id=key, source_id=source_id, snapshot_sha256=s['sha256'],
                         url=s.get('url'), local_path=s.get('local_path')))
    fields.append(dict(id=old['id'], source=old['source'], field=old['field'], family=family,
        operational_kind=kind, physical_unit_status=status, exported_unit=verified,
        proposed_unit=old['proposed_unit'], candidate_units=old['candidate_units'],
        unit_verified=True if status == 'confirmed' else None if status == 'not_applicable' else False,
        instrument_unit_candidates=instrument_candidates.get(family, []),
        promql=None, normalization='not_established_for_original_export; no_new_conversion_applied',
        provenance_status='direct_dataset_unit_documentation' if status == 'confirmed' else
            'physical_unit_not_applicable_protocol_unresolved' if status == 'not_applicable' else 'exporter_mapping_unresolved',
        confidence=dict(label='documented' if status == 'confirmed' else 'not_applicable' if status == 'not_applicable' else
            'candidate_only' if status == 'proposed' else 'unresolved', meaning='qualitative_evidence_class_not_a_probability'),
        source_version=refs, evidence_ids=old['evidence_ids'], missing_link=old['missing_link'],
        operational_policy=op, occurrences=occurrences, runtime_activation=False))

registry = dict(version='2.0.0', purpose='Per-field operational decision for P7.2 design; no runtime activation',
    activated=False, supersedes_physical_confirmations=False,
    prior_registry=dict(path='b0_baseline/reports/P7_units_v1/units_registry.v1.json', sha256=sha(V1 / 'units_registry.v1.json')),
    evidence_catalog=dict(path='b0_baseline/reports/P7_units_v1/evidence.json', sha256=sha(V1 / 'evidence.json')),
    source_index=dict(path='b0_baseline/reports/P7_units_v1/source_index.json', sha256=sha(V1 / 'source_index.json')),
    external_review=dict(origin='User-supplied Markdown in conversation; not independently read from the D: path',
        corrections=['unknown is not synonymous with not_applicable', 'S1 does not directly document logs.timestamp units',
                     'upstream conventions and RE2-TT queries do not establish RE2-OB exports']),
    comparison_contract=dict(identity='same manifest hash + source content hash + source alias + exact field; same entity/operation/population and filters',
        shared_native_unit_across_sources=False, relative_change_formula='(POST - PRE) / abs(PRE)',
        relative_change_domain='finite comparable statistics, nonzero reference, unchanged encoding; zero/nonfinite reference => not_assessable',
        relative_change_meaning='dimensionless numeric change in the same native field; not CPU utilization, error ratio, causal evidence or failure probability',
        scale_invariance='invariant to a fixed positive multiplicative scale in both phases; not invariant to arbitrary offsets or scale changes',
        same_capture_scale_stability='required_assumption_not_independently_verified_by_this_audit',
        cross_signal_ranking_authorized=False, physical_thresholds_authorized=False),
    design_decision=dict(status='P7_2_DESIGN_CAN_PROCEED_WITH_NATIVE_SCALE_CONTRACT',
        meaning='Unidades físicas pendientes no bloquean diseño descriptivo de la misma señal; no equivale a implementación o validación de reglas RCA.',
        dependencies_remaining=['timestamp_contract_correctness', 'rule_specific_semantics_review', 'physical_unit_provenance_for_unit_sensitive_rules',
                                'explicit_roles_and_protocol_before_RPC_pairing_or_error_semantics']),
    fields=fields)
dump('operational_units.v2.json', registry)
with (OUT / 'operational_units.v2.csv').open('x', encoding='utf-8-sig', newline='') as f:
    w = csv.writer(f)
    w.writerow(['source', 'field', 'family', 'operational_kind', 'physical_unit_status', 'exported_unit', 'proposed_unit',
                'operational_representation', 'implemented_operations', 'prospective_operations', 'unit_sensitive_operations_pending'])
    for field in fields:
        p = field['operational_policy']
        w.writerow([field['source'], field['field'], field['family'], field['operational_kind'], field['physical_unit_status'],
            field['exported_unit'] if field['exported_unit'] is not None else 'not_applicable', field['proposed_unit'],
            p['representation'], '|'.join(p['implemented_operations']), '|'.join(p['prospective_operations']),
            '|'.join(p['unit_sensitive_operations_pending'])])
summary = dict(unique_fields=len(fields), occurrences=sum(len(f['occurrences']) for f in fields),
    by_physical_unit_status=dict(Counter(f['physical_unit_status'] for f in fields)),
    by_operational_kind=dict(Counter(f['operational_kind'] for f in fields)), new_physical_confirmations=0,
    activated=False, interpretation='Refines statusCode applicability and defines native-scale use; does not resolve missing collectors.')
dump('decision_summary.json', summary)
with (OUT / 'CAMPOS_81_DECISION_OPERATIVA.md').open('x', encoding='utf-8') as f:
    f.write('# Decisión operativa para los 81 campos\n\n')
    f.write('Propuesta consultiva para P7.2. `unknown` no se convierte en una unidad física; `native` es una escala propia del campo y captura.\n\n')
    f.write('| Modalidad | Campo exacto | Estado físico | Unidad física verificada | Candidata | Representación operativa |\n|---|---|---|---|---|---|\n')
    for field in fields:
        f.write('| ' + ' | '.join([field['source'], '`' + field['field'] + '`', field['physical_unit_status'],
            field['exported_unit'] or 'no aplica', field['proposed_unit'] or '—', field['operational_policy']['representation']]) + ' |\n')
    f.write('\nLos timestamps primarios mantienen la unidad del contrato actual. Solo `metrics.time` tiene corroboración directa de unidad del dataset. '
        'Los identificadores nativos específicos de cada aparición, operaciones y evidencia están en `operational_units.v2.json`.\n')
print(json.dumps(summary, ensure_ascii=False, indent=2))
