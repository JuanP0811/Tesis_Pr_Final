import pyarrow as pa
import pytest
from rca_b0.extraction import extract_bundle
from rca_b0.models import ExtractionConfig,TraceProfile


def span(role,span_id,parent=None,*,trace='trace-a',owner=None,op='rpc/Op',start=0,duration=1,status=0,unit='ms'):
    return dict(span_kind=role,spanID=span_id,parentSpanID=parent,traceID=trace,
        serviceName=owner or ('service-a' if role=='CLIENT' else 'service-b'),operationName=op,
        startTime=start,duration=duration,statusCode=status,duration_unit=unit)


def trace_table(rows):
    types={k:pa.string() for k in ['span_kind','spanID','parentSpanID','traceID','serviceName','operationName','duration_unit']}
    types.update(startTime=pa.int64(),duration=pa.float64(),statusCode=pa.int64())
    return pa.table({k:pa.array([r[k] for r in rows],type=t) for k,t in types.items()})


def run(make,rows,*,roles=True,known_unit=True,row_units=False,protocol='grpc'):
    root,_=make({'traces':trace_table(rows)},units={'duration':'ms'} if known_unit else {})
    cfg=ExtractionConfig(traces=TraceProfile(role_column='span_kind' if roles else None,status_protocol=protocol,
                                           duration_unit_column='duration_unit' if row_units else None))
    f,a=extract_bundle(root,config=cfg)
    return f,next(s['details'] for s in a['sources'] if s['source']=='traces')


def test_T01_true_pair_same_population_and_ids(make_fact_bundle):
    f,a=run(make_fact_bundle,[span('CLIENT','00000000000000000001',duration=10),span('SERVER','server-a','00000000000000000001',duration=2)])
    assert a['pairs_verified']==1
    assert a['pair_key_examples'][0]['client_span_id']=='00000000000000000001'
    pairfacts=[x for x in f['facts'] if x['phase']=='PRE' and x['population'] in ['paired_client','paired_server']]
    assert len(pairfacts)==2
    assert len({x['filters']['paired_valid_duration_population_sha256'] for x in pairfacts})==1
    assert next(x for x in f['facts'] if x['population']=='paired_gap' and x['phase']=='PRE')['value']['statistics']['mean']==8


@pytest.mark.parametrize('change',['trace','operation','parent','role'])
def test_T02_false_pairs_not_by_window_service(make_fact_bundle,change):
    server=span('SERVER','s','c')
    if change=='trace':server['traceID']='other'
    if change=='operation':server['operationName']='rpc/Other'
    if change=='parent':server['parentSpanID']='missing'
    if change=='role':server['span_kind']='CLIENT'
    _,a=run(make_fact_bundle,[span('CLIENT','c'),server])
    assert a['pairs_verified']==0


def test_T03_duplicate_ids_quarantine_all(make_fact_bundle):
    _,a=run(make_fact_bundle,[span('CLIENT','c'),span('CLIENT','c'),span('SERVER','s','c')])
    assert a['duplicate_id_rows']==2 and a['pairs_verified']==0


def test_T03_multiple_servers_no_first_candidate(make_fact_bundle):
    _,a=run(make_fact_bundle,[span('CLIENT','c'),span('SERVER','s1','c'),span('SERVER','s2','c')])
    assert a['pairs_verified']==0
    assert a['coverage_by_phase'][0]['client_states']['ambiguous']==1


@pytest.mark.parametrize('server_time',[720,1440])
def test_T04_cross_phase_or_outside_audited(make_fact_bundle,server_time):
    _,a=run(make_fact_bundle,[span('CLIENT','c',start=719),span('SERVER','s','c',start=server_time)])
    assert a['pairs_verified']==0 and a['exclusion_reasons']['cross_phase_outside_or_missing_time']==1


def test_T05_missing_counterpart_and_unknown_semantics(make_fact_bundle):
    f,a=run(make_fact_bundle,[span('CLIENT','c'),span('SERVER','s','missing')])
    assert a['pairs_verified']==0
    assert a['coverage_by_phase'][0]['client_states']['no_compatible_server_observed']==1
    f,a=run(make_fact_bundle,[span('CLIENT','c'),span('SERVER','s','c')],roles=False,known_unit=False,protocol=None)
    assert a['pairs_verified'] is None and a['pairing_status']=='not_assessable'
    assert all(x['population'] not in ['paired_client','paired_server','paired_gap'] for x in f['facts'])


