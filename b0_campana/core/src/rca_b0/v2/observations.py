"""I1 Metrics-only second pass through unchanged P7.1 authorized readers."""
from collections import defaultdict
from dataclasses import asdict
from fractions import Fraction
import math
import struct
import time

import pandas as pd

from ..adapters.tabular_offline import normalize
from ..access import BundleAccess
from ..contracts import RunManifest, strict_json, validate_manifest
from ..errors import BundleError
from ..fact_catalog import ValidatedFactCatalog
from ..ingestion import read_authorized_batches
from ..metrics import extract_metrics
from ..models import canonical, selection_digest
from ..rule_models import comparison_key, digest, identifier, require
from .models import (FORMAT_VERSION, CounterRateRecipe, DetectorPolicy, MetricsSidecar,
                     NativeComparisonBasis, ReadLimits, fraction, median, rational,
                     signed_document, verify_signed)
from .units import UnitsContext


def metric_groups(catalog):
    groups = defaultdict(dict)
    for f in catalog.document['facts']:
        if f['source'] == 'metrics' and f['statistic'] == 'distribution_summary':
            groups[comparison_key(f)][f['phase']] = f
    return dict(sorted(groups.items()))


def bin_statistics(bins):
    values = [fraction(b['value']) for b in bins]
    m = median(values)
    blocks = [[fraction(b['value']) for b in bins if b['block'] == j] for j in range(3)]
    return dict(median=rational(m), mad=rational(median([abs(x-m) for x in values])) if m is not None else None,
        constant=(len(set(values)) == 1) if values else None,
        block_medians=[rational(median(xs)) for xs in blocks],
        block_bin_counts=[len(xs) for xs in blocks], valid_bins=len(bins))


def _clean_records(frame, rows, column, checkpoint):
    records, discarded = {}, dict(timestamp_missing=0, outside_windows=0)
    duplicates = dict(PRE=0, POST=0)
    for position, row in enumerate(rows):
        if position % 1024 == 0:
            checkpoint()
        tick = frame.data.at[row, '_time_ns']
        phase = frame.data.at[row, '_phase']
        if pd.isna(tick):
            discarded['timestamp_missing'] += 1
            continue
        if phase == 'OUT':
            discarded['outside_windows'] += 1
            continue
        if frame.null_masks[column][row]:
            token, value, category = 'null', None, 'null'
        else:
            number = float(frame.data.at[row, column])
            token = struct.pack('>d', number).hex()
            category = 'finite' if math.isfinite(number) else 'invalid'
            value = Fraction.from_float(number) if category == 'finite' else None
        key = (phase, int(tick), token)
        if key in records:
            duplicates[phase] += 1
        records[key] = (category, value)
    return records, discarded, duplicates


