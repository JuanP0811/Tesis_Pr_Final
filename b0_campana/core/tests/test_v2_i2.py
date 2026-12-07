"""I2: artificial captures through I1, plus explicitly artificial allocator inputs."""
from dataclasses import replace
import copy
import itertools
import json
import random

import pyarrow as pa
import pytest

from rca_b0.errors import BundleError
from rca_b0.fact_catalog import validate_catalog
from rca_b0.models import canonical
from rca_b0.rule_models import digest
from rca_b0.v2.aggregation import allocate_support, anchored_bands, normalize_claims, support_groups
from rca_b0.v2.diagnosis import build_diagnosis_v2, validate_diagnosis_v2
from rca_b0.v2.models import signed_document
from rca_b0.v2.ranking import _compute, rank_v2, validate_decision_v2
from rca_b0.v2.ranking_models import (DiagnosisV2, IdentityBindingV2, RankingDecisionV2,
    RankingPolicyV2, SupportClaimV2, seal)
from test_v2_i1 import OFFSETS, _from_artificial_root, units


@pytest.fixture
def make_i2(make_fact_bundle, units):
    def make(states=None, *, policy=None, kind='gauge', fields=None, logs=False):
        states = {'a':(10,40)} if states is None else states
        tables = {}
        values = {name+'_load':([pre]*9+[post]*9) for name,(pre,post) in states.items()}
        values.update(fields or {})
        if values:
            tables['metrics'] = pa.table({'time':pa.array(OFFSETS+[720+t for t in OFFSETS],type=pa.int64()),
                **{k:pa.array(v,type=pa.float64()) for k,v in values.items()}})
        if logs:
            tables['logs'] = pa.table({'timestamp':pa.array([0,720],type=pa.int64()),
                'container_name':['a','a'],'message':['artificial baseline','UNAVAILABLE timeout artificial text']})
        root,_ = make_fact_bundle(tables,metric_kind=kind)
        catalog,sidecar,findings = _from_artificial_root(root,units)
        from rca_b0.v2.models import DetectorPolicy
        p = policy or RankingPolicyV2()
        args = (catalog,sidecar,findings,p)
        deps = dict(units_context=units,detector_policy=DetectorPolicy())
        decision = rank_v2(*args,**deps)
        diagnosis = build_diagnosis_v2(decision,*args,**deps)
        return dict(root=root,args=args,deps=deps,decision=decision,diagnosis=diagnosis)
    return make


def analytical(run):
    return run['decision'].document['analytical']


def named(rows):
    return {','.join(c['candidate_service']['raw_names']):c for c in rows}


@pytest.mark.parametrize('states,scores,winner', [
    ({'a':(10,40),'b':(10,20)},{'a':30,'b':10},'a'),
    ({'a':(10,40),'b':(10,30),'c':(10,20)},{'a':30,'b':20,'c':10},'a'),
    ({'only':(0,1)},{'only':30},'only'),
    ({'negative':(-10,10)},{'negative':30},'negative'),
])
def test_metrics_only_fx01_fx03_fx08_fx17(make_i2,states,scores,winner):
    run = make_i2(states)
    a = analytical(run)
    candidates = named(a['ranked_candidates'])
    assert {n:c['heuristic_score'] for n,c in candidates.items()} == scores
    assert a['selected_service']['raw_names'] == [winner]
    assert a['abstention_reason'] is None
    assert a['presentation']['returned_count'] == len(states)
    assert a['fault_family_hypothesis']=='unknown' and a['mechanism_claim_status']=='not_established'
    for row in candidates.values():
        assert row['components']['A']['status']=='assessed'
        for component in 'FTD':
            assert row['components'][component]['status']=='unavailable'
            assert row['components'][component]['value'] is None
            assert row['components'][component]['contribution']==0
        assert row['fact_refs'] and row['derived_refs'] and row['finding_refs'] and row['basis_refs'] and row['qa_refs']
        assert 'load' in row['explanation'] and 'puede ser síntoma' in row['explanation']


