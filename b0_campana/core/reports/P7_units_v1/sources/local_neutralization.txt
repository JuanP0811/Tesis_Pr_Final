"""Publication utilities OUTSIDE the runtime. No incident knowledge here."""
from pathlib import Path
import hashlib
import json
import secrets
import uuid

import pyarrow as pa
import pyarrow.parquet as pq


def digest(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as f:
        for b in iter(lambda:f.read(1024*1024),b''): h.update(b)
    return h.hexdigest()


def clean_table(table):
    # Preserve arrays, names, types and nullability. Remove schema/field metadata only.
    schema = pa.schema([pa.field(f.name, f.type, nullable=f.nullable) for f in table.schema])
    return pa.Table.from_arrays(list(table.columns), schema=schema)


def absent(source, status='unknown'):
    reasons={'unknown':'NOT_VERIFIED','not_collected':'NOT_COLLECTED','unavailable':'MISSING_CAPTURE'}
    if status not in reasons:
        raise ValueError('Absent source requires an absent availability state')
    return dict(source=source, alias='src-'+secrets.token_hex(6), format=None, relative_path=None,
                sha256=None, adapter_id=None, availability=dict(status=status, reason_code=reasons[status]),
                schema_columns=[], column_map={}, timestamp=None, units=[], semantics={})


def descriptor(source, table, path, mapping, timestamp_unit, adapter):
    from rca_b0.ingestion import logical_type
    reverse = {v:k for k,v in mapping.items()}
    rows = []
    for f in table.schema:
        role = reverse.get(f.name, 'measurement' if source=='metrics' else 'auxiliary')
        rows.append(dict(name=f.name, logical_type=logical_type(f.type), nullable=f.nullable, role=role))
    units=[]
    for f in table.schema:
        if pa.types.is_integer(f.type) or pa.types.is_floating(f.type):
            unit=timestamp_unit if f.name==mapping['timestamp'] else 'unknown'
            units.append(dict(field=f.name,unit=unit,status='documented' if unit!='unknown' else 'unknown',native_identity='field-'+f.name))
    return dict(source=source,alias=path.stem,format='parquet',relative_path='data/'+path.name,
                sha256=digest(path),adapter_id=adapter,availability=dict(status='available',reason_code='CAPTURED'),
                schema_columns=rows,column_map=mapping,
                timestamp=dict(column=mapping['timestamp'],encoding='unix_integer',unit=timestamp_unit,timezone='UTC'),
                units=units,semantics=dict(instrumentation_profile='tabular-v1',**({'metric_kind':'unknown'} if source=='metrics' else {})))


def manifest(sources, start=0, split=720, end=1440):
    return dict(contract_version='0.1.0',mode='offline',run_id='run-'+str(uuid.uuid4()),
                case_id='case-'+str(10_000_000+secrets.randbelow(90_000_000)),
                dataset_alias='dataset-'+secrets.token_hex(6),system_entity=dict(type='cluster',name='system-'+secrets.token_hex(6)),
                observation_windows=dict(reference=dict(start=start,end_exclusive=split),analysis=dict(start=split,end_exclusive=end)),
                sources=sources,read_capabilities=dict(listed_files_only=True,network=False,discovery=False,plugins=False),
                technical_limits=dict(max_input_bytes=134217728,max_rows_per_source=1000000,max_context_records=20,max_wall_seconds=600))


def write_manifest(root, doc):
    from rca_b0.contracts import validate_manifest
    validate_manifest(doc)
    with (Path(root)/'run_manifest.json').open('x',encoding='utf-8') as f:
        json.dump(doc,f,ensure_ascii=False,indent=2,allow_nan=False)


def write_source(root, source, table, mapping, unit, adapter):
    root=Path(root); (root/'data').mkdir(exist_ok=True)
    path=root/'data'/('src-'+secrets.token_hex(6)+'.parquet')
    neutral=clean_table(table)
    pq.write_table(neutral,path,store_schema=True)
    restored=pq.read_table(path)
    if not table.equals(restored,check_metadata=False) or not neutral.equals(restored,check_metadata=True):
        raise ValueError('Fidelity verification failed; do not publish')
    return descriptor(source,restored,path,mapping,unit,adapter)
