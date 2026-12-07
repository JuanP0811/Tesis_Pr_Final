"""Strict validation of factual P7.1-B artifacts; byte loader has no filesystem I/O."""
from dataclasses import dataclass
import hashlib
import json
import re

from .contracts import reject_private_metadata, strict_json, validate_manifest
from .errors import BundleError
from .models import EXTRACTOR_VERSION, ExtractionConfig, LogProfile, TraceProfile, canonical, identity
from .rule_models import clone, comparison_key, digest, finite, integer, require
from .statistics import STATISTICS

HEX = re.compile(r'^[a-f0-9]{64}$')
ROOT_KEYS = {'facts_format_version', 'extractor_version', 'case_id', 'run_id', 'manifest_sha256',
             'semantic_config', 'semantic_config_sha256', 'facts', 'quality_issues'}
AUDIT_KEYS = {'extraction_format_version', 'extractor_version', 'case_id', 'run_id', 'manifest_sha256',
    'analytical_sha256', 'fact_count', 'quality_issue_count', 'sources', 'execution_config', 'files_read',
    'wall_seconds', 'cpu_seconds', 'memory', 'environment', 'isolation', 'diagnosis_performed',
    'llm_calls', 'llm_tokens', 'limitations'}
FACT_KEYS = {'fact_id', 'source', 'source_alias', 'source_sha256', 'entity', 'signal', 'operation',
    'population', 'phase', 'statistic', 'value', 'unit', 'scopes', 'filters', 'provenance', 'assessability', 'limitations', 'relation'}
SCOPE_KEYS = {'phase', 'population', 'window', 'n_rows', 'n_valid', 'n_null', 'n_invalid', 'selection_sha256', 'row_index_examples'}
PROVENANCE_KEYS = {'case_id', 'dataset_alias', 'manifest_sha256', 'windows', 'column_map', 'semantic_config_sha256'}
COMBINATIONS = {
    'metrics': {'distribution_summary': {'metric_time_series'}, 'reference_comparison': {'metric_time_series'}},
    'logs': {'text_record_summary': {'log_records'}},
    'traces': {'distribution_summary': {'unknown_role_total', 'client_total', 'server_total', 'paired_client', 'paired_server', 'paired_gap'},
               'relation_record_count': {'observed_parent_child'}, 'coverage_summary': {'known_role_capture'}},
}


@dataclass(frozen=True)
class ValidatedFactCatalog:
    """Canonical strings prevent callers mutating validated nested objects in place."""
    document_json: str
    audit_json: str
    manifest_json: str
    catalog_sha256: str
    input_analytical_sha256: str
    exact_duplicates_ignored: int
    original_document_json: str
    manifest_bytes: bytes

    @property
    def document(self):
        return json.loads(self.document_json)

    @property
    def audit(self):
        return json.loads(self.audit_json)

    @property
    def manifest(self):
        return json.loads(self.manifest_json)


def _counts(scope):
    require(all(integer(scope.get(k)) for k in ('n_rows', 'n_valid', 'n_null', 'n_invalid')), 'FACT_SCOPE_COUNTS')
    require(scope['n_rows'] == scope['n_valid'] + scope['n_null'] + scope['n_invalid'], 'FACT_SCOPE_COUNTS')


