import ast
import copy
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import pyarrow as pa
import pytest

from rca_b0.errors import BundleError
from rca_b0.extraction import extract_bundle,write_extraction
from rca_b0.models import ExtractionConfig


def test_factual_determinism_across_batches_and_row_groups(make_fact_bundle):
    t=pa.table({'time':pa.array([720,0,719,1440],type=pa.int64()),'service-a_load':[1.,0.,None,99.]})
    root,_=make_fact_bundle({'metrics':t},row_group_size=1)
    a,aa=extract_bundle(root,config=ExtractionConfig(batch_rows=1))
    b,bb=extract_bundle(root,config=ExtractionConfig(batch_rows=4))
    assert a==b and aa['analytical_sha256']==bb['analytical_sha256']
    reading=next(x for x in aa['sources'] if x['source']=='metrics')['reading']
    assert reading['row_groups']==4 and reading['batches']>=4 and reading['largest_batch_rows']==1
    assert reading['full_materialization'] is True
    assert aa['memory']['peak_working_set_bytes'] is None or aa['memory']['peak_working_set_bytes']>0


@pytest.mark.parametrize('config,code',[(ExtractionConfig(batch_rows=0),'BATCH_SIZE'),
    (ExtractionConfig(batch_rows=65537),'BATCH_SIZE'),(ExtractionConfig(max_decoded_bytes=1),'DECODED_TABLE_LIMIT'),
    (ExtractionConfig(context_records=True),'EXTRACTION_CONFIG_TYPE')])
def test_memory_pagination_and_config_limits(bundle,config,code):
    root,_=bundle
    with pytest.raises(BundleError,match=code):extract_bundle(root,config=config)


def test_absence_legitimate_versus_hash_invalid(bundle):
    root,doc=bundle
    _,audit=extract_bundle(root)
    assert next(x for x in audit['sources'] if x['source']=='logs')['rows_examined'] is None
    with (root/doc['sources'][0]['relative_path']).open('ab') as f:f.write(b'changed')
    with pytest.raises(BundleError,match='HASH_MISMATCH'):extract_bundle(root)


def test_output_new_only_and_no_input_overlap(bundle,tmp_path):
    root,_=bundle;facts,audit=extract_bundle(root)
    with pytest.raises(BundleError,match='OUTPUT_OVERLAPS_INPUT'):write_extraction(root/'forbidden',root,facts,audit)
    out=tmp_path/'output';r=write_extraction(out,root,facts,audit)
    assert r['status']=='EXTRACTED'
    assert {p.name for p in out.iterdir()}=={'facts.json','extraction_audit.json'}
    with pytest.raises(BundleError,match='OUTPUT_ALREADY_EXISTS'):write_extraction(out,root,facts,audit)


def test_cli_inspect_compatible_extract_only_facts(bundle,tmp_path):
    root,_=bundle
    p=subprocess.run([sys.executable,'-I','-m','rca_b0','extract','--input-root',str(root),'--output-root',str(tmp_path/'out')],capture_output=True,text=True)
    assert p.returncode==0,p.stderr
    assert json.loads(p.stdout)['diagnosis_performed'] is False
    data=json.loads((tmp_path/'out/facts.json').read_text(encoding='utf-8'))
    forbidden={'fault_family','egt_label','requirement_ids','ranking','root_cause_service','anomaly_score'}
    def no_forbidden(obj):
        if isinstance(obj,dict):return not (forbidden&set(obj)) and all(no_forbidden(v) for v in obj.values())
        if isinstance(obj,list):return all(no_forbidden(v) for v in obj)
        return True
    assert no_forbidden(data)
    p=subprocess.run([sys.executable,'-I','-m','rca_b0','inspect','--input-root',str(root)],capture_output=True,text=True)
    assert p.returncode==0 and json.loads(p.stdout)['status']=='INSPECTED'


def test_new_production_controls_have_no_assert():
    import rca_b0
    base=Path(rca_b0.__file__).parent
    for name in ['extraction.py','models.py','metrics.py','logs.py','traces.py','statistics.py','adapters/tabular_offline.py']:
        assert not any(isinstance(n,ast.Assert) for n in ast.walk(ast.parse((base/name).read_text(encoding='utf-8'))))


def test_memory_errors_are_not_hidden_as_invalid_parquet(bundle,monkeypatch):
    import rca_b0.ingestion as module
    root,_=bundle
    def unavailable(*a,**k):raise MemoryError('synthetic controlled memory fault')
    monkeypatch.setattr(module,'reject_revealing_values',unavailable)
    with pytest.raises(MemoryError):extract_bundle(root)


def test_cli_reports_memory_failure_without_publishing(bundle,tmp_path,monkeypatch,capsys):
    import rca_b0.extraction as module
    from rca_b0.cli import main
    root,_=bundle
    def unavailable(*a,**k):raise MemoryError('synthetic controlled memory fault')
    monkeypatch.setattr(module,'extract_bundle',unavailable)
    assert main(['extract','--input-root',str(root),'--output-root',str(tmp_path/'out')])==3
    assert json.loads(capsys.readouterr().err)['code']=='EXTRACTION_MEMORY_ERROR'
    assert not (tmp_path/'out').exists()