@pytest.mark.parametrize('delta',[0,1])
@pytest.mark.parametrize('k',[1,3])
def test_top_tie_fx04_never_picks_alphabetical_winner(make_i2,delta,k):
    a = analytical(make_i2({'zzz':(10,40),'aaa':(10,40)},policy=RankingPolicyV2(top_k=k,tie_margin_delta=delta)))
    assert a['selected_service'] is None and a['abstention_reason']=='TOP_PRIORITY_TIE'
    assert len(a['tie_groups'])==1 and a['presentation']['returned_count']==2
    assert a['presentation']['tie_boundary_expanded'] is (k==1)
    assert {c['rank_min'] for c in a['ranked_candidates']}=={1}
    assert {c['rank_max'] for c in a['ranked_candidates']}=={2}


def test_boundary_expansion_fx14_and_top_k_invariance(make_i2):
    run = make_i2({'a':(10,40),'b':(10,30),'c':(10,20),'d':(10,20)})
    a = analytical(run)
    assert a['presentation']['returned_count']==4 and a['presentation']['tie_boundary_expanded'] is True
    args = run['args'][:3]+(RankingPolicyV2(top_k=1),)
    b = rank_v2(*args,**run['deps']).document['analytical']
    assert a['selected_service']==b['selected_service']
    assert a['ranked_candidates']==b['ranked_candidates'] and a['tie_groups']==b['tie_groups']
    assert b['presentation']['returned_count']==1


@pytest.mark.parametrize('scores,delta,expected', [
    ([31,30,29],1,[[31,30],[29]]), ([31,30,29],0,[[31],[30],[29]]),
    ([36,35,34,33],1,[[36,35],[34,33]]), ([30,20,10],1,[[30],[20],[10]])])
def test_anchored_not_transitive_bands(scores,delta,expected):
    candidates=[dict(candidate_id='candidate-'+str(i),heuristic_score=s) for i,s in enumerate(scores)]
    rows,bands=anchored_bands(candidates,delta)
    by_id={r['candidate_id']:r['heuristic_score'] for r in rows}
    assert [[by_id[k] for k in band['candidate_refs']] for band in bands]==expected


@pytest.mark.parametrize('states,fields,kind,reason', [
    ({},None,'gauge','NO_OBSERVED_ENTITIES'),
    ({},{'measurement':[10.]*9+[40.]*9},'gauge','IDENTITY_UNATTRIBUTABLE'),
    ({},{'a_load':[10.]*9+[None]*9},'gauge','INSUFFICIENT_COVERAGE_ALL'),
    ({'a':(10,10)},None,'gauge','NO_USABLE_CANDIDATE'),
    ({'a':(10,40)},None,'counter','NO_USABLE_CANDIDATE'),
    ({},{'a_load':[10.]*15+[100.]*3},'gauge','NO_USABLE_CANDIDATE'),
])
def test_minimal_abstention_not_a_technical_failure(make_i2,states,fields,kind,reason):
    run=make_i2(states,fields=fields,kind=kind)
    a=analytical(run)
    assert a['selected_service'] is None and a['abstention_reason']==reason
    assert a['ranked_candidates']==[] and a['presentation']['returned_count']==0
    assert run['diagnosis'].document['analytical']['status']=='abstained'


def test_complete_universe_includes_no_trigger_and_not_assessable(make_i2):
    a=analytical(make_i2({'good':(10,40),'stable':(10,10)},fields={'missing_load':[10.]*9+[None]*9}))
    universe=named(a['complete_observed_entities'])
    assert set(universe)=={'good','stable','missing'}
    assert universe['good']['status']=='rankable'
    assert universe['stable']['status']=='no_trigger'
    assert universe['missing']['status']=='not_assessable'
    assert a['selected_service']['raw_names']==['good']
    assert universe['stable']['components']['A']['value']==0
    assert universe['missing']['components']['A']['value'] is None


def test_competitors_open_without_veto(make_i2):
    a=analytical(make_i2({'a':(10,40),'b':(10,20)}))
    assert a['selected_service']['raw_names']==['a']
    assert len(a['open_alternatives'])==3
    assert {alt['state'] for alt in a['open_alternatives']}=={'open','unknown'}
    assert all(alt['relevance']=='unknown' for alt in a['open_alternatives'])


