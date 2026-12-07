"""Artificial I4 producers through the unchanged I3 publisher and I2 allocator."""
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
from rca_b0.models import ExtractionConfig, TraceProfile, LogProfile
from rca_b0.rule_models import digest, identifier
from rca_b0.v2.multimodal_cli import run_multimodal_v2
from rca_b0.v2.multimodal_pipeline import validate_multimodal_pipeline
from rca_b0.v2.units import UnitsContext
from test_v2_i1 import OFFSETS
from test_v2_i3 import configuration, load_output, write_configuration


def trace_table(operations=None, *, role='UNKNOWN', dependency=False, failure=False, duplicates=1):
    operations=operations or {'Call':(10,40)}
    rows=[]
    for phase,base in [('PRE',0),('POST',720)]:
        for op,(pre,post) in operations.items():
            for i,t in enumerate(OFFSETS):
                trace=phase+'-'+op+'-'+str(i)
                sides=[('CLIENT','c',100 if phase=='POST' else 10),('SERVER','p',post if phase=='POST' else pre)] if dependency else [(role,'p',post if phase=='POST' else pre)]
                for r,owner,duration in sides:
                    event=dict(startTime=base+t,serviceName=owner,traceID=trace,spanID=trace+'-'+owner,
                        parentSpanID=trace+'-c' if dependency and r=='SERVER' else None,operationName=op,duration=duration,
                        statusCode=13 if failure and phase=='POST' and r=='SERVER' else 0,role=r)
                    rows += [event.copy() for _ in range(duplicates)]
    table=pa.Table.from_pylist(rows)
    return table.set_column(table.schema.get_field_index('parentSpanID'),'parentSpanID',pa.array([r['parentSpanID'] for r in rows],type=pa.string()))


def logs_table(*, structured=False, duplicates=1):
    rows=[]
    for phase,base in [('PRE',0),('POST',720)]:
        for i,t in enumerate(OFFSETS):
            event=dict(timestamp=base+t,container_name='p',message='UNAVAILABLE timeout artificial' if phase=='POST' else 'artificial record')
            if structured:
                event.update(event_id=phase+'-'+str(i),code=13 if phase=='POST' else 0)
            rows += [event.copy() for _ in range(duplicates)]
    return pa.Table.from_pylist(rows)


def multimodal_configuration():
    doc=configuration(mode='multimodal')
    doc.update(version='2.0.0-i4',multimodal=dict(failure_contracts=[],dependency_contracts=[]))
    return doc


def failure_contract(source, manifest, raw_manifest, *, trace=True, predicates=None):
    return dict(manifest_sha256=hashlib.sha256(raw_manifest).hexdigest(),source_alias=source['alias'],
        source_sha256=source['sha256'],owner='p',operation='Call' if trace else None,protocol='grpc',
        code_column='statusCode' if trace else 'code',event_id_column=None if trace else 'event_id',
        perspective='server' if trace else 'own',owner_kind='service',purpose='business',
        success_codes=['0'],own_failure_codes=['13'],basis='Artificial producer contract: own local structured failure',
        evidence_sha256=digest({'artificial_contract':'local status coding'}),required_predicates=predicates or [])