def _fact(f, doc, manifest, descriptors, source_audits):
    require(isinstance(f, dict) and set(f) == FACT_KEYS, 'FACT_SCHEMA')
    payload = {k: v for k, v in f.items() if k != 'fact_id'}
    require(f['fact_id'] == identity('fact-', payload), 'FACT_ID_MISMATCH')
    require(f['source'] in COMBINATIONS, 'FACT_SOURCE')
    require(f['statistic'] in COMBINATIONS[f['source']] and
            f['population'] in COMBINATIONS[f['source']][f['statistic']], 'FACT_POPULATION')
    require(f['phase'] in ('PRE', 'POST', 'PRE_POST'), 'FACT_PHASE')
    require(f['phase'] == 'PRE_POST' if f['statistic'] == 'reference_comparison' else f['phase'] != 'PRE_POST', 'FACT_PHASE')
    require(f['entity'] is None or isinstance(f['entity'], str) and bool(f['entity']), 'FACT_ENTITY')
    require(f['operation'] is None or isinstance(f['operation'], str) and bool(f['operation']), 'FACT_OPERATION')
    require(isinstance(f['signal'], str) and bool(f['signal']) and isinstance(f['filters'], dict), 'FACT_SCHEMA')
    require(isinstance(f['limitations'], list) and all(isinstance(x, str) for x in f['limitations']), 'FACT_SCHEMA')
    require(f['assessability'] in ('assessable', 'not_assessable', 'assessable_native_identity_only'), 'FACT_SCHEMA')
    d = descriptors.get(f['source_alias'])
    require(d is not None and d['source'] == f['source'] and d['sha256'] == f['source_sha256'] and
            d['availability']['status'] in ('available', 'partial'), 'FACT_SOURCE_REFERENCE')
    a = source_audits[f['source_alias']]
    p = f['provenance']
    require(isinstance(p, dict) and set(p) == PROVENANCE_KEYS, 'FACT_PROVENANCE')
    expected = dict(case_id=doc['case_id'], dataset_alias=manifest['dataset_alias'], manifest_sha256=doc['manifest_sha256'],
                    windows=manifest['observation_windows'], column_map=d['column_map'], semantic_config_sha256=doc['semantic_config_sha256'])
    require(p == expected, 'FACT_PROVENANCE')
    require(isinstance(f['unit'], dict) and {'unit', 'status', 'native_identity'} <= set(f['unit']), 'FACT_UNIT')
    require((f['unit']['unit'] == 'unknown') == (f['unit']['status'] in ('unknown', 'missing_declaration')), 'FACT_UNIT')
    if f['source'] == 'metrics':
        require(set(f['filters']) == {'field', 'entity', 'signal', 'metric_kind', 'statistic_semantics', 'quantile_method', 'std_ddof', 'timestamp_policy'}, 'FACT_FILTERS')
        require(f['entity'] == f['filters']['entity'] and f['signal'] == f['filters']['signal'] and f['operation'] is None, 'FACT_ENTITY')
        field = f['filters'].get('field')
        require(field in {c['name'] for c in d['schema_columns']}, 'FACT_FIELD_REFERENCE')
        declared = next((u for u in d['units'] if u['field'] == field), None)
        require(declared is not None and f['unit'] == declared, 'FACT_UNIT')
        if d['adapter_id'] == 'metrics_wide_v1':
            owner, signal = field.rsplit('_', 1) if '_' in field else (None, field)
            require((f['entity'], f['signal']) == (owner, signal), 'FACT_ENTITY')
    if f['source'] == 'traces' and f['statistic'] == 'distribution_summary':
        declared = next(u for u in d['units'] if u['field'] == d['column_map']['duration'])
        unit_column = doc['semantic_config']['traces']['duration_unit_column']
        require(f['unit']['native_identity'] == declared['native_identity'], 'FACT_UNIT')
        if unit_column is None:
            require(f['unit']['unit'] == declared['unit'] and f['unit']['status'] == declared['status'], 'FACT_UNIT')
        else:
            require(unit_column in {c['name'] for c in d['schema_columns']} and f['unit'].get('declaration_column') == unit_column, 'FACT_UNIT')
    require(isinstance(f['scopes'], list) and len(f['scopes']) == (2 if f['phase'] == 'PRE_POST' else 1), 'FACT_SCOPE')
    phases = set()
    for s in f['scopes']:
        require(isinstance(s, dict) and set(s) == SCOPE_KEYS, 'FACT_SCOPE')
        _counts(s)
        require(s['phase'] in ('PRE', 'POST') and s['phase'] not in phases and s['population'] == f['population'], 'FACT_SCOPE')
        phases.add(s['phase'])
        require(f['phase'] == 'PRE_POST' or s['phase'] == f['phase'], 'FACT_SCOPE')
        window = manifest['observation_windows']['reference' if s['phase'] == 'PRE' else 'analysis']
        require(s['window'] == window, 'FACT_WINDOW')
        require(isinstance(s['selection_sha256'], str) and bool(HEX.fullmatch(s['selection_sha256'])), 'FACT_SCOPE_DIGEST')
        require(isinstance(s['row_index_examples'], list) and all(integer(x) and x < a['rows_examined'] for x in s['row_index_examples']), 'FACT_ROW_REFERENCE')
        require(s['n_rows'] <= a['rows_pre' if s['phase'] == 'PRE' else 'rows_post'], 'FACT_SCOPE_COUNTS')
    value = f['value']
    require(isinstance(value, dict), 'FACT_VALUES')
    if f['statistic'] == 'distribution_summary':
        base = {'n_rows', 'n_valid', 'n_null', 'n_invalid', 'statistics', 'statistic_not_computable'}
        extra = {'temporal_coverage'} if f['source'] == 'metrics' else (
            {'exclusion_scope', 'own_null_duration_records'} if f['population'] in ('paired_client', 'paired_server') else
            {'negative_gap_records'} if f['population'] == 'paired_gap' else
            {'status', 'purpose', 'duplicate_id_records_retained_in_captured_total', 'id_examples'})
        require(set(value) == base | extra, 'FACT_VALUES')
        _counts(value)
        require(all(value[k] == f['scopes'][0][k] for k in ('n_rows', 'n_valid', 'n_null', 'n_invalid')), 'FACT_SCOPE_COUNTS')
        require(set(value['statistics']) == set(STATISTICS), 'FACT_STATISTICS')
        require(isinstance(value['statistic_not_computable'], list) and set(value['statistic_not_computable']) <= set(STATISTICS), 'FACT_STATISTICS')
        for key, number in value['statistics'].items():
            require(number is None or finite(number), 'FACT_STATISTICS')
            require(number is not None or value['n_valid'] == 0 or key in value['statistic_not_computable'], 'FACT_STATISTICS')
            require(value['n_valid'] != 0 or number is None, 'FACT_STATISTICS')
        std = value['statistics']['std_ddof0']
        require(std is None or std >= 0, 'FACT_STATISTICS')
        if f['source'] == 'metrics':
            temporal = value['temporal_coverage']
            window = manifest['observation_windows']['reference' if f['phase'] == 'PRE' else 'analysis']
            duration = window['end_exclusive'] - window['start']
            require(all(integer(temporal.get(k)) for k in ('unique_timestamps', 'observed_second_bins', 'valid_value_second_bins')), 'FACT_COVERAGE')
            require(temporal['unique_timestamps'] <= value['n_rows'] and temporal['valid_value_second_bins'] <= value['n_valid'] and
                    temporal['valid_value_second_bins'] <= temporal['observed_second_bins'] <= min(duration, value['n_rows']), 'FACT_COVERAGE')
            require(temporal['sampling_coverage'] is None and temporal['second_bin_occupancy'] == temporal['observed_second_bins']/duration, 'FACT_COVERAGE')
        if f['source'] == 'traces':
            status = value.get('status')
            if f['population'] in ('paired_client', 'paired_server', 'paired_gap'):
                require(set(f['filters']) == {'caller', 'callee', 'operation', 'join', 'paired_valid_duration_population_sha256', 'identity_pairs', 'duration_excluded_pairs'}, 'FACT_FILTERS')
                require(isinstance(f['filters']['paired_valid_duration_population_sha256'], str) and HEX.fullmatch(f['filters']['paired_valid_duration_population_sha256']), 'FACT_SCOPE_DIGEST')
                require(f['relation'] == dict(caller=f['filters']['caller'], callee=f['filters']['callee']) and f['operation'] == f['filters']['operation'], 'FACT_RELATION')
                require(doc['semantic_config']['traces']['role_column'] is not None, 'FACT_ROLE_DECLARATION')
                require(f['filters']['identity_pairs'] == value['n_rows'] and
                        f['filters']['duration_excluded_pairs'] == value['n_null']+value['n_invalid'], 'FACT_SCOPE_COUNTS')
            else:
                require(set(f['filters']) == {'owner', 'operation', 'role', 'purpose', 'duration_column', 'duration_unit_group', 'duplicates'}, 'FACT_FILTERS')
                require(f['entity'] == f['filters']['owner'] and f['operation'] == f['filters']['operation'] and
                        f['filters']['duration_column'] == d['column_map']['duration'], 'FACT_ENTITY')
                role = {'client_total': 'CLIENT', 'server_total': 'SERVER', 'unknown_role_total': 'UNKNOWN'}[f['population']]
                require(f['filters']['role'] == role and (role == 'UNKNOWN' or doc['semantic_config']['traces']['role_column'] is not None), 'FACT_ROLE_DECLARATION')
                for e in value['id_examples']:
                    require(set(e) == {'row_index', 'trace_id', 'span_id', 'parent_span_id'} and integer(e['row_index']) and e['row_index'] < a['rows_examined'], 'FACT_ROW_REFERENCE')
                    require(all(e[k] is None or isinstance(e[k], str) for k in ('trace_id', 'span_id', 'parent_span_id')), 'FACT_ROW_REFERENCE')
            if f['population'] not in ('paired_client', 'paired_server', 'paired_gap'):
                require(isinstance(status, dict) and status['records'] == value['n_rows'], 'FACT_STATUS_COUNTS')
                require(all(integer(status[k]) for k in ('known_raw_status_values', 'missing_raw_status_values', 'raw_nonzero_records')), 'FACT_STATUS_COUNTS')
                require(all(integer(n) for n in status['raw_status_counts'].values()), 'FACT_STATUS_COUNTS')
                require(sum(status['raw_status_counts'].values()) == status['known_raw_status_values'] and
                    status['known_raw_status_values'] + status['missing_raw_status_values'] == status['records'], 'FACT_STATUS_COUNTS')
    elif f['statistic'] == 'reference_comparison':
        require(set(value) == {'status', 'changes', 'rates_derived'} and value['rates_derived'] is False, 'FACT_VALUES')
    elif f['statistic'] == 'relation_record_count':
        require(value['rpc_client_server_roles_established'] is False and integer(value['links']), 'FACT_RELATION')
        require(f['relation'] == dict(parent_owner=value['parent_owner'], child_owner=value['child_owner']) and
                f['entity'] == value['child_owner'] and value['links'] == f['scopes'][0]['n_rows'], 'FACT_RELATION')
    elif f['statistic'] == 'text_record_summary':
        require(integer(value['n_records']) and value['n_records'] == f['scopes'][0]['n_rows'] and
                value['n_message_valid'] + value['n_message_null'] == value['n_records'], 'FACT_LOG_COUNTS')
        require(all(integer(n) and n <= value['n_records'] for n in value['matched_records'].values()), 'FACT_LOG_COUNTS')