def test_unknown_logs_do_not_add_score_or_packet_loss(make_i2):
    a=analytical(make_i2({'a':(10,20)},logs=True))
    assert len(a['complete_observed_entities'])==2  # container != metric_owner without neutral map
    ranked=a['ranked_candidates'][0]
    assert ranked['heuristic_score']==10 and ranked['components']['F']['value'] is None
    assert a['fault_family_hypothesis']=='unknown' and a['mechanism_claim_status']=='not_established'


def _resign_i1(doc):
    return signed_document({k:v for k,v in doc.items() if k not in ('analytical_sha256','document_id')},'heuristic-findings-')


def test_1000_transport_copies_and_permutation_fx11_fx12(make_i2):
    run=make_i2({'a':(10,40),'b':(10,20)})
    args=list(run['args'])
    f=copy.deepcopy(args[2])
    f['findings']=list(reversed(f['findings']))*1000
    f['evaluations']=list(reversed(f['evaluations']))*1000
    args[2]=_resign_i1(f)
    duplicate=rank_v2(*args,**run['deps'])
    assert duplicate.document['analytical']==run['decision'].document['analytical']
    assert duplicate.document['audit']['exact_transport_duplicates_ignored']>0


def test_duplicate_facts_transport_keeps_decision(make_i2):
    run=make_i2()
    catalog,sidecar,findings,p=run['args']
    facts=catalog.document
    facts['facts']*=1000
    audit=catalog.audit
    audit['analytical_sha256']=digest(facts)
    duplicate=validate_catalog(facts,audit,catalog.manifest_bytes)
    decision=rank_v2(duplicate,sidecar,findings,p,**run['deps'])
    assert decision.document['analytical']==analytical(run)


def test_display_alias_is_cosmetic_and_not_analytical(make_i2):
    run=make_i2({'a':(10,40),'b':(10,20)})
    ids=[c['candidate_id'] for c in analytical(run)['ranked_candidates']]
    decision=rank_v2(*run['args'],**run['deps'],display_aliases={ids[0]:'zzz',ids[1]:'aaa'})
    assert decision.document['analytical']==analytical(run)
    assert decision.document['document_id']==run['decision'].document['document_id']
    assert decision.document['display_aliases']=={ids[0]:'zzz',ids[1]:'aaa'}


def test_redundant_sensors_do_not_vote(make_i2):
    a=analytical(make_i2({'a':(10,40)},fields={'a_copy':[10.]*9+[40.]*9}))
    assert a['ranked_candidates'][0]['heuristic_score']==30
    assert len(a['dedup_groups'])==1
    assert a['ranked_candidates'][0]['support_assignment']['values']==[3,0,0]
    assert 'OVERLAP_UNKNOWN' in a['ranked_candidates'][0]['caveats']


def test_raw_owners_never_merge_without_binding_fx13(make_i2):
    a=analytical(make_i2({'frontend':(10,30),'frontendservice':(10,30)}))
    assert a['selected_service'] is None and len(a['ranked_candidates'])==2
    assert {c['candidate_service']['scope_kind'] for c in a['ranked_candidates']}=={'raw_local'}


def test_neutral_identity_binding_is_scoped_and_max_not_sum(make_i2):
    run=make_i2({'frontend':(10,30),'frontendservice':(10,40)})
    members=tuple(c['candidate_id'] for c in analytical(run)['complete_observed_entities'])
    binding=IdentityBindingV2(run['args'][0].document['manifest_sha256'],members,'frontend',
        'Artificial neutral alias contract, no incident answer',digest({'identity':'artificial binding'}))
    d=rank_v2(*run['args'],**run['deps'],identity_bindings=(binding,)).document['analytical']
    assert len(d['ranked_candidates'])==1 and d['ranked_candidates'][0]['heuristic_score']==30
    assert d['selected_service']['canonical_service']['name']=='frontend'
    assert set(d['selected_service']['raw_names'])=={'frontend','frontendservice'}
    assert len(d['selected_service']['namespace'])==1 and d['selected_service']['identity_basis_refs']


def test_conflicting_or_out_of_scope_identity_binding_is_error(make_i2):
    run=make_i2()
    key=analytical(run)['complete_observed_entities'][0]['candidate_id']
    binding=IdentityBindingV2('0'*64,(key,),'a','Artificial neutral contract','1'*64)
    with pytest.raises(BundleError,match='I2_IDENTITY_SCOPE'):
        rank_v2(*run['args'],**run['deps'],identity_bindings=(binding,))