@pytest.fixture
def scenario4(make_fact_bundle,tmp_path):
    def make(*, traces=None, logs=None, metrics=False, role_profile=False, functional=None, predicates=None, duration_unit=None, canonical=False):
        tables={}
        if traces is not None: tables['traces']=traces
        if logs is not None: tables['logs']=logs
        if metrics:
            tables['metrics']=pa.table({'time':pa.array(OFFSETS+[720+t for t in OFFSETS],type=pa.int64()),'p_load':[10.]*9+[40.]*9})
        source,manifest=make_fact_bundle(tables,metric_kind='gauge',units={'duration':duration_unit} if duration_unit else None)
        cfg=multimodal_configuration()
        cfg['extraction']=asdict(ExtractionConfig(traces=TraceProfile(role_column='role' if role_profile else None,
            status_protocol='grpc' if functional=='traces' else None),logs=LogProfile(event_id_column='event_id' if functional=='logs' else None)))
        if functional:
            desc=next(s for s in manifest['sources'] if s['source']==functional)
            cfg['multimodal']['failure_contracts']=[failure_contract(desc,manifest,(source/'run_manifest.json').read_bytes(),
                trace=functional=='traces',predicates=predicates)]
        if canonical:
            sha=hashlib.sha256((source/'run_manifest.json').read_bytes()).hexdigest()
            members=[identifier('raw-entity-',dict(manifest=sha,alias=s['alias'],source_sha256=s['sha256'],
                raw_kind='metric_owner' if s['source']=='metrics' else 'span_owner',raw_name='p'))
                for s in manifest['sources'] if s['source'] in ('metrics','traces')]
            cfg['identity_bindings']=[dict(manifest_sha256=sha,member_keys=members,canonical_name='p',
                basis='Artificial neutral cross-source identity contract',evidence_sha256=digest({'identity':'p'}),origin='synthetic_fixture')]
        settings=tmp_path/('settings-'+source.name)
        write_configuration(settings,source,cfg)
        out=tmp_path/('multi-'+source.name)
        return source,settings,out,cfg
    return make


def run_case(case):
    source,settings,out,cfg=case
    receipt=run_multimodal_v2(source,settings,out,synthetic_only=True)
    return load_output(out),receipt


@pytest.mark.parametrize('role,profile,score',[('UNKNOWN',False,10),('CLIENT',True,10),('SERVER',True,30)])
def test_traces_only_native_role_caps(scenario4,role,profile,score):
    doc,_=run_case(scenario4(traces=trace_table(role=role),role_profile=profile))
    a=doc['ranking_decision_v2']['analytical']
    assert a['ranked_candidates'][0]['heuristic_score']==score
    assert a['selected_service']['raw_names']==['p']
    assert a['fault_family_hypothesis']=='unknown' and a['mechanism_claim_status']=='not_established'
    assert a['ranked_candidates'][0]['components']['T']['contribution']==0


def test_server_support_is_additional_not_same_span_twice(scenario4):
    traces=trace_table({'Call':(10,30),'Other':(10,20)},role='SERVER')
    doc,_=run_case(scenario4(traces=traces,role_profile=True))
    c=doc['ranking_decision_v2']['analytical']['ranked_candidates'][0]
    assert c['heuristic_score']==22
    assert c['components']['A']['value']==2 and c['components']['T']['value']==1
    assert any('T' in b['component_refs'] and 'score_support' in b['roles'] for b in doc['evidence_audit_v2']['bindings'])


def test_metrics_only_remains_functional(scenario4):
    doc,_=run_case(scenario4(metrics=True))
    c=doc['ranking_decision_v2']['analytical']['ranked_candidates'][0]
    assert c['heuristic_score']==30 and all(c['components'][k]['status']=='unavailable' for k in 'FTD')


def test_metrics_plus_traces_raw_identities_not_lexically_fused(scenario4):
    doc,_=run_case(scenario4(metrics=True,traces=trace_table(role='SERVER'),role_profile=True))
    a=doc['ranking_decision_v2']['analytical']
    assert len(a['ranked_candidates'])==2 and a['selected_service'] is None
    assert {e['source'] for e in doc['evidence_package']['evidences']}=={'metrics','traces'}


def test_logs_text_is_context_not_packet_loss(scenario4):
    doc,_=run_case(scenario4(logs=logs_table()))
    a=doc['ranking_decision_v2']['analytical']
    assert a['selected_service'] is None and a['abstention_reason']=='NO_USABLE_CANDIDATE'
    assert a['complete_observed_entities'][0]['components']['F']['status']=='unavailable'
    assert all('score_support' not in b['roles'] for b in doc['evidence_audit_v2']['bindings'])
    assert a['fault_family_hypothesis']=='unknown'


