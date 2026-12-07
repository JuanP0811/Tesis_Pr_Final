import json

import pyarrow as pa
import pytest

from rca_b0.errors import BundleError
from rca_b0.ingestion import inspect_bundle,timestamps_to_ns
from bundle_support import absent,manifest,write_manifest,write_source


@pytest.mark.parametrize('unit,factor',[('s',1),('ms',1000),('us',1000000),('ns',1000000000)])
def test_unit_conversion_and_boundary(unit,factor):
    values=[0,719*factor,720*factor,1439*factor,1440*factor,None]
    result=timestamps_to_ns(values,unit)
    assert result==[0,719000000000,720000000000,1439000000000,1440000000000,None]


@pytest.mark.parametrize('values,unit',[([2**63-1],'s'),([1.5],'s'),([True],'s'),([0],'unknown')])
def test_bad_timestamp(values,unit):
    with pytest.raises(BundleError):timestamps_to_ns(values,unit)


def test_synthetic_inspection(bundle):
    root,_=bundle;result=inspect_bundle(root)
    metric=result['sources'][0]
    assert (metric['rows_total'],metric['rows_pre'],metric['rows_post'],metric['rows_outside'],metric['timestamp_nulls'])==(6,2,2,1,1)
    assert metric['nulls_by_column']['value']==1
    assert result['sources'][1]['rows_total'] is None
    assert result['sources'][2]['availability']['status']=='not_collected'
    assert result['isolation']=='OS_ISOLATION_NOT_VERIFIED'
    assert result['diagnosis_performed'] is False


@pytest.mark.parametrize('timestamps',[[],[720,721],[0,1],[0,0]])
def test_empty_and_one_sided_sources(tmp_path,timestamps):
    root=tmp_path/'empty';root.mkdir()
    table=pa.table({'time':pa.array(timestamps,type=pa.int64()),'value':pa.array([0.0]*len(timestamps),type=pa.float64())})
    source=write_source(root,'metrics',table,{'timestamp':'time'},'s','metrics_wide_v1')
    source['availability']={'status':'partial','reason_code':'PARTIAL_CAPTURE'}
    doc=manifest([source,absent('logs','unavailable'),absent('traces'),absent('kubernetes')]);write_manifest(root,doc)
    result=inspect_bundle(root);r=result['sources'][0]
    assert r['rows_total']==len(timestamps)
    assert r['rows_pre']==sum(0<=t<720 for t in timestamps)
    assert r['rows_post']==sum(720<=t<1440 for t in timestamps)
    assert 'mean' not in json.dumps(result) and 'anomaly' not in json.dumps(result)
    assert result['sources'][1]['rows_total'] is None


def test_all_uncollected(tmp_path):
    root=tmp_path/'none';root.mkdir()
    write_manifest(root,manifest([absent(s) for s in ['metrics','logs','traces','kubernetes']]))
    r=inspect_bundle(root)
    assert r['files_read']==['run_manifest.json']
    assert all(s['rows_total'] is None for s in r['sources'])


def test_deterministic_technical_content(bundle):
    root,_=bundle;a=inspect_bundle(root);b=inspect_bundle(root)
    a.pop('wall_seconds');b.pop('wall_seconds')
    assert a==b
