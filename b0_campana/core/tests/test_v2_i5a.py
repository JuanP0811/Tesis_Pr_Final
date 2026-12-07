"""Compatibility fixtures reproduce neutral structure only, never historical values."""
import copy
import hashlib
import json
from pathlib import Path
import subprocess
import sys

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from rca_b0.errors import BundleError
from rca_b0.v2.pilot_cli import run_pilot, verify_pilot_publication
from rca_b0.v2.pilot_transport import PilotPermit, VERSION, prepare_snapshot, project_manifest
from test_v2_i1 import OFFSETS, run_i1, units


@pytest.fixture
def historical_shape(tmp_path):
    def make(*,sources=('metrics','logs','traces'),missing_ids=False,extra_metric_null=False):
        case='case-7001';root=tmp_path/('input-'+str(len(list(tmp_path.iterdir()))));root.mkdir()
        start=1700000000
        times=[start+t for t in OFFSETS]+[start+720+t for t in OFFSETS]
        tables={}
        if 'metrics' in sources:
            tables['metrics']=pa.table({'time':pa.array(times,type=pa.int64()),'a_cpu':pa.array([10.]*9+[40.]*9,type=pa.float64()),
                'a_mem':pa.array([None]*18 if extra_metric_null else [5.]*18,type=pa.float64())})
        if 'logs' in sources:
            tables['logs']=pa.table({'timestamp':pa.array(times,type=pa.int64()),'container_name':pa.array(['a']*18,type=pa.large_string()),
                'message':pa.array(['artificial baseline']*9+['artificial timeout']*9,type=pa.large_string())})
        if 'traces' in sources:
            tables['traces']=pa.table({'time':pa.array(['00:00']*18,type=pa.large_string()),
                'traceID':pa.array(['trace-'+str(i) for i in range(18)],type=pa.large_string()),
                'spanID':pa.array([None]*18 if missing_ids else ['span-'+str(i) for i in range(18)],type=pa.large_string()),
                'serviceName':pa.array(['a']*18,type=pa.large_string()),'methodName':pa.array(['Method']*18,type=pa.large_string()),
                'operationName':pa.array(['Call']*18,type=pa.large_string()),'parentSpanID':pa.array([None]*18,type=pa.large_string()),
                'startTimeMillis':pa.array([t*1000 for t in times],type=pa.int64()),
                'startTime':pa.array([t*1000000 for t in times],type=pa.int64()),
                'duration':pa.array([10]*9+[30]*9,type=pa.int64()),'statusCode':pa.array([0]*18,type=pa.int64())})
        records={}
        for name,table in tables.items():
            file=case+'_'+name+'.parquet'
            # Metadata shape, not a copied historical pandas payload.
            pq.write_table(table.replace_schema_metadata({b'pandas':b'{"fixture":"schema-only"}'}),root/file)
            records[name]=dict(file=file,sha256=hashlib.sha256((root/file).read_bytes()).hexdigest())
        manifest=dict(case_id=case,manifest_version='0.1.0',task='artificial controller-only instruction',
            sources={s:r['file'] for s,r in records.items()},temporal_policy=dict(strategy='artificial',
                anchor_time_unix_seconds=start+720,reference=dict(start=start,end=start+720),analysis=dict(start=start+720,end=start+1440),
                interval_convention='[start,end)'),evaluation_methods=['not_forwarded'])
        file=case+'_experiment_manifest.json';(root/file).write_text(json.dumps(manifest),encoding='utf-8')
        permit=dict(version=VERSION,case_id=case,approved_root=str(root.absolute()),manifest_file=file,
            manifest_sha256=hashlib.sha256((root/file).read_bytes()).hexdigest(),sources=records,
            excluded_from_reserved=True,authorization_basis='Artificial compatibility test; no historical incident',data_kind='synthetic_structure',
            timestamp_units={s:('us' if s=='traces' else 's') for s in sources},
            limits=dict(max_input_bytes=134217728,max_rows_per_source=1000000,max_decoded_bytes=536870912,
                max_artifact_bytes=16777216,max_output_bytes=67108864,max_wall_seconds=120))
        return root,PilotPermit.from_document(permit),tables
    return make