def test_structured_logs_CF_only(scenario4):
    doc,_=run_case(scenario4(logs=logs_table(structured=True),functional='logs'))
    a=doc['ranking_decision_v2']['analytical']; c=a['ranked_candidates'][0]
    assert c['heuristic_score']==3 and c['components']['F']['value']==1
    assert a['selected_service']['raw_names']==['p']
    assert any('F' in b['component_refs'] for b in doc['evidence_audit_v2']['bindings'])


def test_trace_CF_only_and_overlap_with_duration(scenario4):
    stable=trace_table({'Call':(10,10)},role='SERVER',failure=True)
    doc,_=run_case(scenario4(traces=stable,role_profile=True,functional='traces'))
    assert doc['ranking_decision_v2']['analytical']['ranked_candidates'][0]['heuristic_score']==3
    changing=trace_table(role='SERVER',failure=True)
    doc,_=run_case(scenario4(traces=changing,role_profile=True,functional='traces'))
    c=doc['ranking_decision_v2']['analytical']['ranked_candidates'][0]
    assert c['heuristic_score']==30 and c['components']['F']['value']==0 and c['components']['T']['value']==0


def test_directed_dependency_positive_D_and_unknown_roles_no_D(scenario4):
    traces=trace_table({'Call':(10,30)},dependency=True)
    doc,_=run_case(scenario4(traces=traces,role_profile=True))
    c={r['candidate_service']['raw_names'][0]:r for r in doc['ranking_decision_v2']['analytical']['ranked_candidates']}
    assert c['p']['heuristic_score']==21 and c['c']['heuristic_score']==10
    assert any('D' in b['component_refs'] for b in doc['evidence_audit_v2']['bindings'])
    doc,_=run_case(scenario4(traces=traces,role_profile=False))
    assert all(c['components']['D']['status']=='unavailable' for c in doc['ranking_decision_v2']['analytical']['ranked_candidates'])


def test_required_premise_refutes_only_CF_claim(scenario4):
    predicate=dict(op='ge',left=dict(slot='post',statistic='max'),right=dict(constant=1000))
    doc,_=run_case(scenario4(traces=trace_table(role='SERVER',failure=True),role_profile=True,functional='traces',predicates=[predicate]))
    a=doc['ranking_decision_v2']['analytical']
    assert a['selected_service'] is not None and a['ranked_candidates'][0]['heuristic_score']==30
    assert a['ranked_candidates'][0]['components']['F']['value'] is None
    assert doc['heuristic_findings_v2']['invalidations'][0]['status']=='refuted'


def test_duplicates_permutations_do_not_add_votes(scenario4):
    normal,_=run_case(scenario4(traces=trace_table(role='SERVER',failure=True),role_profile=True,functional='traces'))
    duplicate,_=run_case(scenario4(traces=trace_table(role='SERVER',failure=True,duplicates=100),role_profile=True,functional='traces'))
    reversed_table=trace_table(role='SERVER',failure=True).take(pa.array(list(reversed(range(18)))))
    permuted,_=run_case(scenario4(traces=reversed_table,role_profile=True,functional='traces'))
    assert [d['ranking_decision_v2']['analytical']['ranked_candidates'][0]['heuristic_score'] for d in (normal,duplicate,permuted)]==[30,30,30]


def test_multimodal_CLI_and_replay(scenario4):
    source,settings,out,config=scenario4(traces=trace_table(role='SERVER'),role_profile=True)
    p=subprocess.run([sys.executable,'-B','-m','rca_b0.v2.multimodal_cli','run','--input-root',str(source),
        '--configuration-root',str(settings),'--output-root',str(out),'--synthetic-only'],capture_output=True,text=True)
    assert p.returncode==0,p.stderr
    doc=load_output(out)
    units=UnitsContext.from_bytes((settings/'units_registry.v1.json').read_bytes(),(settings/'operational_units.v2.json').read_bytes())
    validate_multimodal_pipeline(doc,(source/'run_manifest.json').read_bytes(),config,units)
    changed=copy.deepcopy(doc);changed['ranking_decision_v2']['analytical']['ranked_candidates'][0]['heuristic_score']=36
    with pytest.raises(BundleError,match='I4_PIPELINE_REPLAY'):
        validate_multimodal_pipeline(changed,(source/'run_manifest.json').read_bytes(),config,units)