def _validate_catalog(document, audit, manifest_bytes):
    """Validate in-memory output from the factual extractor against its manifest."""
    doc, a = clone(document), clone(audit)
    require(type(manifest_bytes) is bytes, 'FACT_MANIFEST_BYTES')
    m = validate_manifest(strict_json(manifest_bytes)).data
    manifest_sha = hashlib.sha256(manifest_bytes).hexdigest()
    require(isinstance(doc, dict) and set(doc) == ROOT_KEYS, 'FACT_ROOT_SCHEMA')
    require(isinstance(a, dict) and set(a) == AUDIT_KEYS, 'FACT_AUDIT_SCHEMA')
    # Same neutral-metadata policy as P7.1, now also at the persisted Fact boundary.
    reject_private_metadata(doc)
    reject_private_metadata(a)
    require(doc['facts_format_version'] == '0.1.0' and doc['extractor_version'] == EXTRACTOR_VERSION, 'FACT_VERSION')
    require(a.get('extraction_format_version') == '0.1.0' and a.get('extractor_version') == EXTRACTOR_VERSION, 'FACT_VERSION')
    require(doc['manifest_sha256'] == a.get('manifest_sha256') == manifest_sha, 'FACT_MANIFEST_HASH')
    require(doc['case_id'] == a.get('case_id') == m['case_id'] and doc['run_id'] == a.get('run_id') == m['run_id'], 'FACT_RUN_ID')
    require(digest(doc) == a.get('analytical_sha256'), 'FACT_ANALYTICAL_HASH')
    require(digest(doc['semantic_config']) == doc['semantic_config_sha256'], 'FACT_SEMANTIC_HASH')
    execution = clone(a['execution_config'])
    execution['logs'] = LogProfile(**execution['logs'])
    execution['traces'] = TraceProfile(**execution['traces'])
    extraction_config = ExtractionConfig(**execution)
    extraction_config.validate()
    require(extraction_config.semantic_dict() == doc['semantic_config'], 'FACT_SEMANTIC_CONFIG')
    require(a.get('diagnosis_performed') is False and a.get('llm_calls') == 0 and a.get('llm_tokens') == 0, 'FACT_AUDIT_SCOPE')
    require(isinstance(doc['facts'], list) and isinstance(doc['quality_issues'], list) and isinstance(a.get('sources'), list), 'FACT_ROOT_SCHEMA')
    descriptors = {s['alias']: s for s in m['sources']}
    source_audits = {s['alias']: s for s in a['sources']}
    require(len(source_audits) == len(a['sources']) and set(source_audits) == set(descriptors), 'FACT_SOURCE_REFERENCE')
    for alias, d in descriptors.items():
        s = source_audits[alias]
        require(s['source'] == d['source'] and s['sha256'] == d['sha256'] and s['availability'] == d['availability'], 'FACT_SOURCE_REFERENCE')
        if d['availability']['status'] in ('available', 'partial'):
            require(s['read_status'] == 'read' and all(integer(s.get(k)) for k in ('rows_examined', 'rows_pre', 'rows_post', 'rows_outside', 'timestamp_nulls')), 'FACT_SOURCE_COUNTS')
            require(s['rows_examined'] == s['rows_pre'] + s['rows_post'] + s['rows_outside'] and s['timestamp_nulls'] <= s['rows_outside'], 'FACT_SOURCE_COUNTS')
            if s['source'] == 'traces':
                detail = s['details']
                if detail['pairing_status'] == 'assessed_for_explicit_known_roles_only':
                    require(doc['semantic_config']['traces']['role_column'] is not None, 'FACT_ROLE_DECLARATION')
                    require({row['phase'] for row in detail['coverage_by_phase']} == {'PRE', 'POST'} and len(detail['coverage_by_phase']) == 2, 'FACT_PAIRING_AUDIT')
                    total_pairs = total_clients = total_servers = 0
                    for row in detail['coverage_by_phase']:
                        c, server = row['eligible_clients'], row['eligible_servers']
                        require(integer(c) and integer(server) and c+server <= s['rows_pre' if row['phase'] == 'PRE' else 'rows_post'], 'FACT_PAIRING_AUDIT')
                        require(all(integer(n) for n in list(row['client_states'].values()) + list(row['server_states'].values())), 'FACT_PAIRING_AUDIT')
                        require(sum(row['client_states'].values()) == c and sum(row['server_states'].values()) == server, 'FACT_PAIRING_AUDIT')
                        pairs = row['client_states'].get('paired_same_phase', 0)
                        require(pairs == row['server_states'].get('paired_same_phase', 0), 'FACT_PAIRING_AUDIT')
                        require(row['paired_fraction'] == (pairs/c if c else None), 'FACT_PAIRING_AUDIT')
                        total_pairs += pairs
                        total_clients += c
                        total_servers += server
                    require(detail['pairs_verified'] == total_pairs and detail['eligible_clients'] == total_clients and detail['eligible_servers'] == total_servers, 'FACT_PAIRING_AUDIT')
                else:
                    require(detail['pairing_status'] == 'not_assessable' and detail['pairs_verified'] is None, 'FACT_PAIRING_AUDIT')
        else:
            require(s['read_status'] == 'not_available' and all(s.get(k) is None for k in ('rows_examined', 'rows_pre', 'rows_post', 'rows_outside')), 'FACT_ABSENT_SOURCE')
    unique = {}
    duplicates = 0
    for f in doc['facts']:
        _fact(f, doc, m, descriptors, source_audits)
        if f['fact_id'] in unique:
            require(f == unique[f['fact_id']], 'FACT_DUPLICATE_CONFLICT')
            duplicates += 1
        unique[f['fact_id']] = f
    grouped = {}
    example_rows = {}
    for f in unique.values():
        if f['statistic'] == 'distribution_summary':
            slot = (comparison_key(f), f['phase'])
            require(slot not in grouped, 'FACT_AMBIGUOUS_SCOPE')
            grouped[slot] = f
        for e in f['value'].get('id_examples', []):
            slot = (f['source_alias'], e['row_index'])
            signature = (e['trace_id'], e['span_id'], e['parent_span_id'], f['entity'], f['operation'])
            require(slot not in example_rows or example_rows[slot] == signature, 'FACT_ROW_REFERENCE_CONFLICT')
            example_rows[slot] = signature
    require(a.get('fact_count') == len(unique), 'FACT_AUDIT_COUNTS')
    for alias, s in source_audits.items():
        require(s.get('facts') == sum(f['source_alias'] == alias for f in unique.values()), 'FACT_AUDIT_COUNTS')
    issues = {}
    for issue in doc['quality_issues']:
        require(set(issue) == {'issue_id', 'source_alias', 'code', 'n_rows', 'detail'} and issue['source_alias'] in descriptors, 'FACT_QUALITY_SCHEMA')
        require(issue['issue_id'] == identity('quality-', {k: v for k, v in issue.items() if k != 'issue_id'}), 'FACT_QUALITY_ID')
        require(issue['n_rows'] is None or integer(issue['n_rows']), 'FACT_QUALITY_SCHEMA')
        issues[issue['issue_id']] = issue
    require(a.get('quality_issue_count') == len(issues), 'FACT_AUDIT_COUNTS')
    input_sha = digest(doc)
    original_json = canonical(doc)
    doc['facts'] = sorted(unique.values(), key=lambda f: f['fact_id'])
    doc['quality_issues'] = sorted(issues.values(), key=lambda q: q['issue_id'])
    return ValidatedFactCatalog(canonical(doc), canonical(a), canonical(m), digest(doc), input_sha, duplicates,
                                original_json, manifest_bytes)