def unit_bytes():
    root=Path(__file__).resolve().parents[1]/'reports'
    return ((root/'P7_units_v1/units_registry.v1.json').read_bytes(),(root/'P7_units_v2/operational_units.v2.json').read_bytes())


def test_project_only_neutral_windows_no_controller_hints(historical_shape):
    _,permit,_=historical_shape()
    projected=project_manifest(permit)
    assert set(projected)=={'reference','analysis'}
    assert projected['analysis']['end_exclusive']-projected['analysis']['start']==720
    assert 'anchor' not in json.dumps(projected) and 'evaluation_methods' not in json.dumps(projected)


def test_pandas_metadata_only_removed_values_and_types_preserved(historical_shape,tmp_path):
    root,permit,tables=historical_shape(extra_metric_null=True)
    receipt=prepare_snapshot(permit,tmp_path/'snapshot')
    for r in receipt['sources']:
        actual=pq.read_table(tmp_path/'snapshot/data'/(r['normalized_alias']+'.parquet'))
        assert actual.schema.metadata is None
        assert actual.equals(tables[r['source']],check_metadata=False)
        assert r['data_buffers_unchanged'] is True
    descriptor=json.loads((tmp_path/'snapshot/run_manifest.json').read_bytes())
    trace=next(s for s in descriptor['sources'] if s['source']=='traces')
    assert trace['timestamp']['unit']=='us'
    assert next(u for u in trace['units'] if u['field']=='duration')['unit']=='unknown'
    assert next(u for u in trace['units'] if u['field']=='startTimeMillis')['unit']=='unknown'


def test_authorized_entrypoint_not_synthetic_CLI(historical_shape,tmp_path):
    _,permit,_=historical_shape()
    result=run_pilot(permit,tmp_path/'job',tmp_path/'result',*unit_bytes(),integration_pilot=True,guard=False)
    assert result['status']=='I5A_COMPATIBLE_PILOT' and result['input_origin']=='authorized_neutral_pilot'
    verify_pilot_publication(tmp_path/'result')
    doc=json.loads((tmp_path/'result/ranking_decision_v2.json').read_bytes())
    assert doc['input_origin']=='authorized_neutral_pilot' and doc['provenance']['source_data_kind']=='synthetic_structure'
    a=doc['frozen_contract_view']['analytical']
    assert a['selected_service'] is not None
    assert a['ranked_candidates'][0]['heuristic_score']==30
    assert len(a['complete_observed_entities'])==3  # raw Metrics/Logs/Traces are not fused


def test_guarded_CLI_fixture_and_sanitized_output(historical_shape,tmp_path):
    _,permit,_=historical_shape(sources=('metrics',))
    permit_path=tmp_path/'permit.json';permit_path.write_text(permit.document_json,encoding='utf-8')
    reports=Path(__file__).resolve().parents[1]/'reports'
    p=subprocess.run([sys.executable,'-B','-m','rca_b0.v2.pilot_cli','run','--permit',str(permit_path),
        '--job-root',str(tmp_path/'guarded-job'),'--output-root',str(tmp_path/'guarded-result'),
        '--units-registry',str(reports/'P7_units_v1/units_registry.v1.json'),
        '--operational-units',str(reports/'P7_units_v2/operational_units.v2.json'),'--integration-pilot'],capture_output=True,text=True)
    assert p.returncode==0,p.stderr
    assert json.loads(p.stdout)['status']=='I5A_COMPATIBLE_PILOT'


@pytest.mark.parametrize('change',[dict(excluded_from_reserved=False),dict(data_kind='unknown'),dict(manifest_file='cases.parquet')])
def test_invalid_authorization_rejected(historical_shape,change):
    _,permit,_=historical_shape()
    with pytest.raises(BundleError):PilotPermit.from_document(permit.document|change)


