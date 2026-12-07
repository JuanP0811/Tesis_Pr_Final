"""Bounded literal text searches, record counts and explicit event-ID coverage."""
from collections import Counter
import numpy as np
from .adapters.tabular_offline import require_profile_column, text
from .models import QualityIssue

PATTERNS = ('error', 'failed', 'failure', 'timeout', 'deadline', 'unavailable', 'exception', 'warning', 'restart')
PATTERN_VERSION = 'literal-search-v1'


def purpose(message):
    value = message.casefold() if isinstance(message, str) else ''
    if 'traces export:' in value or 'traceservice/export' in value:
        return 'telemetry_export'
    if 'health.v1.health/check' in value:
        return 'health_check'
    return 'unclassified'


def extract_logs(frame, config):
    data, desc = frame.data, frame.descriptor
    profile = config.logs
    require_profile_column(frame, profile.severity_column)
    require_profile_column(frame, profile.event_id_column)
    m = desc['column_map']
    active = data.loc[data._phase.ne('OUT')].copy()
    active['_purpose'] = active[m['message']].map(purpose).astype('string')
    facts, issues = [], []
    cap = min(config.context_records, frame.manifest.data['technical_limits']['max_context_records'])
    for (entity, category), group in active.groupby([m['entity'], '_purpose'], dropna=False, sort=True):
        for phase in ['PRE', 'POST']:
            g = group.loc[group._phase.eq(phase)]
            rows = g.index.to_numpy(dtype=np.int64)
            messages = g[m['message']].to_numpy(dtype=object, na_value=None)
            valid = [i for i,v in enumerate(messages) if isinstance(v, str)]
            matches = {p: sum(p in messages[i].casefold() for i in valid) for p in PATTERNS}
            severity = None
            if profile.severity_column:
                severity = dict(sorted(Counter(text(v) or '<missing>' for v in g[profile.severity_column].to_numpy(dtype=object, na_value=None)).items()))
            event_count, event_known, event_missing = None, 0, len(g)
            if profile.event_id_column:
                events = [text(v) for v in g[profile.event_id_column].to_numpy(dtype=object, na_value=None)]
                event_known = sum(v is not None for v in events)
                event_missing = len(g)-event_known
                event_count = len(set(v for v in events if v is not None))
            matched = [i for i in valid if any(p in messages[i].casefold() for p in PATTERNS)]
            context = []
            for i in matched[:cap]:
                msg = messages[i]
                context.append(dict(row_index=int(rows[i]),timestamp_ns=int(g.iloc[i]['_time_ns']),
                                    message=msg[:config.context_characters],characters_truncated=len(msg)>config.context_characters))
            summary = dict(n_records=len(g), n_message_valid=len(valid), n_message_null=len(g)-len(valid),
                matched_records=matches, severity_counts=severity, unique_verified_event_ids=event_count,
                records_with_event_id=event_known, records_without_event_id=event_missing,
                event_count_scope='verified_ids_within_this_entity_phase_and_purpose_only' if profile.event_id_column else 'not_assessable_no_event_id',
                pattern_version=PATTERN_VERSION, pattern_kind='casefold_literal_substring_not_error_or_mechanism_classifier',
                first_timestamp_ns=int(g._time_ns.min()) if len(g) else None,last_timestamp_ns=int(g._time_ns.max()) if len(g) else None,
                context=context,matching_context_rows_omitted=max(0,len(matched)-cap),
                temporal_presence='records_present' if len(g) else 'no_records_in_phase')
            scope=frame.scope(rows,phase,'log_records',dict(n_valid=len(valid),n_null=len(g)-len(valid),n_invalid=0))
            facts.append(frame.fact(text(entity),'text_record_summary','log_records',phase,'text_record_summary',summary,
                dict(unit='count',status='documented',native_identity='matched_or_captured_records'),[scope],
                dict(entity=text(entity),purpose=str(category),message_column=m['message'],pattern_version=PATTERN_VERSION,
                     severity_column=profile.severity_column,event_id_column=profile.event_id_column),
                assessability='assessable' if len(g) else 'not_assessable',
                limitations=('records_are_not_unique_incidents','zero_matches_not_absence_of_errors','no_cross_source_correlation_without_ids')))
    if not profile.severity_column:
        issues.append(QualityIssue(desc['alias'],'SEVERITY_NOT_DECLARED',len(active),'No severity inferred from message keywords.').to_dict())
    if not profile.event_id_column:
        issues.append(QualityIssue(desc['alias'],'UNIQUE_EVENT_COUNT_NOT_ASSESSABLE',len(active),'Multiline tracebacks remain record counts, not incidents.').to_dict())
    return facts, issues, dict(rows_examined=len(data),rows_selected=len(active),entity_purpose_groups=len(facts)//2,
                               patterns=list(PATTERNS),pattern_version=PATTERN_VERSION,context_records_per_group=cap)