def test_no_sources_and_counterexamples_for_known_profiles(scenario4):
    doc,_=run_case(scenario4())
    assert doc['ranking_decision_v2']['analytical']['abstention_reason']=='NO_OBSERVED_ENTITIES'
    case=scenario4(traces=trace_table(role='CLIENT',failure=True),role_profile=True,functional='traces')
    doc,_=run_case(case)
    c=doc['ranking_decision_v2']['analytical']['ranked_candidates'][0]
    assert c['heuristic_score']==10 and c['components']['F']['status']=='unavailable'


def test_PS_is_conditional_not_a_requirement(scenario4):
    trace=trace_table({'Call':(10,30)},dependency=True)
    unknown,_=run_case(scenario4(traces=trace,role_profile=True))
    assert any(q['PS_status']=='not_assessable' for q in unknown['series_observations_v2']['analytical']['source_qa'])
    known,_=run_case(scenario4(traces=trace,role_profile=True,duration_unit='ms'))
    ps=[e for e in known['heuristic_findings_v2']['evaluations'] if e['family']=='R-PS']
    assert ps and ps[0]['status']=='triggered'
    assert not any(c['meaning']=='observed_R-PS' for c in known['ranking_decision_v2']['analytical']['normalized_claims'])


def test_dependency_wrong_operation_cannot_bonus_D(scenario4):
    table=trace_table({'Call':(10,30)},dependency=True)
    rows=table.to_pylist()
    for r in rows:
        if r['role']=='SERVER':r['operationName']='DifferentCall'
    bad=pa.Table.from_pylist(rows)
    doc,_=run_case(scenario4(traces=bad,role_profile=True))
    assert all(c['components']['D']['status']=='unavailable' for c in doc['ranking_decision_v2']['analytical']['ranked_candidates'])


def test_rehashed_finding_grade_is_rejected(scenario4):
    from rca_b0.v2.models import signed_document
    case=scenario4(traces=trace_table(role='SERVER'),role_profile=True)
    source,settings,out,config=case
    doc,_=run_case(case)
    sidecar=doc['series_observations_v2']
    sidecar['analytical']['evaluations'][0]['derived_values']['effective_grade']=1
    doc['series_observations_v2']=signed_document({k:v for k,v in sidecar.items() if k not in ('analytical_sha256','document_id')},'multimodal-sidecar-')
    units=UnitsContext.from_bytes((settings/'units_registry.v1.json').read_bytes(),(settings/'operational_units.v2.json').read_bytes())
    with pytest.raises(BundleError,match='I4_FINDING_REPLAY'):
        validate_multimodal_pipeline(doc,(source/'run_manifest.json').read_bytes(),config,units)


def test_duplicate_event_ID_conflict_is_technical(scenario4):
    table=trace_table(role='SERVER')
    rows=table.to_pylist();conflict=dict(rows[0]);conflict['duration']=999;rows.append(conflict)
    bad=pa.Table.from_pylist(rows)
    bad=bad.set_column(bad.schema.get_field_index('parentSpanID'),'parentSpanID',pa.array([r['parentSpanID'] for r in rows],type=pa.string()))
    with pytest.raises(BundleError,match='I4_EVENT_ID_CONFLICT'):
        run_case(scenario4(traces=bad,role_profile=True))