def validate_catalog(document, audit, manifest_bytes):
    try:
        return _validate_catalog(document, audit, manifest_bytes)
    except BundleError:
        raise
    except (KeyError, TypeError, ValueError, OverflowError, RecursionError, AttributeError, StopIteration) as exc:
        raise BundleError('FACT_SCHEMA') from exc


def load_catalog_bytes(facts_bytes, audit_bytes, manifest_bytes, *, facts_sha256, audit_sha256, max_artifact_bytes):
    """Pure transport boundary; caller supplies already-authorized bytes and pinned hashes."""
    require(integer(max_artifact_bytes, 1), 'FACT_ARTIFACT_LIMIT')
    def parse(raw, expected):
        require(type(raw) is bytes and len(raw) <= max_artifact_bytes, 'FACT_ARTIFACT_LIMIT')
        require(hashlib.sha256(raw).hexdigest() == expected, 'FACT_ARTIFACT_HASH')
        def pairs(items):
            result = {}
            for k, v in items:
                require(k not in result, 'FACT_DUPLICATE_JSON_KEY')
                result[k] = v
            return result
        def constant(_):
            raise BundleError('FACT_NONFINITE_JSON')
        try:
            return json.loads(raw.decode('utf-8'), object_pairs_hook=pairs, parse_constant=constant)
        except (UnicodeError, json.JSONDecodeError, RecursionError) as exc:
            raise BundleError('FACT_INVALID_JSON') from exc
    return validate_catalog(parse(facts_bytes, facts_sha256), parse(audit_bytes, audit_sha256), manifest_bytes)