@pytest.mark.parametrize('field,value', [('fact_refs',['missing-fact']),('status','invalidated'),
                                        ('invalidated',True)])
def test_broken_or_invalidated_finding_is_technical_error(make_i2,field,value):
    run=make_i2()
    args=list(run['args'])
    f=copy.deepcopy(args[2])
    f['findings'][0][field]=value
    args[2]=_resign_i1(f)
    with pytest.raises(BundleError):
        rank_v2(*args,**run['deps'])


def test_duplicate_id_with_conflicting_payload_is_error(make_i2):
    run=make_i2()
    args=list(run['args'])
    f=copy.deepcopy(args[2])
    conflicting=copy.deepcopy(f['findings'][0])
    conflicting['derived_values']['effective_grade']=1
    f['findings'].append(conflicting)
    args[2]=_resign_i1(f)
    with pytest.raises(BundleError,match='I2_DUPLICATE_CONFLICT'):
        rank_v2(*args,**run['deps'])


@pytest.mark.parametrize('target', ['score','selected','band','lineage'])
def test_rehashed_decision_tampering_fails_semantic_replay(make_i2,target):
    run=make_i2({'a':(10,40),'b':(10,20)})
    doc=run['decision'].document
    a=doc['analytical']
    if target=='score':
        a['ranked_candidates'][0]['heuristic_score']=36
        a['ranked_candidates'][0]['components']['A']['contribution']=36
    elif target=='selected':
        a['selected_service']=a['ranked_candidates'][1]['candidate_service']
    elif target=='band':
        a['tie_groups'][0]['rank_max']=999
    else:
        a['ranked_candidates'][0]['finding_refs']=['missing']
    forged=RankingDecisionV2(canonical(seal(a,'ranking-decision-v2-',audit=doc['audit'],display_aliases=doc['display_aliases'])))
    with pytest.raises(BundleError,match='I2_DECISION_REPLAY'):
        validate_decision_v2(forged,*run['args'],**run['deps'])


def test_diagnosis_exact_mirror_and_rehashed_tampering(make_i2):
    run=make_i2({'a':(10,40),'b':(10,20)})
    a=analytical(run)
    diag=run['diagnosis'].document['analytical']
    for key in ('selected_service','ranked_candidates','tie_groups','presentation','abstention_reason','open_alternatives'):
        assert diag[key]==a[key]
    assert diag['status']=='heuristic_hypothesis'
    validate_diagnosis_v2(run['diagnosis'],run['decision'],*run['args'],**run['deps'])
    diag['selected_service']=None
    forged=DiagnosisV2(canonical(seal(diag,'diagnosis-v2-')))
    with pytest.raises(BundleError,match='I2_DIAGNOSIS_REPLAY'):
        validate_diagnosis_v2(forged,run['decision'],*run['args'],**run['deps'])


def test_immutable_snapshot_and_repeat_determinism(make_i2):
    run=make_i2()
    before=run['decision'].document
    copy_doc=run['decision'].document
    copy_doc['analytical']['ranked_candidates'].clear()
    assert run['decision'].document==before
    assert rank_v2(*run['args'],**run['deps'])==run['decision']


def test_ranking_and_diagnosis_are_pure(make_i2,monkeypatch):
    run=make_i2()
    import builtins
    import os
    import socket
    from pathlib import Path
    def denied(*args,**kwargs):
        raise AssertionError('I2 attempted I/O')
    monkeypatch.setattr(builtins,'open',denied)
    monkeypatch.setattr(Path,'open',denied)
    monkeypatch.setattr(os,'open',denied)
    monkeypatch.setattr(socket,'socket',denied)
    assert rank_v2(*run['args'],**run['deps'])==run['decision']
    assert build_diagnosis_v2(run['decision'],*run['args'],**run['deps'])==run['diagnosis']


@pytest.mark.parametrize('changes', [dict(top_k=0),dict(top_k=True),dict(tie_margin_delta=-1),
    dict(tie_margin_delta=0.1),dict(max_claims=0),dict(purpose='approved_analysis'),dict(approval_status='approved')])
