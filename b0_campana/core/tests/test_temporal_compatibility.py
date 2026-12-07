"""Synthetic temporal regressions: integer precision, window edges and passive auxiliaries."""
import pyarrow as pa
import pytest

from bundle_support import absent, manifest, write_manifest, write_source
from rca_b0.adapters.tabular_offline import normalize
from rca_b0.contracts import RunManifest, Window
from rca_b0.errors import BundleError
from rca_b0.extraction import extract_bundle
from rca_b0.ingestion import inspect_bundle, timestamps_to_ns
from rca_b0.models import ExtractionConfig


# Artificial epoch, not a timestamp or temporal anchor taken from any case.
ORIGIN = 1_700_000_000
SPLIT = ORIGIN + 720
END = ORIGIN + 1440


def windows():
    return RunManifest(
        {'observation_windows': {
            'reference': {'start': ORIGIN, 'end_exclusive': SPLIT},
            'analysis': {'start': SPLIT, 'end_exclusive': END},
        }}, Window(ORIGIN, SPLIT), Window(SPLIT, END))


@pytest.mark.parametrize('unit,ticks_per_second,tick_ns', [
    ('s', 1, 1_000_000_000), ('ms', 1000, 1_000_000),
    ('us', 1_000_000, 1000), ('ns', 1_000_000_000, 1),
])
def test_exact_epoch_precision_and_half_open_edges(unit, ticks_per_second, tick_ns):
    ticks = [ORIGIN*ticks_per_second-1, ORIGIN*ticks_per_second,
             SPLIT*ticks_per_second-1, SPLIT*ticks_per_second,
             END*ticks_per_second-1, END*ticks_per_second, None]
    expected_ns = [ORIGIN*1_000_000_000-tick_ns, ORIGIN*1_000_000_000,
                   SPLIT*1_000_000_000-tick_ns, SPLIT*1_000_000_000,
                   END*1_000_000_000-tick_ns, END*1_000_000_000, None]
    table = pa.table({'clock': pa.array(ticks, type=pa.int64()), 'reading': [1.]*7})
    descriptor = {'timestamp': {'column': 'clock', 'unit': unit}}
    frame = normalize(table, descriptor, windows(), '0'*64, '1'*64)
    assert timestamps_to_ns(ticks, unit) == expected_ns
    assert frame.data['_time_ns'].tolist()[:-1] == expected_ns[:-1]
    assert frame.data['_time_ns'].isna().tolist() == [False]*6 + [True]
    assert str(frame.data['_time_ns'].dtype) == 'Int64'
    assert frame.data['_phase'].tolist() == ['OUT', 'PRE', 'PRE', 'POST', 'POST', 'OUT', 'OUT']


