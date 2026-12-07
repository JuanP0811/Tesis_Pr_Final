"""I3 synthetic-only library/CLI publication, replay and evidence roles."""
from dataclasses import asdict
import copy
import hashlib
import json
from pathlib import Path
import subprocess
import sys

import pyarrow as pa
import pytest

from rca_b0.errors import BundleError
from rca_b0.final_contracts import encode
from rca_b0.models import ExtractionConfig
from rca_b0.v2.contracts import SCHEMA, validate_schema
from rca_b0.v2.launcher import run_pipeline_v2
from rca_b0.v2.models import DetectorPolicy, ReadLimits
from rca_b0.v2.pipeline import validate_pipeline_v2
from rca_b0.v2.publishing import verify_published_v2
from rca_b0.v2.ranking_models import RankingPolicyV2
from rca_b0.v2.units import UnitsContext
from test_v2_i1 import OFFSETS


def configuration(mode='metrics'):
    return dict(version='2.0.0-i3',mode=mode,purpose='synthetic_only',approval_status='fixture_defined',
        extraction=asdict(ExtractionConfig()),detector=DetectorPolicy().to_dict(),ranking=RankingPolicyV2().to_dict(),
        read_limits=asdict(ReadLimits()),export=dict(max_evidences=100,max_artifact_bytes=1048576,
            max_output_bytes=8000000,max_wall_seconds=120,budget_failure_policy='abort_without_changing_decision'),identity_bindings=[])


def write_configuration(root, input_root, config):
    root.mkdir()
    reports = Path(__file__).resolve().parents[1]/'reports'
    payloads = {'execution.json':encode(config),
        'units_registry.v1.json':(reports/'P7_units_v1/units_registry.v1.json').read_bytes(),
        'operational_units.v2.json':(reports/'P7_units_v2/operational_units.v2.json').read_bytes()}
    for n,b in payloads.items():
        (root/n).write_bytes(b)
    index = dict(version='2.0.0-i3',mode=config['mode'],purpose='synthetic_only',input_origin='synthetic',
        manifest_sha256=hashlib.sha256((input_root/'run_manifest.json').read_bytes()).hexdigest(),
        files={n:hashlib.sha256(b).hexdigest() for n,b in payloads.items()})
    (root/'configuration_manifest.json').write_bytes(encode(index))
    return index


def load_output(root):
    manifest = verify_published_v2(root)
    return {n[:-5]:json.loads((root/n).read_bytes()) for n in manifest['files']}


@pytest.fixture
def scenario(make_fact_bundle,tmp_path):
    def build(states=None, *, top_k=3, duplicates=1, max_evidences=100):
        states = {'a':(10,40),'b':(10,30),'c':(10,20)} if states is None else states
        tables = {}
        if states:
            times = [t for t in OFFSETS+[720+t for t in OFFSETS] for _ in range(duplicates)]
            tables['metrics'] = pa.table({'time':pa.array(times,type=pa.int64()),
                **{n+'_load':pa.array([v for v in [pre]*9+[post]*9 for _ in range(duplicates)],type=pa.float64())
                   for n,(pre,post) in states.items()}})
        source,_ = make_fact_bundle(tables,metric_kind='gauge')
        config = configuration()
        config['ranking']['top_k']=top_k
        config['export']['max_evidences']=max_evidences
        settings = tmp_path/('config-'+source.name)
        write_configuration(settings,source,config)
        return source,settings,tmp_path/('output-'+source.name),config
    return build


@pytest.mark.parametrize('states,k,selected,count',[
    ({'a':(10,40),'b':(10,30),'c':(10,20)},3,'a',3),
    ({'a':(10,40),'b':(10,40)},1,None,2),
    ({'a':(10,40),'b':(10,30),'c':(10,20),'d':(10,20)},3,'a',4),
    ({'a':(10,10)},3,None,0), ({},3,None,0)])
def test_cli_complete_metrics_flow(scenario,states,k,selected,count):
    source,settings,out,_ = scenario(states,top_k=k)
    p = subprocess.run([sys.executable,'-B','-m','rca_b0.v2','run','--input-root',str(source),
        '--configuration-root',str(settings),'--output-root',str(out),'--synthetic-only'],capture_output=True,text=True)
    assert p.returncode==0,p.stderr
    receipt=json.loads(p.stdout)
    objects=load_output(out)
    a=objects['ranking_decision_v2']['analytical']
    assert a['presentation']['returned_count']==count
    assert (a['selected_service']['raw_names'][0] if a['selected_service'] else None)==selected
    assert objects['diagnosis_v2']['analytical']['selected_service']==a['selected_service']
    assert receipt['wall_seconds_end_to_end']>=objects['run_report_v2']['resources']['wall_seconds_precommit']
    assert len(objects)==10
    for name in objects:
        if name not in ('facts','extraction_audit'):
            validate_schema(name+'.json',objects[name])


