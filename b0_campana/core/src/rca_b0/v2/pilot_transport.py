"""I5-A explicit approved-case transport; no discovery, labels or evaluator input."""
from dataclasses import dataclass
import hashlib
import io
import json
import os
from pathlib import Path
import re
import time
import uuid

import pyarrow as pa
import pyarrow.parquet as pq

from ..access import check_chain
from ..contracts import reject_private_metadata, validate_manifest
from ..errors import BundleError
from ..ingestion import logical_type, reject_revealing_values
from ..models import canonical
from ..publishing import safe_read
from ..rule_models import require

VERSION='2.0.0-i5a'
CASE_ID = r'case-(?:[0-9]{4,8}|dev[0-9]{4})'


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def read_json(raw, maximum=268435456):
    require(type(raw) is bytes and len(raw)<=maximum,'PILOT_JSON_LIMIT')
    def pairs(items):
        result={}
        for k,v in items:
            require(k not in result,'PILOT_DUPLICATE_JSON_KEY')
            result[k]=v
        return result
    def nonfinite(value):
        raise BundleError('PILOT_NONFINITE_JSON')
    return json.loads(raw.decode('utf-8'),object_pairs_hook=pairs,parse_constant=nonfinite)


@dataclass(frozen=True)
class PilotPermit:
    document_json: str

    @classmethod
    def from_document(cls, doc):
        legacy={'version','case_id','approved_root','manifest_file',
            'manifest_sha256','sources','excluded_from_reserved','authorization_basis','timestamp_units','limits','data_kind'}
        require(type(doc) is dict,'PILOT_PERMIT')
        purpose=doc.get('purpose','development_integration')
        require(type(purpose) is str and purpose in ('development_integration','campaign_evaluation'),'PILOT_PERMIT')
        expected=legacy if 'purpose' not in doc else legacy|{'purpose'}
        if purpose=='campaign_evaluation':expected=expected|{'campaign_scope'}
        require(set(doc)==expected,'PILOT_PERMIT')
        if purpose=='campaign_evaluation':
            scope=doc['campaign_scope']
            require(type(scope) is list and 1<=len(scope)<=64 and
                all(type(case) is str and re.fullmatch(CASE_ID,case) for case in scope) and
                len(set(scope))==len(scope) and doc['case_id'] in scope,'PILOT_PERMIT')
            require(type(doc['authorization_basis']) is str and bool(doc['authorization_basis'].strip()),'PILOT_AUTHORIZATION')
        require(doc['version']==VERSION and re.fullmatch(CASE_ID,doc['case_id']) and
            doc['excluded_from_reserved'] is (purpose!='campaign_evaluation') and bool(doc['authorization_basis']),'PILOT_AUTHORIZATION')
        require(doc['data_kind'] in ('historical','synthetic_structure'),'PILOT_DATA_KIND')
        require(doc['manifest_file']==doc['case_id']+'_experiment_manifest.json','PILOT_MANIFEST_NAME')
        root=Path(doc['approved_root'])
        require(root.is_absolute() and '..' not in root.parts and not root.anchor.startswith('\\\\'),'PILOT_ROOT')
        require(set(doc['sources'])<= {'metrics','logs','traces'} and bool(doc['sources']),'PILOT_SOURCE_SET')
        require(set(doc['timestamp_units'])==set(doc['sources']) and all(u in ('s','ms','us','ns') for u in doc['timestamp_units'].values()),'PILOT_CLOCK_PROFILE')
        hashes=[doc['manifest_sha256']]
        for source,record in doc['sources'].items():
            require(set(record)=={'file','sha256'} and record['file']==doc['case_id']+'_'+source+'.parquet','PILOT_SOURCE_NAME')
            hashes.append(record['sha256'])
        require(all(type(h) is str and re.fullmatch(r'[a-f0-9]{64}',h) for h in hashes),'PILOT_HASH')
        require(set(doc['limits'])=={'max_input_bytes','max_rows_per_source','max_decoded_bytes','max_artifact_bytes','max_output_bytes','max_wall_seconds'} and
            all(type(v) is int and v>0 for v in doc['limits'].values()),'PILOT_LIMITS')
        require(doc['limits']['max_rows_per_source']<=1000000 and doc['limits']['max_decoded_bytes']<=536870912 and
            doc['limits']['max_wall_seconds']<=900,'PILOT_LIMITS')
        return cls(canonical(doc))

    @property
    def document(self):
        return json.loads(self.document_json)


