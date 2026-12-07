import pyarrow as pa
import pytest
from rca_b0.extraction import extract_bundle
from rca_b0.models import ExtractionConfig,LogProfile
from rca_b0.errors import BundleError


def log_table(messages,times=None,**extra):
    return pa.table({'timestamp':pa.array(times or list(range(len(messages))),type=pa.int64()),
                     'container_name':['service-a']*len(messages),'message':pa.array(messages,type=pa.string()),**extra})


def log_facts(result):return [f for f in result['facts'] if f['statistic']=='text_record_summary']


def test_L01_severity_only_when_declared(make_fact_bundle):
    root,_=make_fact_bundle({'logs':log_table(['normal','timeout'],severity=pa.array(['INFO','WARN']))})
    f,_=extract_bundle(root);pre=next(x for x in log_facts(f) if x['phase']=='PRE')
    assert pre['value']['severity_counts'] is None
    f,_=extract_bundle(root,config=ExtractionConfig(logs=LogProfile(severity_column='severity')))
    assert next(x for x in log_facts(f) if x['phase']=='PRE')['value']['severity_counts']=={'INFO':1,'WARN':1}


def test_L02_multiline_records_not_events(make_fact_bundle):
    t=log_table(['error line','exception line','unavailable line'],event_id=pa.array(['event-a']*3))
    root,_=make_fact_bundle({'logs':t})
    f,_=extract_bundle(root);p=next(x for x in log_facts(f) if x['phase']=='PRE')
    assert p['value']['n_records']==3 and p['value']['unique_verified_event_ids'] is None
    f,_=extract_bundle(root,config=ExtractionConfig(logs=LogProfile(event_id_column='event_id')))
    p=next(x for x in log_facts(f) if x['phase']=='PRE')
    assert p['value']['n_records']==3 and p['value']['unique_verified_event_ids']==1


def test_L03_no_matches_no_rows_and_absence_different(make_fact_bundle):
    root,_=make_fact_bundle({'logs':log_table(['normal'])})
    f,a=extract_bundle(root);g=log_facts(f)
    pre=next(x for x in g if x['phase']=='PRE');post=next(x for x in g if x['phase']=='POST')
    assert pre['value']['n_records']==1 and pre['value']['matched_records']['error']==0
    assert post['value']['n_records']==0 and post['assessability']=='not_assessable'
    assert next(s for s in a['sources'] if s['source']=='traces')['rows_examined'] is None


def test_L04_export_health_separate_not_functional_classifier(make_fact_bundle):
    root,_=make_fact_bundle({'logs':log_table(['traces export: timeout','grpc.health.v1.Health/Check failed','request unavailable'])})
    f,_=extract_bundle(root)
    purposes={x['filters']['purpose']:x['value']['n_records'] for x in log_facts(f) if x['phase']=='PRE'}
    assert purposes=={'telemetry_export':1,'health_check':1,'unclassified':1}
    assert all('fault_family' not in x for x in f['facts'])


def test_L05_null_and_context_limits(make_fact_bundle):
    root,_=make_fact_bundle({'logs':log_table([None,'ERROR '+('x'*1000),'timeout','exception'])})
    f,_=extract_bundle(root,config=ExtractionConfig(context_records=1,context_characters=20))
    p=next(x for x in log_facts(f) if x['phase']=='PRE')
    assert p['value']['n_message_null']==1 and p['value']['matching_context_rows_omitted']==2
    assert len(p['value']['context'][0]['message'])==20 and p['value']['context'][0]['characters_truncated']


def test_profile_unknown_column_rejected(make_fact_bundle):
    root,_=make_fact_bundle({'logs':log_table(['error'])})
    with pytest.raises(BundleError,match='PROFILE_COLUMN'):
        extract_bundle(root,config=ExtractionConfig(logs=LogProfile(severity_column='not_declared')))


def test_L05_invalid_utf8_is_technical_failure_not_zero_matches(make_fact_bundle):
    import struct
    bad=pa.Array.from_buffers(pa.string(),1,[None,pa.py_buffer(struct.pack('<ii',0,1)),pa.py_buffer(b'\xff')])
    t=pa.table({'timestamp':pa.array([0],type=pa.int64()),'container_name':['service-a'],'message':bad})
    root,_=make_fact_bundle({'logs':t})
    with pytest.raises(BundleError,match='PARQUET_INVALID'):extract_bundle(root)
