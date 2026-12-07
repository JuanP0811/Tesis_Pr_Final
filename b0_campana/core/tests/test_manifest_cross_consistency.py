"""H3: contradictions previously accepted; fixtures remain neutral and artificial."""
import copy

import pyarrow as pa
import pytest

from bundle_support import absent, manifest, write_source
from rca_b0.contracts import validate_manifest
from rca_b0.errors import BundleError


@pytest.mark.parametrize('mutation,code',[
    ('timestamp_unit_differs','TIMESTAMP_UNIT_MISMATCH'),
    ('timestamp_role_message','COLUMN_ROLE'),
    ('unknown_captured','AVAILABILITY_REASON'),
    ('temporal_unit_missing','TIMESTAMP_UNIT_DECLARATION'),
    ('temporal_unit_unknown','TIMESTAMP_UNIT_MISMATCH'),
    ('unit_identity_wrong','UNIT_IDENTITY'),
    ('reused_mapping_column','COLUMN_MAP_ALIAS'),
    ('entity_numeric','COLUMN_ROLE_TYPE'),
    ('message_role_on_value','COLUMN_ROLE'),
    ('role_timestamp_twice','UNMAPPED_COLUMN_ROLE'),
])
def test_semantic_contradictions(bundle,mutation,code):
    _,doc=bundle;s=doc['sources'][0]
    if mutation=='timestamp_unit_differs':s['units'][0]['unit']='ms'
    if mutation=='timestamp_role_message':s['schema_columns'][0]['role']='message'
    if mutation=='unknown_captured':doc['sources'][1]['availability']['reason_code']='CAPTURED'
    if mutation=='temporal_unit_missing':s['units']=[u for u in s['units'] if u['field']!='time']
    if mutation=='temporal_unit_unknown':s['units'][0].update(unit='unknown',status='unknown')
    if mutation=='unit_identity_wrong':s['units'][0]['native_identity']='field-other'
    if mutation=='reused_mapping_column':s['column_map']['signal']='entity'
    if mutation=='entity_numeric':s['schema_columns'][1]['logical_type']='int64'
    if mutation=='message_role_on_value':s['schema_columns'][3]['role']='message'
    if mutation=='role_timestamp_twice':
        s['schema_columns'].append(dict(name='aux',logical_type='int64',nullable=True,role='timestamp'))
    with pytest.raises(BundleError,match=code):validate_manifest(doc)


@pytest.mark.parametrize('status,reason',[
    ('available','CAPTURED'),('partial','PARTIAL_CAPTURE'),('unavailable','MISSING_CAPTURE'),
    ('not_collected','NOT_COLLECTED'),('unknown','NOT_VERIFIED')])
def test_legal_availability_reason_pairs(bundle,status,reason):
    _,doc=bundle
    if status in ['available','partial']:
        doc['sources'][0]['availability'].update(status=status,reason_code=reason)
    else:
        doc['sources'][1]=absent('logs',status)
        assert doc['sources'][1]['availability']['reason_code']==reason
    validate_manifest(doc)


@pytest.mark.parametrize('status,reason',[
    ('available','NOT_VERIFIED'),('partial','CAPTURED'),('unavailable','NOT_VERIFIED'),
    ('not_collected','MISSING_CAPTURE'),('unknown','CAPTURED')])
def test_bad_availability_reason_pairs(bundle,status,reason):
    _,doc=bundle
    if status in ['available','partial']:s=doc['sources'][0]
    else:s=doc['sources'][1]=absent('logs',status)
    s['availability'].update(status=status,reason_code=reason)
    with pytest.raises(BundleError,match='AVAILABILITY_REASON'):validate_manifest(doc)


def test_wide_non_numeric_measurement_rejected(tmp_path):
    root=tmp_path/'neutral';root.mkdir()
    table=pa.table({'time':pa.array([0,720],type=pa.int64()),'value':pa.array([0.,1.])})
    s=write_source(root,'metrics',table,{'timestamp':'time'},'s','metrics_wide_v1')
    s['schema_columns'][1]['logical_type']='string'
    doc=manifest([s,absent('logs'),absent('traces'),absent('kubernetes')])
    with pytest.raises(BundleError,match='MEASUREMENT_TYPE'):validate_manifest(doc)


@pytest.mark.parametrize('source,mapping,fields,mutate',[
    ('logs',dict(timestamp='time',entity='service',message='message'),
      dict(time=pa.array([0],type=pa.int64()),service=pa.array(['service-a']),message=pa.array(['ok'])),('message','int64')),
    ('traces',dict(timestamp='start',entity='service',trace_id='trace',span_id='span',parent_span_id='parent',operation='op',duration='duration',status='status'),
      dict(start=pa.array([0],type=pa.int64()),service=pa.array(['service-a']),trace=pa.array(['trace-a']),span=pa.array(['span-a']),parent=pa.array([None],type=pa.string()),op=pa.array(['rpc/Op']),duration=pa.array([1],type=pa.int64()),status=pa.array([0],type=pa.int64())),('trace','int64')),
])
def test_mapped_string_role_cannot_be_numeric(tmp_path,source,mapping,fields,mutate):
    root=tmp_path/'neutral';root.mkdir();table=pa.table(fields)
    adapter='logs_table_v1' if source=='logs' else 'traces_table_v1'
    s=write_source(root,source,table,mapping,'s',adapter)
    next(c for c in s['schema_columns'] if c['name']==mutate[0])['logical_type']=mutate[1]
    sources=[s if k==source else absent(k) for k in ['metrics','logs','traces','kubernetes']]
    with pytest.raises(BundleError,match='COLUMN_ROLE_TYPE'):validate_manifest(manifest(sources))