def test_policy_config_is_closed_synthetic_only(changes):
    with pytest.raises(BundleError):
        replace(RankingPolicyV2(),**changes).validate()


def test_policy_roundtrip_and_no_custom_weights():
    p=RankingPolicyV2()
    assert RankingPolicyV2.from_dict(json.loads(canonical(p.to_dict())))==p
    with pytest.raises(BundleError):
        RankingPolicyV2.from_dict(p.to_dict()|{'weights':[1,2,3,4]})


@pytest.mark.parametrize('policy',[RankingPolicyV2(max_entities=1),RankingPolicyV2(max_claims=1),RankingPolicyV2(max_references=1)])
def test_resource_limits_are_errors_not_abstention(make_i2,policy):
    with pytest.raises(BundleError):
        make_i2({'a':(10,40),'b':(10,20)},policy=policy)


def test_real_origin_rejected(make_i2):
    run=make_i2()
    with pytest.raises(BundleError,match='I2_SYNTHETIC_ONLY_REQUIRED'):
        rank_v2(*run['args'],**run['deps'],input_origin='authorized_capture')


def claim(name='a', *, a=2,f=0,t=0,complete=False,atoms=None,shared=None,entity='service-a'):
    token=shared or name
    return SupportClaimV2(claim_id='claim-'+name,entity_key=entity,series_key='series-'+name,
        recipe_key='recipe-native',population_key='PRE-POST-fixture',meaning='artificial-component-support',
        fact_refs=('fact-'+token,),derived_refs=('observation-'+token,),finding_refs=('finding-'+name,),
        basis_refs=('basis-'+token,),a=a,f=f,t=t,support_atoms=tuple(atoms or ['event-'+token]),support_complete=complete)


def fixture_inputs(claims, *, capabilities=('F','T'), contexts=None, alternatives=None, extra_entities=()):
    """Explicit unit-level inputs to the private kernel, not outputs of I4 detectors."""
    entities,refs={},{}
    for key in sorted({c.entity_key for c in claims}|set(extra_entities)):
        members=[c for c in claims if c.entity_key==key]
        entities[key]=dict(service=dict(candidate_id=key,scope_kind='raw_local',namespace=[{'fixture':'artificial'}],
            raw_names=[key],raw_member_keys=[key],canonical_service=None,identity_basis_refs=[]),
            evaluation_refs=[],qa_refs=[],fact_refs=sorted({r for c in members for r in c.fact_refs}),
            derived_refs=sorted({r for c in members for r in c.derived_refs}),basis_refs=sorted({r for c in members for r in c.basis_refs}),
            coverage=[],quality_flags=['ARTIFICIAL_ALLOCATOR_CONTRIBUTIONS_NOT_DETECTORS'],
            reasons=[],assessed_a=any(c.a for c in members),coverage_failure=False)
        for c in members:
            for r in c.fact_refs+c.derived_refs+c.finding_refs+c.basis_refs:
                refs[r]=dict(reference_id=r,signal='artificial_signal',fixture_defined=True)
    return dict(entities=entities,claims=claims,refs=refs,capabilities={k:capabilities for k in entities},
        contexts=contexts or {},alternatives=alternatives or [],observation_count=len(entities),
        provenance=dict(mode='artificial_allocator_fixture_not_I4'),audit={})


def test_fx18_same_support_never_A_plus_F():
    claims=[claim('local',a=2,shared='same'),claim('error',a=0,f=1,shared='same')]
    a=_compute(fixture_inputs(claims),RankingPolicyV2(),{}).document['analytical']
    c=a['ranked_candidates'][0]
    assert c['heuristic_score']==20 and c['components']['F']['value']==0
    assert c['components']['F']['status']=='assessed'
    assert 'OVERLAP_UNKNOWN' in c['caveats']


def test_fx19_three_positive_separable_populations_add_exactly_25():
    claims=[claim('local',a=2,complete=True),claim('error',a=0,f=1,complete=True),
            claim('server',a=0,t=1,complete=True)]
    a=_compute(fixture_inputs(claims),RankingPolicyV2(),{}).document['analytical']
    assert a['ranked_candidates'][0]['heuristic_score']==25
    assert a['selected_service'] is not None
    assert len(a['dedup_groups'])==3
    assert all(g['independence_status']=='not_asserted' for g in a['dedup_groups'])