def _phase(records, phase, window, policy, recipe):
    start, end = window['start']*1_000_000_000, window['end_exclusive']*1_000_000_000
    selected = sorted((key, value) for key, value in records.items() if key[0] == phase)
    counts = dict(finite=0, null=0, invalid=0)
    per_tick, all_ticks, invalid_ticks = defaultdict(set), set(), set()
    for (_, tick, _), (kind, value) in selected:
        counts[kind] += 1
        all_ticks.add(tick)
        if kind == 'finite':
            per_tick[tick].add(value)
        else:
            invalid_ticks.add(tick)
    counters = dict(reset_intervals=0, invalid_intervals=0, ambiguous_timestamps=0)
    if recipe is None:
        points = [(t, median(xs)) for t, xs in sorted(per_tick.items())]
        effective_counts = counts
    else:
        # Never bridge an invalid point, reset, missing value or phase boundary.
        ordered = sorted(all_ticks)
        points = []
        effective_counts = dict(finite=0, null=0, invalid=0)
        counters['ambiguous_timestamps'] = sum(len(per_tick[t]) > 1 for t in ordered)
        for a, b in zip(ordered, ordered[1:]):
            if len(per_tick[a]) != 1 or len(per_tick[b]) != 1 or a in invalid_ticks or b in invalid_ticks:
                effective_counts['invalid'] += 1
                counters['invalid_intervals'] += 1
                continue
            delta = next(iter(per_tick[b])) - next(iter(per_tick[a]))
            if delta < 0:
                effective_counts['invalid'] += 1
                counters['reset_intervals'] += 1
                continue
            points.append((b, delta * 1_000_000_000 / (b-a)))
            effective_counts['finite'] += 1
    per_bin = defaultdict(list)
    for tick, value in points:
        per_bin[(tick-start)//policy.bin_width_ns].append(value)
    bins = []
    for index, values in sorted(per_bin.items()):
        offset = index*policy.bin_width_ns
        block = (3*offset)//(end-start)
        bins.append(dict(index=index, block=block, value=rational(median(values))))
    return dict(window=window, counts=effective_counts, input_unique_counts=counts,
        selection_sha256=digest([[list(k), v[0]] for k, v in selected]),
        bins=bins, **bin_statistics(bins), **counters)


def _series(key, parts, frame, policy, units, basis, recipe, limits, checkpoint):
    f = parts.get('POST') or parts['PRE']
    column, desc = f['filters']['field'], frame.descriptor
    rows = list(frame.data.index)
    if desc['adapter_id'] == 'metrics_long_v1':
        mapping = desc['column_map']
        def matches(row):
            entity, signal = frame.data.at[row, mapping['entity']], frame.data.at[row, mapping['signal']]
            entity = None if pd.isna(entity) or entity == '' else str(entity)
            signal = 'unresolved-signal' if pd.isna(signal) or signal == '' else str(signal)
            return (entity, signal) == (f['entity'], f['signal'])
        rows = [row for row in rows if matches(row)]
    require(len(rows) <= limits.max_records_per_series, 'V2_SERIES_LIMIT')
    checkpoint()
    records, discarded, duplicates = _clean_records(frame, rows, column, checkpoint)
    basis.validate()
    if recipe is not None:
        recipe.validate()
        require(f['filters']['metric_kind'] == 'counter', 'V2_COUNTER_RECIPE_KIND')
    definition = dict(manifest_sha256=f['provenance']['manifest_sha256'],
        source_alias=f['source_alias'], source_sha256=f['source_sha256'], field=column,
        native_identity=f['unit']['native_identity'], comparison_key=key, **asdict(basis))
    definition['assumptions'] = ['stable_native_scale_transform_filters_and_captured_population',
        'capture_completeness_and_request_mix_not_certified']
    basis_id = identifier('native-basis-', definition)
    recipe_doc = dict(numeric_parsing='binary64_exact_rational_v1', bin_width_ns=policy.bin_width_ns,
        blocks=3, aggregation='unique_value_median_per_timestamp_then_bin_median',
        counter_rate=asdict(recipe) if recipe else None)
    phases = {}
    phase_audit = {}
    for phase in ('PRE', 'POST'):
        window = frame.manifest.data['observation_windows']['reference' if phase == 'PRE' else 'analysis']
        phases[phase] = _phase(records, phase, window, policy, recipe)
        original_rows = [r for r in rows if frame.data.at[r, '_phase'] == phase]
        if phase in parts:
            require(selection_digest(original_rows) == parts[phase]['scopes'][0]['selection_sha256'], 'V2_FACT_SELECTION')
        phase_audit[phase] = dict(input_records=len(original_rows), duplicates_ignored=duplicates[phase])
    row = dict(comparison_key=key, source_alias=f['source_alias'], source_sha256=f['source_sha256'],
        entity=f['entity'], entity_key=identifier('raw-entity-', dict(manifest=f['provenance']['manifest_sha256'],
            alias=f['source_alias'], source_sha256=f['source_sha256'], raw_kind='metric_owner', raw_name=f['entity'])) if f['entity'] else None,
        field=column, signal=f['signal'], operation=None, population=f['population'], metric_kind=f['filters']['metric_kind'],
        native_identity=f['unit']['native_identity'], unit=f['unit'],
        source_fact_refs=sorted(p['fact_id'] for p in parts.values()),
        basis=dict(basis_id=basis_id, definition=definition), recipe=recipe_doc, recipe_sha256=digest(recipe_doc),
        units_reference=units.field_reference('metrics', column), phases=phases,
        limitations=['descriptive_native_not_causal', 'bin_population_differs_from_raw_facts',
                      'sampling_coverage_unknown', 'binary64_input_conversion_declared'])
    row['observation_id'] = identifier('observation-', row)
    checkpoint()
    return row, dict(comparison_key=key, phases=phase_audit, discarded=discarded)


def build_sidecar_v2(access, manifest, catalog, config_v2, limits, checkpoint=None, *,
                     units_context, input_origin='synthetic', basis_by_key=None, counter_recipes=None):
    """Read only listed Metrics; no ranking, publication, discovery or real-data mode.

    The caller supplies its previously validated catalog, authorized access and the
    advisory registry snapshots. A checkpoint callback may enforce a tighter deadline.
    """
    require(input_origin == 'synthetic', 'V2_SYNTHETIC_ONLY_REQUIRED')
    require(isinstance(access, BundleAccess) and isinstance(manifest, RunManifest) and
            isinstance(catalog, ValidatedFactCatalog) and
            isinstance(config_v2, DetectorPolicy) and isinstance(limits, ReadLimits) and
            isinstance(units_context, UnitsContext), 'V2_INPUT_TYPE')
    config_v2.validate()
    limits.validate()
    started, external_checkpoint = time.monotonic(), checkpoint
    def checkpoint():
        require(time.monotonic()-started <= catalog.manifest['technical_limits']['max_wall_seconds'], 'V2_TIME_LIMIT')
        if external_checkpoint is not None:
            external_checkpoint()
    raw = access.manifest_bytes()
    require(raw == catalog.manifest_bytes and digest(manifest.data) == digest(catalog.manifest), 'V2_INPUT_CHANGED')
    verified_manifest = validate_manifest(strict_json(raw))
    access.authorize(verified_manifest)
    groups = metric_groups(catalog)
    basis_by_key, counter_recipes = basis_by_key or {}, counter_recipes or {}
    require(set(basis_by_key) <= set(groups) and set(counter_recipes) <= set(groups), 'V2_UNKNOWN_SERIES_CONFIG')
    require(all(isinstance(b, NativeComparisonBasis) for b in basis_by_key.values()) and
            all(isinstance(r, CounterRateRecipe) for r in counter_recipes.values()), 'V2_INPUT_TYPE')
    first_bytes = sum(s.get('reading', {}).get('compressed_snapshot_bytes', 0) for s in catalog.audit['sources'])
    require(first_bytes <= limits.max_total_read_bytes, 'V2_TOTAL_READ_LIMIT')
    remaining = min(limits.max_second_pass_bytes, verified_manifest.data['technical_limits']['max_input_bytes'])
    series, read_audit, series_audit, source_qa = [], [], [], []
    for desc in verified_manifest.data['sources']:
        if desc['source'] != 'metrics':
            continue
        checkpoint()
        source_qa.append(dict(source='metrics', source_alias=desc['alias'], availability=desc['availability']))
        if desc['availability']['status'] not in ('available', 'partial'):
            continue
        require(remaining > 0, 'V2_SECOND_PASS_LIMIT')
        total_remaining = limits.max_total_read_bytes-first_bytes-sum(r['compressed_bytes'] for r in read_audit)
        require(total_remaining > 0, 'V2_TOTAL_READ_LIMIT')
        table, consumed, reading = read_authorized_batches(access, desc,
            min(remaining, total_remaining),
            min(limits.max_rows_per_source, verified_manifest.data['technical_limits']['max_rows_per_source']),
            limits.batch_rows, limits.max_decoded_bytes)
        remaining -= consumed
        frame = normalize(table, desc, verified_manifest, catalog.document['manifest_sha256'],
                          catalog.document['semantic_config_sha256'])
        # Bind original raw Facts to the same bytes; do not reinterpret their values.
        actual_facts, _, _ = extract_metrics(frame, None)
        expected_facts = [f for f in catalog.document['facts'] if f['source_alias'] == desc['alias']]
        require(digest(sorted(actual_facts, key=lambda f: f['fact_id'])) ==
                digest(sorted(expected_facts, key=lambda f: f['fact_id'])), 'V2_FACT_SOURCE_MISMATCH')
        read_audit.append(dict(source_alias=desc['alias'], source_sha256=desc['sha256'],
            compressed_bytes=consumed, rows=len(frame.data), reading=reading))
        for key, parts in groups.items():
            if next(iter(parts.values()))['source_alias'] == desc['alias']:
                row, audit = _series(key, parts, frame, config_v2, units_context,
                    basis_by_key.get(key, NativeComparisonBasis()), counter_recipes.get(key), limits, checkpoint)
                series.append(row)
                series_audit.append(audit)
        del actual_facts, frame, table
    payload = dict(version=FORMAT_VERSION, manifest_sha256=catalog.document['manifest_sha256'],
        catalog_sha256=catalog.catalog_sha256, policy_sha256=digest(config_v2.to_dict()),
        units_context_sha256=units_context.sha256, series=sorted(series, key=lambda r: r['comparison_key']),
        source_qa=source_qa)
    result = dict(analytical=payload, audit=dict(input_origin='synthetic', limits=asdict(limits),
        first_pass_compressed_bytes=first_bytes, second_pass_compressed_bytes=sum(r['compressed_bytes'] for r in read_audit),
        sources=read_audit, series=series_audit, isolation='OS_ISOLATION_NOT_VERIFIED',
        transformations_do_not_activate_historical_registries=True))
    return MetricsSidecar(canonical(signed_document(result, 'sidecar-')))


def validate_sidecar_v2(sidecar, catalog, policy, units_context):
    """Validate reference binding and recompute statistics from stored exact bins.

    Source-byte/Fact binding is performed by build_sidecar_v2. This pure validator
    does not certify arbitrary serialized sidecars against source bytes by hashing.
    """
    try:
        require(isinstance(sidecar, MetricsSidecar), 'V2_INPUT_TYPE')
        policy.validate()
        doc = sidecar.document
        verify_signed(doc, 'sidecar-')
        a = doc['analytical']
        require(a['version'] == FORMAT_VERSION and a['catalog_sha256'] == catalog.catalog_sha256 and
                a['manifest_sha256'] == catalog.document['manifest_sha256'] and
                a['policy_sha256'] == digest(policy.to_dict()) and
                a['units_context_sha256'] == units_context.sha256, 'V2_DEPENDENCY_MISMATCH')
        require(doc['audit']['input_origin'] == 'synthetic' and a['source_qa'] ==
                [dict(source='metrics', source_alias=s['alias'], availability=s['availability'])
                 for s in catalog.manifest['sources'] if s['source'] == 'metrics'], 'V2_SOURCE_QA')
        groups = metric_groups(catalog)
        require(len(a['series']) == len(groups) and {r['comparison_key'] for r in a['series']} == set(groups), 'V2_SERIES_SET')
        for row in a['series']:
            key = row['comparison_key']
            parts = groups[key]
            f = parts.get('POST') or parts['PRE']
            require(row['source_fact_refs'] == sorted(p['fact_id'] for p in parts.values()) and
                    all(row[k] == f[k] for k in ('source_alias', 'source_sha256', 'entity', 'signal', 'operation', 'population', 'unit')) and
                    row['field'] == f['filters']['field'] and row['metric_kind'] == f['filters']['metric_kind'] and
                    row['native_identity'] == f['unit']['native_identity'], 'V2_REFERENCE_BINDING')
            expected_entity = identifier('raw-entity-', dict(manifest=a['manifest_sha256'],
                alias=f['source_alias'], source_sha256=f['source_sha256'], raw_kind='metric_owner',
                raw_name=f['entity'])) if f['entity'] else None
            require(row['entity_key'] == expected_entity and row['recipe']['bin_width_ns'] == policy.bin_width_ns and
                    row['recipe']['blocks'] == 3 and row['recipe']['numeric_parsing'] == 'binary64_exact_rational_v1',
                    'V2_RECIPE_OR_IDENTITY')
            body = {k: v for k, v in row.items() if k != 'observation_id'}
            require(row['observation_id'] == identifier('observation-', body) and
                    row['recipe_sha256'] == digest(row['recipe']), 'V2_DOCUMENT_HASH')
            require(row['units_reference'] == units_context.field_reference('metrics', row['field']), 'V2_UNITS_BINDING')
            basis = row['basis']['definition']
            require(row['basis']['basis_id'] == identifier('native-basis-', basis) and
                    basis['manifest_sha256'] == a['manifest_sha256'] and basis['comparison_key'] == key and
                    basis['source_sha256'] == f['source_sha256'] and basis['field'] == row['field'] and
                    basis['native_identity'] == row['native_identity'], 'V2_BASIS_BINDING')
            NativeComparisonBasis(**{k: basis[k] for k in asdict(NativeComparisonBasis())}).validate()
            audit = next(r for r in doc['audit']['series'] if r['comparison_key'] == key)
            for phase in ('PRE', 'POST'):
                p = row['phases'][phase]
                window = catalog.manifest['observation_windows']['reference' if phase == 'PRE' else 'analysis']
                require(p['window'] == window, 'V2_WINDOW')
                duration = (window['end_exclusive']-window['start'])*1_000_000_000
                indexes = [b['index'] for b in p['bins']]
                require(indexes == sorted(set(indexes)) and all(type(i) is int and i >= 0 and
                        i*policy.bin_width_ns < duration for i in indexes), 'V2_BINS')
                require(all(b['block'] == (3*b['index']*policy.bin_width_ns)//duration for b in p['bins']), 'V2_BLOCKS')
                require(all(p[k] == v for k, v in bin_statistics(p['bins']).items()), 'V2_DERIVED_STATISTICS')
                require(set(p['counts']) == {'finite', 'null', 'invalid'} and
                        all(type(n) is int and n >= 0 for n in p['counts'].values()), 'V2_COUNTS')
                raw_counts = p['input_unique_counts']
                require(set(raw_counts) == {'finite', 'null', 'invalid'} and
                        all(type(n) is int and n >= 0 for n in raw_counts.values()), 'V2_COUNTS')
                original_n = parts[phase]['scopes'][0]['n_rows'] if phase in parts else 0
                require(sum(raw_counts.values()) + audit['phases'][phase]['duplicates_ignored'] == original_n and
                        audit['phases'][phase]['input_records'] == original_n and
                        p['counts']['finite'] >= p['valid_bins'], 'V2_COUNTS')
                if row['recipe']['counter_rate'] is None:
                    require(p['counts'] == raw_counts, 'V2_COUNTS')
                else:
                    CounterRateRecipe(**row['recipe']['counter_rate']).validate()
                    require(row['metric_kind'] == 'counter' and sum(p['counts'].values()) <=
                            max(0, sum(raw_counts.values())-1), 'V2_COUNTS')
        return a
    except BundleError:
        raise
    except (KeyError, TypeError, ValueError, AttributeError, ZeroDivisionError) as exc:
        raise BundleError('V2_SIDECAR_INVALID') from exc
