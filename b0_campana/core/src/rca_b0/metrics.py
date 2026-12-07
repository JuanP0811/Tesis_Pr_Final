"""Per-signal distributions and reference comparisons; no anomaly scoring."""
import numpy as np
import pandas as pd
from .adapters.tabular_offline import text
from .models import QualityIssue
from .statistics import describe, changes


def extract_metrics(frame, config):
    d, desc = frame.data, frame.descriptor
    mapping = desc['column_map']
    groups = []
    if desc['adapter_id'] == 'metrics_wide_v1':
        for column in sorted(c['name'] for c in desc['schema_columns'] if c['name'] != mapping['timestamp']):
            # Structural wide naming only; no target service or semantic type inferred from a fault.
            entity, signal = column.rsplit('_', 1) if '_' in column else (None, column)
            groups.append((entity, signal, column, np.arange(len(d), dtype=np.int64)))
    else:
        for (entity, signal), g in d.groupby([mapping['entity'], mapping['signal']], dropna=False, sort=True):
            groups.append((text(entity), text(signal) or 'unresolved-signal', mapping['value'], g.index.to_numpy(dtype=np.int64)))
    facts, issues = [], []
    for entity, signal, column, rows in groups:
        unit = frame.unit(column)
        kind = desc.get('semantics', {}).get('metric_kind', 'unknown')
        definitions = dict(field=column, entity=entity, signal=signal, metric_kind=kind,
            statistic_semantics='statistics_of_captured_time_series_samples_not_global_request_quantiles',
            quantile_method='linear', std_ddof=0, timestamp_policy='start_left_closed_right_open')
        summaries, scopes = {}, {}
        for phase in ['PRE', 'POST']:
            selected = rows[d.loc[rows, '_phase'].eq(phase).to_numpy()]
            summary = describe(d.loc[selected, column], frame.null_masks[column][selected])
            summaries[phase] = summary
            scope = frame.scope(selected, phase, 'metric_time_series', summary)
            scopes[phase] = scope
            ticks = d.loc[selected, '_time_ns'].dropna().to_numpy(dtype=np.int64)
            bins = len(set((ticks // 1_000_000_000).tolist()))
            window = frame.manifest.data['observation_windows']['reference' if phase == 'PRE' else 'analysis']
            duration = window['end_exclusive'] - window['start']
            numeric=pd.to_numeric(d.loc[selected,column],errors='coerce').to_numpy(dtype=float,na_value=np.nan)
            valid_mask=~frame.null_masks[column][selected]&np.isfinite(numeric)
            valid_ticks=ticks[valid_mask]
            summary['temporal_coverage'] = dict(unique_timestamps=len(set(ticks.tolist())), observed_second_bins=bins,
                second_bin_occupancy=bins / duration, sampling_coverage=None,
                valid_value_second_bins=len(set((valid_ticks//1_000_000_000).tolist())),
                reason='sampling_interval_not_declared; second bins are not expected-sample coverage')
            facts.append(frame.fact(entity, signal, 'metric_time_series', phase, 'distribution_summary', summary, unit,
                [scope], definitions, assessability='assessable' if summary['n_valid'] else 'not_assessable',
                limitations=('physical_unit_unknown' if unit['unit']=='unknown' else 'captured_samples_only',)))
            if summary['n_invalid'] or summary['statistic_not_computable']:
                issues.append(QualityIssue(desc['alias'], 'NONFINITE_OR_UNCOMPUTABLE_METRIC', summary['n_invalid'],
                    column + ' ' + phase + ': invalid samples excluded; nonfinite outputs are null.').to_dict())
        if not summaries['PRE']['n_valid'] or not summaries['POST']['n_valid']:
            reason, change = 'missing_reference_or_analysis_samples', {}
        elif unit['native_identity'] is None:
            reason, change = 'unit_identity_not_declared', {}
        else:
            reason = 'assessable_native_identity_only' if unit['unit']=='unknown' else 'assessable'
            change = changes(summaries['PRE'], summaries['POST'])
        facts.append(frame.fact(entity, signal, 'metric_time_series', 'PRE_POST', 'reference_comparison',
            dict(status=reason, changes=change, rates_derived=False), unit, [scopes['PRE'], scopes['POST']], definitions,
            assessability='not_assessable' if not change else reason,
            limitations=('no_causal_or_anomaly_inference', 'no_request_percentile_reconstruction')))
        if kind == 'counter':
            issues.append(QualityIssue(desc['alias'], 'COUNTER_RATE_NOT_DERIVED', len(rows),
                column + ': sample levels only; reset/rate semantics not declared.').to_dict())
    return facts, issues, dict(signal_groups=len(groups), facts=len(facts), rows_examined=len(d),
                               rows_selected=int(d._phase.ne('OUT').sum()))