def test_fx20_F_only_fixture_can_seed_candidate_not_real_detector():
    a=_compute(fixture_inputs([claim('error',a=0,f=1,complete=True)]),RankingPolicyV2(),{}).document['analytical']
    assert a['ranked_candidates'][0]['heuristic_score']==3 and a['selected_service'] is not None


def test_unknown_overlap_and_shared_event_collapse_support():
    for claims in ([claim('local',a=2,complete=True),claim('error',a=0,f=1)],
                   [claim('local',a=2,complete=True,atoms=['attempt-1']),claim('error',a=0,f=1,complete=True,atoms=['attempt-1'])]):
        groups,_=support_groups(claims)
        assert len(groups)==1 and allocate_support(groups)['score_without_context']==20


def test_transitive_overlap_is_a_single_connected_component():
    claims=[claim('a',complete=True,atoms=['x']),claim('b',a=0,f=1,complete=True,atoms=['x','y']),
            claim('c',a=0,t=1,complete=True,atoms=['y'])]
    groups,_=support_groups(claims)
    assert len(groups)==1 and allocate_support(groups)['score_without_context']==20


def test_DP_exact_against_independent_exhaustive_oracle():
    rng=random.Random(7282)
    for _ in range(64):
        values=[(rng.randrange(4),rng.randrange(2),rng.randrange(2)) for _ in range(4)]
        groups=[dict(group_id='group-'+str(i),values=list(v)) for i,v in enumerate(values)]
        expected=0
        for allocation in itertools.product(range(4),repeat=4):
            caps=[0,0,0]
            for value,slot in zip(values,allocation):
                if slot<3:
                    caps[slot]=max(caps[slot],value[slot])
            expected=max(expected,10*caps[0]+3*caps[1]+2*caps[2])
        result=allocate_support(groups)
        assert result['score_without_context']==expected and result['final_state_count']<=16
        assigned=[p['group_id'] for p in result['assignments']]
        assert len(assigned)==len(set(assigned))


def test_duplicated_equivalent_claims_and_rule_ids_normalize():
    original=claim('a')
    alias=replace(original,claim_id='claim-second-rule',finding_refs=('finding-second-rule',))
    a=normalize_claims([original,alias]*1000)
    b=normalize_claims([alias,original])
    assert a==b and len(a)==1
    assert allocate_support(support_groups([original,alias]*1000)[0])['score_without_context']==20


def test_invalidated_or_missing_reference_fixture_is_error():
    with pytest.raises(BundleError,match='I2_INVALIDATED_CLAIM'):
        support_groups([replace(claim(),invalidated=True)])
    inputs=fixture_inputs([claim()])
    inputs['refs'].clear()
    with pytest.raises(BundleError,match='I2_REFERENCE'):
        _compute(inputs,RankingPolicyV2(),{})


def test_unavailable_component_cannot_be_injected():
    with pytest.raises(BundleError,match='I2_PRODUCER_UNAVAILABLE'):
        _compute(fixture_inputs([claim('f',a=0,f=1)],capabilities=()),RankingPolicyV2(),{})


@pytest.mark.parametrize('delta,selected',[(0,True),(1,False)])
def test_fx21_D_cap_and_margin_with_explicit_artificial_context(delta,selected):
    producer='producer'
    claims=[claim('p',a=3,entity=producer),claim('peer',a=3,entity='peer'),claim('client',a=1,entity='consumer')]
    inputs=fixture_inputs(claims,capabilities=('D',))
    inputs['contexts'][producer]=dict(producer_key=producer,consumer_key='consumer',phase='POST',
        direction='consumer_to_producer',operation='ArtificialCall',producer_local_typed=True,
        consumer_symptom_only=True,edge_ref='edge-fixture',refs=['fact-p']*1000+['edge-fixture'])
    inputs['refs']['edge-fixture']=dict(kind='directed_dependency',producer_key=producer,consumer_key='consumer',
        phase='POST',direction='consumer_to_producer',operation='ArtificialCall')
    inputs['alternatives']=[dict(alternative_id='communication-fixture',kind='observed_interaction',
        entity_refs=[producer,'consumer'],state='open',relevance='observed_link',reason='artificial communication',refs=['fact-client'])]
    a=_compute(inputs,RankingPolicyV2(tie_margin_delta=delta),{}).document['analytical']
    assert {c['candidate_id']:c['heuristic_score'] for c in a['ranked_candidates']}=={'producer':31,'peer':30,'consumer':10}
    assert (a['selected_service'] is not None) is selected
    assert next(c for c in a['ranked_candidates'] if c['candidate_id']==producer)['components']['D']['contribution']==1
    assert any(alt['kind']=='observed_interaction' for alt in a['open_alternatives'])