def project_manifest(permit):
    p=permit.document; root=Path(p['approved_root'])
    check_chain(root)
    raw=safe_read(root/p['manifest_file'],1048576,p['manifest_sha256'])
    original=read_json(raw,1048576)
    require(original.get('case_id')==p['case_id'] and original.get('manifest_version')=='0.1.0','PILOT_MANIFEST_ID')
    require(original['sources']=={s:r['file'] for s,r in p['sources'].items()},'PILOT_MANIFEST_SOURCES')
    temporal=original['temporal_policy']
    require(temporal['interval_convention']=='[start,end)','PILOT_INTERVAL')
    windows={k:dict(start=temporal[k]['start'],end_exclusive=temporal[k]['end']) for k in ('reference','analysis')}
    require(all(type(v) is int for w in windows.values() for v in w.values()) and
            all(60<=w['end_exclusive']-w['start']<=3600 for w in windows.values()) and
            windows['reference']['end_exclusive']==windows['analysis']['start'],'PILOT_WINDOWS')
    # Deliberate projection: task, anchor and evaluation_methods never reach the engine.
    return windows


def _descriptor(source,table,alias,content_sha,clock):
    maps={'metrics':{'timestamp':'time'},'logs':{'timestamp':'timestamp','entity':'container_name','message':'message'},
        'traces':{'timestamp':'startTime','entity':'serviceName','trace_id':'traceID','span_id':'spanID',
                  'parent_span_id':'parentSpanID','operation':'operationName','duration':'duration','status':'statusCode'}}
    mapping=maps[source]; reverse={v:k for k,v in mapping.items()}
    require(set(mapping.values())<=set(table.column_names),'PILOT_REQUIRED_COLUMN')
    columns=[dict(name=f.name,logical_type=logical_type(f.type),nullable=f.nullable,
        role=reverse.get(f.name,'measurement' if source=='metrics' else 'auxiliary')) for f in table.schema]
    units=[dict(field=f.name,unit=clock if f.name==mapping['timestamp'] else 'unknown',
        status='documented' if f.name==mapping['timestamp'] else 'unknown',native_identity='field-'+f.name)
        for f in table.schema if pa.types.is_integer(f.type) or pa.types.is_floating(f.type)]
    return dict(source=source,alias=alias,format='parquet',relative_path='data/'+alias+'.parquet',sha256=content_sha,
        adapter_id='metrics_wide_v1' if source=='metrics' else source+'_table_v1',availability=dict(status='available',reason_code='CAPTURED'),
        schema_columns=columns,column_map=mapping,timestamp=dict(column=mapping['timestamp'],encoding='unix_integer',unit=clock,timezone='UTC'),
        units=units,semantics=dict(instrumentation_profile='tabular-v1',**({'metric_kind':'unknown'} if source=='metrics' else {})))