@pytest.mark.parametrize('unit,factor', [('s', 1_000_000_000), ('ms', 1_000_000), ('us', 1000), ('ns', 1)])
def test_signed_integer_conversion_limit_neighbours(unit, factor):
    maximum = (2**63-1)//factor
    minimum = -(2**63//factor)
    assert timestamps_to_ns([minimum, maximum, None], unit) == [minimum*factor, maximum*factor, None]
    with pytest.raises(BundleError, match='TIMESTAMP_OVERFLOW'):
        timestamps_to_ns([maximum+1], unit)
    with pytest.raises(BundleError, match='TIMESTAMP_OVERFLOW'):
        timestamps_to_ns([minimum-1], unit)


@pytest.mark.parametrize('value', ['12:34', '2024-01-01T00:00:00Z', float(ORIGIN*1_000_000), True])
def test_primary_clock_never_accepts_text_or_float_as_integer_time(value):
    with pytest.raises(BundleError, match='TIMESTAMP_VALUE'):
        timestamps_to_ns([value], 'us')


def test_auxiliary_hhmm_and_milliseconds_do_not_override_primary_or_duration():
    ticks = [SPLIT*1_000_000-1, SPLIT*1_000_000, END*1_000_000-1, END*1_000_000, None]
    durations = [1000, 2000, None, 4000, 5000]
    table = pa.table({'startTime': pa.array(ticks, type=pa.int64()),
        # Intentionally unusable as the clock: an auxiliary is not an authority.
        'startTimeMillis': pa.array([0]*5, type=pa.int64()),
        'time': pa.array(['12:34']*5), 'duration': pa.array(durations, type=pa.int64())})
    descriptor = {'timestamp': {'column': 'startTime', 'unit': 'us'}, 'units': [
        {'field': 'startTime', 'unit': 'us', 'status': 'documented', 'native_identity': 'field-startTime'},
        {'field': 'duration', 'unit': 'unknown', 'status': 'unknown', 'native_identity': 'field-duration'},
    ]}
    frame = normalize(table, descriptor, windows(), '0'*64, '1'*64)
    assert frame.data['_phase'].tolist() == ['PRE', 'POST', 'POST', 'OUT', 'OUT']
    assert frame.unit('duration')['unit'] == 'unknown'
    assert frame.unit('duration')['status'] == 'unknown'
    assert frame.data['duration'].dropna().tolist() == [1000, 2000, 4000, 5000]
    assert frame.null_masks['duration'].tolist() == [False, False, True, False, False]
    assert frame.unit('startTimeMillis')['status'] == 'missing_declaration'


def test_microsecond_floor_millisecond_relation_preserves_whole_second_windows():
    micro = [ORIGIN*1_000_000-1, ORIGIN*1_000_000,
             SPLIT*1_000_000-1, SPLIT*1_000_000, SPLIT*1_000_000+999,
             END*1_000_000-1, END*1_000_000, None]
    milli = [v//1000 if v is not None else None for v in micro]
    expected = ['OUT', 'PRE', 'PRE', 'POST', 'POST', 'POST', 'OUT', 'OUT']
    frames = []
    for values, unit in [(micro, 'us'), (milli, 'ms')]:
        table = pa.table({'clock': pa.array(values, type=pa.int64())})
        frames.append(normalize(table, {'timestamp': {'column': 'clock', 'unit': unit}}, windows(), '0'*64, '1'*64))
    assert frames[0].data['_phase'].tolist() == expected
    assert frames[1].data['_phase'].tolist() == expected
    # Phase equivalence at whole-second edges does not mean identical precision.
    assert timestamps_to_ns([micro[2]], 'us')[0] - timestamps_to_ns([milli[2]], 'ms')[0] == 999_000


def make_mixed_precision_bundle(root):
    root.mkdir()
    seconds = [ORIGIN-1, ORIGIN, SPLIT-1, SPLIT, END-1, END, None]
    metric = pa.table({'time': pa.array(seconds, type=pa.int64()), 'service-a_measurement': [1.]*7})
    logs = pa.table({'timestamp': pa.array([s*1000 if s is not None else None for s in seconds], type=pa.int64()),
                     'container_name': ['service-a']*7, 'message': ['synthetic marker']*7})
    traces = pa.table({'startTime': pa.array([s*1_000_000 if s is not None else None for s in seconds], type=pa.int64()),
        'startTimeMillis': pa.array([s*1000 if s is not None else None for s in seconds], type=pa.int64()),
        'time': ['00:00']*7, 'serviceName': ['service-a']*7, 'traceID': ['trace-'+str(i) for i in range(7)],
        'spanID': ['span-'+str(i) for i in range(7)], 'parentSpanID': pa.array([None]*7, type=pa.string()),
        'operationName': ['Synthetic/Call']*7, 'duration': pa.array([1000]*7, type=pa.int64()),
        'statusCode': pa.array([0]*7, type=pa.int64())})
    descriptors = [
        write_source(root, 'metrics', metric, {'timestamp': 'time'}, 's', 'metrics_wide_v1'),
        write_source(root, 'logs', logs, {'timestamp': 'timestamp', 'entity': 'container_name', 'message': 'message'}, 'ms', 'logs_table_v1'),
        write_source(root, 'traces', traces, {'timestamp': 'startTime', 'entity': 'serviceName', 'trace_id': 'traceID',
            'span_id': 'spanID', 'parent_span_id': 'parentSpanID', 'operation': 'operationName', 'duration': 'duration',
            'status': 'statusCode'}, 'us', 'traces_table_v1'),
        absent('kubernetes'),
    ]
    write_manifest(root, manifest(descriptors, start=ORIGIN, split=SPLIT, end=END))
    return root


@pytest.mark.parametrize('batch_rows', [1, 8])
def test_inspect_extract_mixed_precision_with_null_and_exact_right_endpoint(tmp_path, batch_rows):
    root = make_mixed_precision_bundle(tmp_path/'mixed-clock-neutral')
    inspected = inspect_bundle(root)
    facts, audit = extract_bundle(root, config=ExtractionConfig(batch_rows=batch_rows))
    for source in inspected['sources']:
        if source['source'] == 'kubernetes':
            assert source['rows_total'] is None
            continue
        assert (source['rows_total'], source['rows_pre'], source['rows_post'], source['rows_outside'], source['timestamp_nulls']) == (7, 2, 2, 2, 1)
    for source in audit['sources']:
        if source['source'] == 'kubernetes':
            assert source['rows_examined'] is None
            continue
        assert (source['rows_examined'], source['rows_pre'], source['rows_post'], source['rows_outside'], source['timestamp_nulls']) == (7, 2, 2, 3, 1)
        assert source['rows_outside_includes_missing_timestamps'] is True
    span_facts = [f for f in facts['facts'] if f['source'] == 'traces' and f['statistic'] == 'distribution_summary']
    assert span_facts and all(f['unit']['unit'] == 'unknown' for f in span_facts)
    assert all(f['population'] == 'unknown_role_total' for f in span_facts)
    assert audit['diagnosis_performed'] is False
    assert not any(f['population'] in {'paired_gap', 'paired_client', 'paired_server'} for f in facts['facts'])