def test_explicit_cross_source_mapping_does_not_create_independence(scenario4):
    doc,_=run_case(scenario4(metrics=True,traces=trace_table(role='SERVER'),role_profile=True,canonical=True))
    a=doc['ranking_decision_v2']['analytical']; c=a['ranked_candidates'][0]
    assert len(a['ranked_candidates'])==1 and c['heuristic_score']==30
    assert c['candidate_service']['scope_kind']=='canonical' and len(c['candidate_service']['namespace'])==2
    assert c['components']['T']['value']==0 and 'OVERLAP_UNKNOWN' in c['caveats']


def test_nonzero_grpc_not_automatically_own_failure_or_loss(scenario4):
    table=trace_table(role='SERVER',failure=True)
    codes=[14 if c==13 else c for c in table['statusCode'].to_pylist()]
    table=table.set_column(table.schema.get_field_index('statusCode'),'statusCode',pa.array(codes,type=pa.int64()))
    doc,_=run_case(scenario4(traces=table,role_profile=True,functional='traces'))
    a=doc['ranking_decision_v2']['analytical']
    assert a['ranked_candidates'][0]['components']['F']['status']=='unavailable'
    assert a['fault_family_hypothesis']=='unknown' and a['mechanism_claim_status']=='not_established'


def test_missing_event_id_blocks_only_CF_not_native_trace(scenario4):
    table=trace_table(role='SERVER',failure=True)
    table=table.set_column(table.schema.get_field_index('spanID'),'spanID',pa.array([None]*len(table),type=pa.string()))
    doc,_=run_case(scenario4(traces=table,role_profile=True,functional='traces'))
    c=doc['ranking_decision_v2']['analytical']['ranked_candidates'][0]
    assert c['heuristic_score']==30 and c['components']['F']['value'] is None and c['components']['T']['value'] is None


def test_unknown_required_premise_does_not_refute_or_veto_all(scenario4):
    predicate=dict(op='ge',left=dict(slot='post',statistic='mean'),right=dict(constant=0))
    doc,_=run_case(scenario4(logs=logs_table(structured=True),metrics=True,functional='logs',predicates=[predicate]))
    assert doc['heuristic_findings_v2']['invalidations'][0]['status']=='unknown'
    assert doc['ranking_decision_v2']['analytical']['selected_service'] is not None


def test_replay_repeat_and_actual_multimodal_budget_failure(scenario4):
    from rca_b0.final_contracts import encode
    source,settings,out,config=scenario4(traces=trace_table({'Call':(10,30)},dependency=True),role_profile=True)
    first=run_multimodal_v2(source,settings,out,synthetic_only=True)
    again=run_multimodal_v2(source,settings,out.parent/'i4-repeat',synthetic_only=True)
    assert first['analytical_sha256']==again['analytical_sha256']
    config['export']['max_evidences']=1
    index=json.loads((settings/'configuration_manifest.json').read_bytes())
    raw=encode(config);(settings/'execution.json').write_bytes(raw)
    index['files']['execution.json']=hashlib.sha256(raw).hexdigest()
    (settings/'configuration_manifest.json').write_bytes(encode(index))
    with pytest.raises(BundleError,match='EXPORT_PREMISES_INCOMPLETE_V2'):
        run_multimodal_v2(source,settings,out.parent/'i4-budget-fail',synthetic_only=True)


def test_ambiguous_parent_children_do_not_establish_operational_direction(scenario4):
    rows=trace_table({'Call':(10,30)},dependency=True).to_pylist()
    extra=[]
    for row in rows:
        if row['role']=='SERVER' and row['startTime']>=720:
            duplicate=dict(row);duplicate['spanID']+='-another-server';extra.append(duplicate)
    table=pa.Table.from_pylist(rows+extra)
    doc,_=run_case(scenario4(traces=table,role_profile=True))
    a=doc['ranking_decision_v2']['analytical']
    assert a['selected_service'] is not None
    assert all(c['components']['D']['status']=='unavailable' for c in a['ranked_candidates'])