def test_T06_unknown_status_not_success_and_no_fault_labels(make_fact_bundle):
    rows=[span('CLIENT','c1',status=None),span('CLIENT','c2',status=999),span('CLIENT','c3',status=14)]
    f,_=run(make_fact_bundle,rows)
    p=next(x for x in f['facts'] if x['population']=='client_total' and x['phase']=='PRE')
    assert p['value']['status']['semantic_unknown_records']==2
    assert p['value']['status']['semantic_failure_records']==1
    f,_=run(make_fact_bundle,rows,protocol=None)
    p=next(x for x in f['facts'] if x['population']=='client_total' and x['phase']=='PRE')
    assert p['value']['status']['semantic_success_records'] is None
    assert p['value']['status']['semantic_failure_records'] is None
    assert all('fault_family' not in x for x in f['facts'])


@pytest.mark.parametrize('mode',['unknown','different'])
def test_T07_gap_units_not_invented(make_fact_bundle,mode):
    rows=[span('CLIENT','c',duration=10,unit='ms'),span('SERVER','s','c',duration=2,unit='us')]
    f,a=run(make_fact_bundle,rows,known_unit=False,row_units=mode=='different')
    assert a['pairs_verified']==1
    assert not any(x['population']=='paired_gap' for x in f['facts'])
    assert any(q['code']=='GAP_UNIT_NOT_COMPARABLE' for q in f['quality_issues'])


def test_T08_quantile_of_gaps_not_difference_of_quantiles(make_fact_bundle):
    rows=[]
    for i,(c,s) in enumerate(zip([0,10,10],[0,0,10])):
        rows += [span('CLIENT','c'+str(i),duration=c),span('SERVER','s'+str(i),'c'+str(i),duration=s)]
    f,_=run(make_fact_bundle,rows)
    stat=lambda population:next(x for x in f['facts'] if x['population']==population and x['phase']=='PRE')['value']['statistics']['p90']
    assert stat('paired_gap')==pytest.approx(8)
    assert stat('paired_client')-stat('paired_server')==pytest.approx(2)


def test_T09_client_total_differs_from_paired(make_fact_bundle):
    f,a=run(make_fact_bundle,[span('CLIENT','c1',duration=1),span('CLIENT','c2',duration=100),span('SERVER','s','c1',duration=.5)])
    stat=lambda population:next(x for x in f['facts'] if x['population']==population and x['phase']=='PRE')['value']['statistics']['mean']
    assert stat('client_total')==50.5 and stat('paired_client')==1
    assert a['coverage_by_phase'][0]['paired_fraction']==.5


def test_T10_repeated_calls_not_retries_and_export_separate(make_fact_bundle):
    rows=[span('CLIENT','c1'),span('CLIENT','c2'),span('SERVER','export',op='opentelemetry.TraceService/Export'),span('SERVER','health',op='grpc.health.v1.Health/Check')]
    f,a=run(make_fact_bundle,rows)
    purposes={x['filters'].get('purpose') for x in f['facts'] if x['statistic']=='distribution_summary'}
    assert {'telemetry_export','health_check','other_operation'}<=purposes
    assert 'retry_count' not in a


def test_invalid_duration_joint_pair_population_and_negative_gap(make_fact_bundle):
    f,a=run(make_fact_bundle,[span('CLIENT','c1',duration=None),span('SERVER','s1','c1',duration=2),
        span('CLIENT','c2',duration=1),span('SERVER','s2','c2',duration=3)])
    client=next(x for x in f['facts'] if x['population']=='paired_client' and x['phase']=='PRE')
    server=next(x for x in f['facts'] if x['population']=='paired_server' and x['phase']=='PRE')
    assert client['value']['n_valid']==server['value']['n_valid']==1
    gap=next(x for x in f['facts'] if x['population']=='paired_gap' and x['phase']=='PRE')
    assert gap['value']['statistics']['mean']==-2 and gap['value']['negative_gap_records']==1


def test_operation_normalization_requires_explicit_profile(make_fact_bundle):
    rows=[span('CLIENT','c',op='hipstershop.Service/Op'),span('SERVER','s','c',op='grpc.hipstershop.Service/Op')]
    root,_=make_fact_bundle({'traces':trace_table(rows)},units={'duration':'ms'})
    _,a=extract_bundle(root,config=ExtractionConfig(traces=TraceProfile(role_column='span_kind')))
    assert next(s['details'] for s in a['sources'] if s['source']=='traces')['pairs_verified']==0
    _,a=extract_bundle(root,config=ExtractionConfig(traces=TraceProfile(role_column='span_kind',operation_normalization='grpc_prefix_v1')))
    assert next(s['details'] for s in a['sources'] if s['source']=='traces')['pairs_verified']==1