def test_D_needs_compatible_scoped_contract():
    inputs=fixture_inputs([claim('p',a=2),claim('c',a=1,entity='consumer')],capabilities=('D',))
    inputs['contexts']['service-a']=dict(producer_key='service-a',consumer_key='consumer',phase='PRE',
        direction='consumer_to_producer',operation='Call',producer_local_typed=True,consumer_symptom_only=True,refs=['fact-p'])
    with pytest.raises(BundleError,match='I2_CONTEXT_CONTRACT'):
        _compute(inputs,RankingPolicyV2(),{})


def test_fx02_context_logic_is_fixture_only_21_not_a_detected_dependency():
    claims=[claim('p',a=2,entity='producer'),claim('c',a=1,entity='consumer')]
    inputs=fixture_inputs(claims,capabilities=('D',))
    edge=dict(kind='directed_dependency',producer_key='producer',consumer_key='consumer',phase='POST',
        direction='consumer_to_producer',operation='Call')
    inputs['refs']['edge']=edge
    inputs['contexts']['producer']={k:v for k,v in edge.items() if k!='kind'}|dict(
        producer_local_typed=True,consumer_symptom_only=True,edge_ref='edge',refs=['edge','fact-p','fact-c'])
    a=_compute(inputs,RankingPolicyV2(),{}).document['analytical']
    assert a['selected_service']['candidate_id']=='producer'
    assert {r['candidate_id']:r['heuristic_score'] for r in a['ranked_candidates']}=={'producer':21,'consumer':10}


def test_fx15_robust_median_mad_score_20(make_i2):
    a=analytical(make_i2({},fields={'a_load':[9,10,11]*3+[29,30,31]*3}))
    assert a['ranked_candidates'][0]['heuristic_score']==20


def test_coverage_reason_is_all_claims_not_any(make_i2):
    a=analytical(make_i2({'a':(10,40)},kind='counter',fields={'a_missing':[10.]*9+[None]*9}))
    assert a['abstention_reason']=='NO_USABLE_CANDIDATE'


def test_duplicate_group_cannot_fill_two_categories():
    group=dict(group_id='same-group',values=[2,1,1])
    allocation=allocate_support([group]*1000)
    assert allocation['score_without_context']==20
    assert allocation['values']==[2,0,0]


def test_conflicting_group_id_is_technical_error():
    with pytest.raises(BundleError,match='I2_DUPLICATE_CONFLICT'):
        allocate_support([dict(group_id='same',values=[2,0,0]),dict(group_id='same',values=[3,0,0])])


def test_policy_mismatch_and_unknown_display_alias_are_errors(make_i2):
    run=make_i2()
    with pytest.raises(BundleError,match='I2_DECISION_REPLAY'):
        validate_decision_v2(run['decision'],*run['args'][:3],RankingPolicyV2(top_k=1),**run['deps'])
    with pytest.raises(BundleError,match='I2_DISPLAY_ALIAS'):
        rank_v2(*run['args'],**run['deps'],display_aliases={'unknown-key':'label'})


def test_log_only_entity_is_retained_but_not_a_CF_candidate(make_i2):
    a=analytical(make_i2({},logs=True))
    assert len(a['complete_observed_entities'])==1 and a['ranked_candidates']==[]
    assert a['abstention_reason']=='NO_USABLE_CANDIDATE'
    assert a['complete_observed_entities'][0]['reason_codes']==['PRODUCER_NOT_IMPLEMENTED_I2']