def test_source_hash_change_is_technical_error(historical_shape,tmp_path):
    root,permit,_=historical_shape(sources=('metrics',))
    (root/permit.document['sources']['metrics']['file']).write_bytes(b'changed fixture')
    with pytest.raises(BundleError,match='ARTIFACT_HASH_MISMATCH'):
        prepare_snapshot(permit,tmp_path/'wrong-hash')


def test_missing_ids_and_modality_degrade_without_false_roles(historical_shape,tmp_path):
    _,permit,_=historical_shape(sources=('metrics','traces'),missing_ids=True)
    run_pilot(permit,tmp_path/'job-missing',tmp_path/'result-missing',*unit_bytes(),integration_pilot=True,guard=False)
    a=json.loads((tmp_path/'result-missing/ranking_decision_v2.json').read_bytes())['frozen_contract_view']['analytical']
    assert a['selected_service'] is not None
    assert all(c['components']['F']['value'] is None and c['components']['D']['value'] is None for c in a['ranked_candidates'])


def test_budget_error_is_not_abstention(historical_shape,tmp_path):
    _,permit,_=historical_shape(sources=('metrics',))
    p=PilotPermit.from_document(permit.document|{'limits':permit.document['limits']|{'max_artifact_bytes':100}})
    with pytest.raises(BundleError,match='PILOT_ARTIFACT_LIMIT'):
        run_pilot(p,tmp_path/'job-small',tmp_path/'result-small',*unit_bytes(),integration_pilot=True,guard=False)
    assert not (tmp_path/'result-small').exists()


def test_pilot_replay_and_existing_destination(historical_shape,tmp_path):
    _,permit,_=historical_shape(sources=('metrics',))
    a=run_pilot(permit,tmp_path/'job1',tmp_path/'out1',*unit_bytes(),integration_pilot=True,guard=False)
    b=run_pilot(permit,tmp_path/'job2',tmp_path/'out2',*unit_bytes(),integration_pilot=True,guard=False)
    assert a['selected_service']==b['selected_service']
    with pytest.raises(BundleError,match='OUTPUT_ALREADY_EXISTS'):
        run_pilot(permit,tmp_path/'job3',tmp_path/'out1',*unit_bytes(),integration_pilot=True,guard=False)


def test_counter_without_recipe_remains_unassessable(run_i1):
    r=run_i1(kind='counter')
    la=next(e for e in r['result']['evaluations'] if e['family']=='R-LA')
    assert la['status']=='not_assessable' and 'KNOWN_COUNTER_NO_RECIPE' in la['reason_codes']


def test_guard_denies_other_inputs_and_network(tmp_path):
    code="from rca_b0.v2.pilot_guard import install_guard; import socket; from pathlib import Path; install_guard(read_files=[],read_roots=[],write_roots=[]); socket.socket()"
    p=subprocess.run([sys.executable,'-B','-c',code],capture_output=True,text=True)
    assert p.returncode!=0 and 'PILOT_NETWORK_OR_PROCESS_DENIED' in p.stderr
    p=subprocess.run([sys.executable,'-B','-c',"from rca_b0.v2.pilot_guard import install_guard; from pathlib import Path; install_guard(read_files=[],read_roots=[],write_roots=[]); Path('unapproved-sentinel').open('rb')"],capture_output=True,text=True)
    assert p.returncode!=0 and 'PILOT_READ_DENIED' in p.stderr


def test_approved_blind_root_is_read_only_protection_not_synthetic_input(tmp_path):
    from rca_b0.v2.pilot_cli import prepare_pilot_destination
    protected=tmp_path/'rca_blind_runs'/'case-7001'
    protected.mkdir(parents=True)
    assert prepare_pilot_destination(tmp_path/'new-result',[protected])==tmp_path/'new-result'
    with pytest.raises(BundleError):prepare_pilot_destination(protected/'output',[protected])