def test_roles_all_candidates_and_external_evaluation_metadata(scenario):
    source,settings,out,_=scenario()
    run_pipeline_v2(source,settings,out,synthetic_only=True)
    doc=load_output(out)
    audit=doc['evidence_audit_v2']
    assert audit['required_ranked_refs']==audit['represented_ranked_refs']
    assert len(audit['bindings'])==3
    assert all('score_support' in b['roles'] and 'open_alternative' in b['roles'] for b in audit['bindings'])
    assert all(b['locator']['field'] and b['locator']['source_sha256'] and b['locator']['recipe'] for b in audit['bindings'])
    assert all('anomaly' not in e for e in doc['evidence_package']['evidences'])
    assert audit['external_evaluation_status']=='not_performed'
    assert {e['interpretation']['diagnostic_function'][0] for e in doc['evidence_package']['evidences']}=={'context'}


def test_context_not_promoted_to_positive_cause(scenario):
    source,settings,out,_=scenario({'a':(10,40),'b':(10,10)})
    run_pipeline_v2(source,settings,out,synthetic_only=True)
    bindings=load_output(out)['evidence_audit_v2']['bindings']
    assert sum('score_support' in b['roles'] for b in bindings)==1
    assert any(b['roles']==['context'] for b in bindings)


def test_replay_and_altered_refs(scenario):
    source,settings,out,config=scenario()
    run_pipeline_v2(source,settings,out,synthetic_only=True)
    objects=load_output(out)
    units=UnitsContext.from_bytes((settings/'units_registry.v1.json').read_bytes(),(settings/'operational_units.v2.json').read_bytes())
    validate_pipeline_v2(objects,(source/'run_manifest.json').read_bytes(),config,units)
    changed=copy.deepcopy(objects)
    changed['evidence_audit_v2']['bindings'][0]['represented_refs'].append('fabricated-ref')
    with pytest.raises(BundleError,match='V2_PIPELINE_REPLAY'):
        validate_pipeline_v2(changed,(source/'run_manifest.json').read_bytes(),config,units)


def test_hash_mismatch_and_existing_destination(scenario):
    source,settings,out,_=scenario()
    run_pipeline_v2(source,settings,out,synthetic_only=True)
    with pytest.raises(BundleError,match='OUTPUT_ALREADY_EXISTS'):
        run_pipeline_v2(source,settings,out,synthetic_only=True)
    (settings/'execution.json').write_bytes(b'{}')
    with pytest.raises(BundleError,match='ARTIFACT_HASH_MISMATCH'):
        run_pipeline_v2(source,settings,out.parent/'wronghash',synthetic_only=True)


def test_budget_insufficient_does_not_truncate_competitors(scenario):
    source,settings,out,_=scenario(max_evidences=2)
    with pytest.raises(BundleError,match='EXPORT_PREMISES_INCOMPLETE_V2'):
        run_pipeline_v2(source,settings,out,synthetic_only=True)
    assert not out.exists()


def test_duplicate_observations_and_repeat_determinism(scenario):
    source,settings,out,_=scenario({'a':(10,40)},duplicates=1000)
    first=run_pipeline_v2(source,settings,out,synthetic_only=True)
    second=run_pipeline_v2(source,settings,out.parent/'replay',synthetic_only=True)
    assert first['analytical_sha256']==second['analytical_sha256']
    assert load_output(out)['ranking_decision_v2']['analytical']['ranked_candidates'][0]['heuristic_score']==30


def test_schema_and_replay_are_different_checks(scenario):
    source,settings,out,_=scenario()
    run_pipeline_v2(source,settings,out,synthetic_only=True)
    doc=load_output(out)['ranking_decision_v2']
    bad=copy.deepcopy(doc)
    bad['analytical']['ranked_candidates'][0]['heuristic_score']=37
    with pytest.raises(BundleError,match='V2_SCHEMA_INVALID'):
        validate_schema('ranking_decision_v2.json',bad)
    assert len(SCHEMA['$defs'])>=7


def test_cli_requires_synthetic_and_cancellation_no_publication(scenario):
    source,settings,out,_=scenario()
    with pytest.raises(BundleError,match='V2_SYNTHETIC_ONLY_REQUIRED'):
        run_pipeline_v2(source,settings,out,synthetic_only=False)
    with pytest.raises(BundleError,match='V2_CANCELLED'):
        run_pipeline_v2(source,settings,out,synthetic_only=True,cancelled=lambda:True)
    assert not out.exists()
