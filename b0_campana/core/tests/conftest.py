from pathlib import Path
import sys

import pytest

TOOLS=Path(__file__).resolve().parents[1]/'tools'
sys.path.insert(0,str(TOOLS))
from build_synthetic_bundle import build


@pytest.fixture
def bundle(tmp_path):
    root=tmp_path/'neutral'
    doc=build(root)
    return root,doc


@pytest.fixture
def make_fact_bundle(tmp_path):
    import hashlib
    import pyarrow.parquet as pq
    from bundle_support import absent,clean_table,descriptor,manifest,write_manifest
    count=0
    def make(tables,units=None,metric_kind='unknown',metric_long=False,row_group_size=None):
        nonlocal count
        root=tmp_path/('facts-neutral-'+str(count));count+=1;root.mkdir();(root/'data').mkdir()
        sources=[]
        for source in ['metrics','logs','traces','kubernetes']:
            if source not in tables:sources.append(absent(source));continue
            table=clean_table(tables[source]);path=root/'data'/('src-'+hashlib.sha256((source+str(count)).encode()).hexdigest()[:12]+'.parquet')
            pq.write_table(table,path,row_group_size=row_group_size)
            mapping=({'timestamp':'time','entity':'entity','signal':'signal','value':'value'} if metric_long else {'timestamp':'time'}) if source=='metrics' else (
                {'timestamp':'timestamp','entity':'container_name','message':'message'} if source=='logs' else
                {'timestamp':'startTime','entity':'serviceName','trace_id':'traceID','span_id':'spanID','parent_span_id':'parentSpanID','operation':'operationName','duration':'duration','status':'statusCode'})
            adapter=('metrics_long_v1' if metric_long else 'metrics_wide_v1') if source=='metrics' else source+'_table_v1'
            s=descriptor(source,table,path,mapping,'s',adapter)
            if source=='metrics':s['semantics']['metric_kind']=metric_kind
            for u in s['units']:
                override=(units or {}).get(u['field'])
                if override:u.update(unit=override,status='documented')
            sources.append(s)
        doc=manifest(sources);write_manifest(root,doc)
        return root,doc
    return make
