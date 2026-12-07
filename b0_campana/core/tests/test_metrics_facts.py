import json
import math
import statistics
import numpy as np
import pyarrow as pa
import pytest
from rca_b0.extraction import extract_bundle
from rca_b0.statistics import describe


def metric_table(values,times):
    return pa.table({'time':pa.array(times,type=pa.int64()),'service-a_load':pa.array(values,type=pa.float64())})


def summaries(facts):
    return {f['phase']:f for f in facts['facts'] if f['statistic']=='distribution_summary'}


def test_M01_masks_quantiles_and_independent_arithmetic(make_fact_bundle):
    root,_=make_fact_bundle({'metrics':metric_table([1,None,float('nan'),float('inf'),float('-inf'),3,4],[0,1,2,3,4,5,720])})
    f,_=extract_bundle(root);r=summaries(f)['PRE']['value']
    assert (r['n_valid'],r['n_null'],r['n_invalid'])==(2,1,3)
    s=r['statistics'];assert s['mean']==statistics.mean([1.,3.]) and s['median']==2
    assert s['std_ddof0']==math.sqrt(((1-2)**2+(3-2)**2)/2)
    assert s['p90']==pytest.approx(1+.9*(3-1)) and s['p99']==pytest.approx(2.98)
    json.dumps(f,allow_nan=False)


@pytest.mark.parametrize('values',[([0,0,1,1]),([5,5,5,5]),([2,2,3,3])])
def test_M02_M03_zero_baseline_and_variance(make_fact_bundle,values):
    root,_=make_fact_bundle({'metrics':metric_table(values,[0,1,720,721])},units={'service-a_load':'count'})
    f,_=extract_bundle(root);p=summaries(f)['PRE']['value']['statistics']
    assert p['std_ddof0']==0
    comparison=next(x for x in f['facts'] if x['statistic']=='reference_comparison')['value']['changes']['mean']
    assert comparison['absolute_change']==values[2]-values[0]
    if values[0]==0:assert 'relative_change' not in comparison
    else:assert comparison['relative_change']==(values[2]-values[0])/abs(values[0])
    assert all('anomaly' not in x for x in f['facts'])


def test_empty_pre_is_not_zero(make_fact_bundle):
    root,_=make_fact_bundle({'metrics':metric_table([0,2],[720,721])})
    f,_=extract_bundle(root);pre=summaries(f)['PRE']
    assert pre['value']['n_rows']==0 and pre['value']['statistics']['mean'] is None
    c=next(x for x in f['facts'] if x['statistic']=='reference_comparison')
    assert c['assessability']=='not_assessable' and c['value']['changes']=={}


def test_M04_unknown_unit_native_identity_and_missing_identity(make_fact_bundle):
    root,doc=make_fact_bundle({'metrics':metric_table([1e-12,1.],[0,720])})
    f,_=extract_bundle(root);c=next(x for x in f['facts'] if x['statistic']=='reference_comparison')
    assert c['assessability']=='assessable_native_identity_only'
    assert c['unit']['unit']=='unknown' and c['value']['changes']['mean']['absolute_change']>0
    doc['sources'][0]['units']=[u for u in doc['sources'][0]['units'] if u['field']=='time']
    (root/'run_manifest.json').write_text(json.dumps(doc),encoding='utf-8')
    f,_=extract_bundle(root);c=next(x for x in f['facts'] if x['statistic']=='reference_comparison')
    assert c['assessability']=='not_assessable' and c['value']['changes']=={}


def test_M05_series_p90_not_request_p90(make_fact_bundle):
    t=pa.table({'time':pa.array([0,1,2],type=pa.int64()),'service-a_latency-90':[10.,20.,100.]})
    root,_=make_fact_bundle({'metrics':t},metric_kind='quantile_series')
    f,_=extract_bundle(root);p=summaries(f)['PRE']
    assert p['signal']=='latency-90'
    assert p['value']['statistics']['mean']==pytest.approx(130/3)
    assert p['value']['statistics']['p90']==pytest.approx(84)
    assert 'not_global_request_quantiles' in p['filters']['statistic_semantics']


def test_M06_counter_reset_no_rate_or_type_guess(make_fact_bundle):
    root,_=make_fact_bundle({'metrics':metric_table([10,1,15],[0,1,720])},metric_kind='counter')
    f,_=extract_bundle(root)
    assert any(q['code']=='COUNTER_RATE_NOT_DERIVED' for q in f['quality_issues'])
    assert next(x for x in f['facts'] if x['statistic']=='reference_comparison')['value']['rates_derived'] is False


def test_long_mapping_and_entity_preservation(make_fact_bundle):
    t=pa.table({'time':pa.array([0,720],type=pa.int64()),'entity':['service-z','service-z'],'signal':['signal-b','signal-b'],'value':[1.,2.]})
    root,_=make_fact_bundle({'metrics':t},metric_long=True)
    f,_=extract_bundle(root)
    assert {x['entity'] for x in f['facts']}=={'service-z'}
    assert {x['signal'] for x in f['facts']}=={'signal-b'}


def test_nonfinite_output_overflow_becomes_explicit_null():
    r=describe([1e308,1e308],[False,False])
    assert r['statistics']['mean'] is None and 'mean' in r['statistic_not_computable']
    json.dumps(r,allow_nan=False)