def prepare_snapshot(permit, destination, checkpoint=lambda:None):
    """Create-only metadata normalization. Values/types/null masks/row order stay intact."""
    started=time.monotonic(); p=permit.document; root=Path(p['approved_root'])
    windows=project_manifest(permit)
    out=Path(destination)
    require(not out.exists(),'PILOT_SNAPSHOT_EXISTS')
    out.mkdir();(out/'data').mkdir()
    sources=[];receipt=[];remaining=p['limits']['max_input_bytes']
    for source in ('metrics','logs','traces','kubernetes'):
        checkpoint()
        if source not in p['sources']:
            sources.append(dict(source=source,alias='src-'+sha(source.encode())[:12],format=None,relative_path=None,sha256=None,
                adapter_id=None,availability=dict(status='unknown',reason_code='NOT_VERIFIED'),schema_columns=[],column_map={},timestamp=None,units=[],semantics={}))
            continue
        entry=p['sources'][source]
        raw=safe_read(root/entry['file'],remaining,entry['sha256']);remaining-=len(raw)
        parquet=pq.ParquetFile(pa.BufferReader(raw))
        require(parquet.metadata.num_rows<=p['limits']['max_rows_per_source'],'PILOT_ROW_LIMIT')
        require(not (set(parquet.metadata.metadata or {})-{b'pandas',b'ARROW:schema'}),'PILOT_FOOTER')
        for f in parquet.schema_arrow:
            reject_private_metadata({f.name:None});logical_type(f.type)
        table=parquet.read(use_threads=False)
        require(table.nbytes<=p['limits']['max_decoded_bytes'],'PILOT_DECODED_LIMIT')
        reject_revealing_values(table)
        schema=pa.schema([pa.field(f.name,f.type,nullable=f.nullable) for f in table.schema])
        cleaned=pa.Table.from_arrays(list(table.columns),schema=schema)
        # Buffer identity proves this adapter has not cast, filled, filtered or sorted observations.
        same=all([(x.address,x.size) if x else None for x in a.buffers()]==
                 [(x.address,x.size) if x else None for x in b.buffers()]
                 for ca,cb in zip(table.columns,cleaned.columns) for a,b in zip(ca.chunks,cb.chunks))
        require(same,'PILOT_VALUES_CHANGED')
        alias='src-'+entry['sha256'][:12]
        path=out/'data'/(alias+'.parquet')
        pq.write_table(cleaned,path)
        normalized=path.read_bytes()
        sources.append(_descriptor(source,cleaned,alias,sha(normalized),p['timestamp_units'][source]))
        receipt.append(dict(source=source,original_file=entry['file'],original_sha256=entry['sha256'],
            original_bytes=len(raw),normalized_alias=alias,normalized_sha256=sha(normalized),normalized_bytes=len(normalized),
            rows=table.num_rows,columns=[dict(name=f.name,type=str(f.type),nullable=f.nullable) for f in table.schema],
            metadata_removed=[k.decode('ascii',errors='replace') for k in (table.schema.metadata or {})],
            data_buffers_unchanged=True,timestamp_representation=p['timestamp_units'][source],
            timestamp_authority='existing_operational_registry_not_new_physical_confirmation'))
        del table,cleaned,parquet,raw,normalized
        checkpoint()
    internal_case_id='case-'+str(10000000+int(p['manifest_sha256'][:12],16)%90000000)
    manifest=dict(contract_version='0.1.0',mode='offline',run_id='run-'+str(uuid.UUID(hex=p['manifest_sha256'][:32],version=4)),
        case_id=internal_case_id,dataset_alias='dataset-'+p['manifest_sha256'][:12],system_entity=dict(type='cluster',name='system-'+p['manifest_sha256'][:12]),
        observation_windows=windows,sources=sources,read_capabilities=dict(listed_files_only=True,network=False,discovery=False,plugins=False),
        technical_limits=dict(max_input_bytes=min(134217728,p['limits']['max_input_bytes']),max_rows_per_source=p['limits']['max_rows_per_source'],
            max_context_records=20,max_wall_seconds=min(600,p['limits']['max_wall_seconds'])))
    validate_manifest(manifest)
    (out/'run_manifest.json').write_bytes((canonical(manifest)+'\n').encode())
    return dict(version=VERSION,case_id=p['case_id'],original_manifest_sha256=p['manifest_sha256'],
        normalized_case_id=internal_case_id,identifier_recipe='opaque_manifest_hash_transport_only_not_causal_mapping',
        snapshot_manifest_sha256=sha((out/'run_manifest.json').read_bytes()),sources=receipt,
        windows=windows,excluded_manifest_fields=['task','evaluation_methods','temporal_policy.anchor_time_unix_seconds'],
        wall_seconds=time.monotonic()-started)
