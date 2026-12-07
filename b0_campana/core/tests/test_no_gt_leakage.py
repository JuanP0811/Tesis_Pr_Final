from pathlib import Path
import hashlib
import json
import subprocess
import sys

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from rca_b0.contracts import validate_manifest
from rca_b0.errors import BundleError
from rca_b0.ingestion import inspect_bundle
from bundle_support import clean_table


def update_file(root,doc,table):
    path=root/doc['sources'][0]['relative_path'];pq.write_table(table,path)
    doc['sources'][0]['sha256']=hashlib.sha256(path.read_bytes()).hexdigest()
    (root/'run_manifest.json').write_text(json.dumps(doc),encoding='utf-8')


def test_revealing_name_in_manifest(bundle):
    _,doc=bundle;doc['sources'][0]['relative_path']='data/re2ob_service_failure_9_metrics.parquet'
    with pytest.raises(BundleError):validate_manifest(doc)


def test_nested_metadata_rejected(bundle):
    _,doc=bundle;doc['sources'][0]['semantics']['target_service']='service-a'
    with pytest.raises(BundleError):validate_manifest(doc)


def test_schema_private_column_rejected(bundle):
    _,doc=bundle;doc['sources'][0]['schema_columns'][1]['name']='root_cause_service'
    with pytest.raises(BundleError):validate_manifest(doc)


def test_footer_reveals_annotation(bundle):
    root,doc=bundle;t=pq.read_table(root/doc['sources'][0]['relative_path'])
    update_file(root,doc,t.replace_schema_metadata({b'private_annotation':b'artificial response'}))
    with pytest.raises(BundleError,match='UNEXPECTED_FOOTER'):inspect_bundle(root)


def test_embedded_arrow_schema_metadata_rejected(bundle):
    root,doc=bundle;t=pq.read_table(root/doc['sources'][0]['relative_path'])
    fields=[pa.field(f.name,f.type,nullable=f.nullable,metadata={b'annotation':b'artificial'}) for f in t.schema]
    update_file(root,doc,pa.Table.from_arrays(list(t.columns),schema=pa.schema(fields)))
    with pytest.raises(BundleError):inspect_bundle(root)


@pytest.mark.parametrize('marker',['re2ob_service_failure_9','evaluator_private','ground_truth','"fault": "fiction"'])
def test_revealing_payload_rejected(bundle,marker):
    root,doc=bundle;t=pq.read_table(root/doc['sources'][0]['relative_path'])
    t=t.set_column(1,t.schema.field(1),pa.array([marker]*len(t),type=pa.string()))
    update_file(root,doc,clean_table(t))
    with pytest.raises(BundleError,match='REVEALING_PAYLOAD'):inspect_bundle(root)


def test_unexpected_column_rejected(bundle):
    root,doc=bundle;t=pq.read_table(root/doc['sources'][0]['relative_path'])
    update_file(root,doc,clean_table(t.append_column('extra',pa.array([1]*len(t),type=pa.int64()))))
    with pytest.raises(BundleError,match='PARQUET_SCHEMA_MISMATCH'):inspect_bundle(root)


def test_cli_is_inspect_only_and_redacts_errors(bundle):
    root,doc=bundle
    p=subprocess.run([sys.executable,'-I','-m','rca_b0','inspect','--input-root',str(root)],capture_output=True,text=True)
    assert p.returncode==0,p.stderr
    r=json.loads(p.stdout)
    assert not r['diagnosis_performed'] and 'ranking' not in r and 'fault_family' not in r
    (root/doc['sources'][0]['relative_path']).write_bytes(b'altered')
    p=subprocess.run([sys.executable,'-I','-m','rca_b0','inspect','--input-root',str(root)],capture_output=True,text=True)
    assert p.returncode==2 and p.stdout==''
    assert str(root) not in p.stderr
    assert json.loads(p.stderr)['code']=='HASH_MISMATCH'


def test_runtime_has_no_later_stage_modules_or_controller_imports():
    import ast
    import rca_b0
    source=Path(rca_b0.__file__).parent
    # Hito 3 permits final serializers/launcher; the evaluator/controller remain external.
    assert not any((source/name).exists() for name in ['evaluator_private.py','experiment_controller.py'])
    for p in source.glob('*.py'):
        for node in ast.walk(ast.parse(p.read_text(encoding='utf-8'))):
            if isinstance(node,ast.ImportFrom):
                assert not (node.module or '').startswith(('experiment_controller','evaluator_private'))


def test_venv_account_is_not_an_os_sandbox(tmp_path):
    # Artificial sentinel only; NEVER probe real private directories.
    outside=tmp_path/'outside_bundle';outside.mkdir()
    sentinel=outside/'artificial_sentinel.txt';sentinel.write_text('synthetic-readable',encoding='utf-8')
    p=subprocess.run([sys.executable,'-I','-c',
        'from pathlib import Path; import sys; print(Path(sys.argv[1]).read_text(encoding="utf-8"))',str(sentinel)],
        capture_output=True,text=True)
    assert p.returncode==0 and 'synthetic-readable' in p.stdout
    # This PASS establishes a residual capability, NOT OS isolation.
