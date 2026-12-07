"""I4 producers on authorized artificial Logs/Traces; I1/I2 are unchanged."""
from collections import defaultdict
from dataclasses import asdict
from fractions import Fraction
import hashlib
import math
import struct

import pandas as pd

from ..adapters.tabular_offline import normalize
from ..contracts import reject_private_metadata
from ..final_contracts import extraction_config
from ..ingestion import read_authorized_batches
from ..logs import extract_logs, purpose
from ..models import canonical
from ..predicates import evaluate_predicate, validate_predicate
from ..rule_models import comparison_key, digest, identifier, require
from ..traces import extract_traces, normalize_operation
from .contracts import validate_configuration
from .detectors import _numeric, _quality
from .models import DetectorPolicy, ReadLimits, MetricsSidecar, rational, signed_document
from .observations import _phase, build_sidecar_v2
from .ranking import _raw_key

VERSION='2.0.0-i4'


def validate_multimodal_configuration(doc):
    require(type(doc) is dict and 'multimodal' in doc and doc.get('version')==VERSION and doc.get('mode')=='multimodal',
            'I4_CONFIGURATION')
    base={k:v for k,v in doc.items() if k!='multimodal'}
    base.update(version='2.0.0-i3',mode='metrics')
    validate_configuration(base)
    reject_private_metadata(doc['multimodal'])
    require(set(doc['multimodal'])=={'failure_contracts','dependency_contracts'},'I4_CONFIGURATION')
    for contract in doc['multimodal']['failure_contracts']:
        require(set(contract)=={'manifest_sha256','source_alias','source_sha256','owner','operation','protocol',
            'code_column','event_id_column','success_codes','own_failure_codes','basis','evidence_sha256','required_predicates',
            'perspective','owner_kind','purpose'},'I4_FAILURE_CONTRACT')
        require(contract['protocol']=='grpc' and type(contract['owner']) is str and
            bool(contract['basis']) and len(contract['evidence_sha256'])==64 and
            type(contract['success_codes']) is list and type(contract['own_failure_codes']) is list and
            bool(contract['success_codes']) and bool(contract['own_failure_codes']) and
            not set(contract['success_codes']) & set(contract['own_failure_codes']),'I4_FAILURE_CONTRACT')
        require(set(contract['success_codes'])=={'0'} and set(contract['own_failure_codes'])<={str(i) for i in range(1,17)} and
                contract['perspective'] in ('own','server') and contract['owner_kind']=='service' and contract['purpose']=='business',
                'I4_PROTOCOL_PERSPECTIVE')
        for predicate in contract['required_predicates']:
            validate_predicate(predicate)
    for contract in doc['multimodal']['dependency_contracts']:
        require(set(contract)=={'manifest_sha256','source_alias','source_sha256','caller','callee','operation','basis','evidence_sha256'} and
                bool(contract['basis']) and len(contract['evidence_sha256'])==64,'I4_DEPENDENCY_CONTRACT')
    return doc


def _records(frame, rows, column, event_column=None, traces=False):
    """Full event IDs dedup before stats. Missing IDs do not establish completeness."""
    records,events,seen={},[],{}
    complete=True
    m=frame.descriptor['column_map']
    for row in rows:
        tick=frame.data.at[row,'_time_ns']
        phase=frame.data.at[row,'_phase']
        if pd.isna(tick) or phase not in ('PRE','POST'):
            continue
        if traces:
            trace,span=frame.data.at[row,m['trace_id']],frame.data.at[row,m['span_id']]
            known=not pd.isna(trace) and not pd.isna(span) and bool(trace) and bool(span)
            eid=canonical([str(trace),str(span)]) if known else None
        else:
            v=frame.data.at[row,event_column] if event_column else None
            known=v is not None and not pd.isna(v) and bool(str(v))
            eid=str(v) if known else None
        complete &= known
        # Null-preserving scalar projection is stable and excludes physical row index.
        payload={c['name']:None if pd.isna(frame.data.at[row,c['name']]) else str(frame.data.at[row,c['name']]) for c in frame.descriptor['schema_columns']}
        payload.update({c:None if pd.isna(frame.data.at[row,c]) else str(frame.data.at[row,c]) for c in (column,event_column) if c})
        if known:
            require(eid not in seen or seen[eid]==payload,'I4_EVENT_ID_CONFLICT')
            if eid in seen:
                continue
            seen[eid]=payload
        value=frame.data.at[row,column]
        is_null=bool(frame.null_masks[column][row])
        if is_null:
            kind,number='null',None
        else:
            try:
                n=float(value)
                kind='finite' if math.isfinite(n) and (not traces or n>=0) else 'invalid'
                number=Fraction.from_float(n) if kind=='finite' else None
            except (ValueError,TypeError):
                kind,number='invalid',None
        token=eid if known else canonical([int(tick),payload])
        records[(phase,int(tick),token)]=(kind,number)
        events.append(dict(row=int(row),phase=phase,tick=int(tick),event_id=eid,
            atom=frame.descriptor['sha256']+':'+eid if known else None))
    return records,events,complete


def _observation(catalog, parts, records, policy, *, signal, field, recipe, contract=None, role='UNKNOWN', complete=False, events=()):
    f=parts.get('POST') or parts['PRE']
    definition=dict(kind='same_capture_declared',stable_scale=True,stable_transform=True,stable_filters=True,
        stable_population=True,ownership='own' if role=='SERVER' or contract and contract.get('perspective')=='own' else 'remote' if role=='CLIENT' else 'unknown',
        manifest_sha256=catalog.document['manifest_sha256'],source_alias=f['source_alias'],source_sha256=f['source_sha256'],
        field=field,native_identity=f['unit']['native_identity'],contract=contract)
    basis=dict(basis_id=identifier('native-basis-',definition),definition=definition)
    row=dict(comparison_key=identifier('i4-series-',dict(parts=sorted(x['fact_id'] for x in parts.values()),recipe=recipe)),
        source_alias=f['source_alias'],source_sha256=f['source_sha256'],entity=f['entity'],
        entity_key=_raw_key(catalog.document['manifest_sha256'],f) if f['entity'] else None,field=field,signal=signal,
        operation=f['operation'],population=f['population'],metric_kind='duration',native_identity=f['unit']['native_identity'],
        unit=f['unit'],source_fact_refs=sorted(x['fact_id'] for x in parts.values()),basis=basis,recipe=recipe,
        recipe_sha256=digest(recipe),role=role,support_complete=complete,support_atoms=sorted({e['atom'] for e in events if e['atom']}),
        phases={phase:_phase(records,phase,catalog.manifest['observation_windows']['reference' if phase=='PRE' else 'analysis'],policy,None)
                for phase in ('PRE','POST')},limitations=['captured_population_only','not_cause_or_packet_loss'])
    row['observation_id']=identifier('i4-observation-',row)
    return row


def _evaluate_numeric(row,policy,family='R-LA'):
    reasons,flags,coverage=_quality(row,policy)
    values={}
    if not reasons:
        values,reasons=_numeric(row,policy)
        if row['role']!='SERVER' and family=='R-LA':
            values['effective_grade']=min(values['grade'],1)
    status='not_assessable' if not values else 'not_triggered' if reasons else 'triggered'
    return _finding(row,family,status,reasons or ['PERSISTENT_NATIVE_SHIFT'],values,flags,coverage)


def _finding(row,family,status,reasons,values,flags=(),coverage=None):
    f=dict(rule_id={'R-LA':'V2.LA.TRACE_NATIVE_SHIFT','R-CF':'V2.CF.STRUCTURED_FAILURE_SHIFT','R-PS':'V2.PS.PAIRED_GAP_SHIFT'}[family],
        rule_version=VERSION,family=family,status=status,reason_codes=sorted(set(reasons)),
        entity_key=row['entity_key'],comparison_key=row['comparison_key'],operation=row['operation'],
        derived_values=values,quality_flags=sorted(set(flags)),coverage=coverage or {},
        fact_refs=row['source_fact_refs'],derived_refs=[row['observation_id']],semantic_basis_refs=[row['basis']['basis_id']],
        claim_level='SEMANTIC_TYPED' if family=='R-CF' else 'DESCRIPTIVE_NATIVE',claim_type='observed_'+family,
        lineage=dict(observation_id=row['observation_id']))
    f['claim_id']=identifier('i4-claim-',f)
    f['finding_id']=identifier('i4-finding-',f)
    return f


def _cf(catalog,frame,parts,rows,contract,policy):
    m=frame.descriptor['column_map']
    is_trace=frame.descriptor['source']=='traces'
    code=contract['code_column']
    require(code in frame.data and (is_trace or contract['event_id_column'] in frame.data),'I4_PROFILE_COLUMN')
    raw,events,complete=_records(frame,rows,code,contract['event_id_column'],traces=is_trace)
    # Use event rows, not histograms or counts of repeated log messages.
    classified={}
    failures=defaultdict(int)
    failure_blocks=set()
    serialized=[]
    for e in events:
        raw_code=frame.data.at[e['row'],code]
        c=None if pd.isna(raw_code) else str(int(raw_code)) if isinstance(raw_code,(int,float)) and float(raw_code).is_integer() else str(raw_code)
        known=c in contract['success_codes'] or c in contract['own_failure_codes']
        failed=c in contract['own_failure_codes']
        token=e['event_id'] or str(e['row'])
        serialized.append(dict(phase=e['phase'],tick=e['tick'],event_id=e['event_id'],token=token,code=c))
        classified[(e['phase'],e['tick'],token)]=('finite',Fraction(int(failed))) if known else ('invalid',None)
        if known:
            failures[e['phase']+'_known']+=1
        if failed:
            failures[e['phase']]+=1
            w=catalog.manifest['observation_windows']['analysis']
            if e['phase']=='POST':
                failure_blocks.add(3*(e['tick']-w['start']*10**9)//((w['end_exclusive']-w['start'])*10**9))
    row=_observation(catalog,parts,classified,policy,signal='typed_failure_records',field=code,
        recipe=dict(kind='unique_classified_event_fraction_v1',contract=contract),contract=contract,
        role='SERVER' if is_trace else 'UNKNOWN',complete=complete,events=events)
    row['classified_events']=serialized
    row['observation_id']=identifier('i4-observation-',{k:v for k,v in row.items() if k!='observation_id'})
    result,invalidations=replay_cf(row,parts,policy)
    return row,result,invalidations


def replay_cf(row,parts,policy):
    contract=row['basis']['definition']['contract']
    events=row['classified_events']
    require(len({e['event_id'] for e in events if e['event_id']})==sum(bool(e['event_id']) for e in events),'I4_EVENT_ID_CONFLICT')
    failures=defaultdict(int);failure_blocks=set();classified={}
    for e in events:
        phase=e['phase']; require(phase in ('PRE','POST'),'I4_EVENT_PHASE')
        window=row['phases'][phase]['window']
        require(type(e['tick']) is int and window['start']*10**9<=e['tick']<window['end_exclusive']*10**9,'I4_EVENT_WINDOW')
        known=e['code'] in contract['success_codes'] or e['code'] in contract['own_failure_codes']
        failed=e['code'] in contract['own_failure_codes']
        classified[(phase,e['tick'],e['token'])]=('finite',Fraction(int(failed))) if known else ('invalid',None)
        if known: failures[phase+'_known']+=1
        if failed:
            failures[phase]+=1
            if phase=='POST': failure_blocks.add(3*(e['tick']-window['start']*10**9)//((window['end_exclusive']-window['start'])*10**9))
    for phase in ('PRE','POST'):
        require(row['phases'][phase]==_phase(classified,phase,row['phases'][phase]['window'],policy,None),'I4_CF_STATISTICS')
    complete=all(bool(e['event_id']) for e in events)
    reasons=[]
    for phase in ('PRE','POST'):
        n=failures[phase+'_known']; total=sum(e['phase']==phase for e in events)
        if n<3 or not total or Fraction(n,total)<policy.min_valid_fraction:
            reasons.append('STATUS_CODING_OR_SAMPLE_COVERAGE_INSUFFICIENT')
    if not complete:
        reasons.append('EVENT_IDENTITY_INCOMPLETE')
    fractions={p:Fraction(failures[p],failures[p+'_known']) if failures[p+'_known'] else None for p in ('PRE','POST')}
    delta=fractions['POST']-fractions['PRE'] if all(v is not None for v in fractions.values()) else None
    if not reasons and (delta<policy.min_effect or len(failure_blocks)<policy.persistence_blocks):
        reasons.append('NO_PERSISTENT_FAILURE_FRACTION_SHIFT')
    status='not_assessable' if any(r!='NO_PERSISTENT_FAILURE_FRACTION_SHIFT' for r in reasons) else 'not_triggered' if reasons else 'triggered'
    result=_finding(row,'R-CF',status,reasons or ['LOCAL_TYPED_FAILURE_SHIFT'],
        dict(pre_fraction=rational(fractions['PRE']),post_fraction=rational(fractions['POST']),delta=rational(delta),failure_blocks=len(failure_blocks)))
    invalidations=[]
    for predicate in contract['required_predicates']:
        truth=evaluate_predicate(predicate,{p.lower():parts.get(p) for p in ('PRE','POST')})
        if truth is not True:
            invalidations.append(dict(family='R-HC',target_claim_id=result['claim_id'],status='refuted' if truth is False else 'unknown',
                premise=predicate,fact_refs=row['source_fact_refs'],basis_ref=row['basis']['basis_id']))
    if invalidations and result['status']=='triggered':
        result['status']='not_assessable'
        result['reason_codes']=['NECESSARY_PREMISE_REFUTED_OR_UNKNOWN']
        result['finding_id']=identifier('i4-finding-',{k:v for k,v in result.items() if k!='finding_id'})
    return result,invalidations


def _paired_gap_observations(catalog,frame,original,events,policy):
    """Pairwise subtraction only for the existing extractor's admissible paired populations."""
    groups=defaultdict(dict)
    for fact in original:
        if fact['population']=='paired_gap' and fact['unit']['unit']!='unknown':
            groups[comparison_key(fact)][fact['phase']]=fact
    lookup={e['event_id']:e for e in events if e['event_id']}
    children=defaultdict(list)
    m=frame.descriptor['column_map']
    for child in events:
        parent=frame.data.at[child['row'],m['parent_span_id']]
        trace=frame.data.at[child['row'],m['trace_id']]
        p=lookup.get(canonical([str(trace),str(parent)])) if not pd.isna(parent) else None
        if p and p['role']=='CLIENT' and child['role']=='SERVER' and p['phase']==child['phase'] and p['operation']==child['operation']:
            children[p['event_id']].append((p,child))
    observations,evaluations=[],[]
    for parts in groups.values():
        fact=parts.get('POST') or parts['PRE']; records={}; selected=[]
        for pairs in children.values():
            if len(pairs)!=1:
                continue
            p,c=pairs[0]
            if (p['owner'],c['owner'],c['operation'])!=(fact['filters']['caller'],fact['filters']['callee'],fact['operation']):
                continue
            values=[frame.data.at[e['row'],m['duration']] for e in (p,c)]
            if any(pd.isna(v) or not math.isfinite(float(v)) or float(v)<0 for v in values):
                continue
            gap=Fraction.from_float(float(values[0]))-Fraction.from_float(float(values[1]))
            records[(p['phase'],p['tick'],p['event_id'])]=('finite',gap)
            selected.extend((p,c))
        row=_observation(catalog,parts,records,policy,signal='paired_gap',field=m['duration'],
            recipe=dict(kind='pairwise_client_minus_server_v1',unit=fact['unit']),complete=True,events=selected)
        observations.append(row);evaluations.append(_evaluate_numeric(row,policy,family='R-PS'))
    return observations,evaluations


def build_multimodal_sidecar(access,manifest,catalog,config,units,checkpoint):
    policy=DetectorPolicy.from_dict(config['detector'])
    limits=ReadLimits(**config['read_limits'])
    metrics=build_sidecar_v2(access,manifest,catalog,policy,limits,checkpoint,units_context=units)
    observations,evaluations,invalidations,edges=[],[],[],[]
    qa=[]
    read_audit=[]
    facts=catalog.document['facts']
    first=metrics.document['audit']['first_pass_compressed_bytes']
    consumed=metrics.document['audit']['second_pass_compressed_bytes']
    extraction=extraction_config(config['extraction'])
    for desc in manifest.data['sources']:
        if desc['source'] not in ('logs','traces'):
            continue
        qa.append(dict(source=desc['source'],source_alias=desc['alias'],availability=desc['availability'],
            PS_status='not_assessable',PS_reason='ROLES_OR_COMPATIBLE_UNITS_NOT_ESTABLISHED',HC_status='unknown_without_explicit_necessary_premise'))
        if desc['availability']['status'] not in ('available','partial'):
            continue
        checkpoint()
        remaining=min(limits.max_second_pass_bytes-consumed,limits.max_total_read_bytes-first-consumed)
        require(remaining>0,'I4_READ_LIMIT')
        table,size,reading=read_authorized_batches(access,desc,remaining,
            min(limits.max_rows_per_source,manifest.data['technical_limits']['max_rows_per_source']),limits.batch_rows,limits.max_decoded_bytes)
        consumed+=size
        frame=normalize(table,desc,manifest,catalog.document['manifest_sha256'],catalog.document['semantic_config_sha256'])
        source=desc['source']
        actual,_,_= (extract_traces if source=='traces' else extract_logs)(frame,extraction)
        original=[f for f in facts if f['source_alias']==desc['alias']]
        require(digest(sorted(actual,key=lambda f:f['fact_id']))==digest(sorted(original,key=lambda f:f['fact_id'])),'I4_FACT_SOURCE_MISMATCH')
        read_audit.append(dict(source_alias=desc['alias'],source=source,compressed_bytes=size,reading=reading))
        groups=defaultdict(dict)
        if source=='traces':
            _records(frame,list(frame.data.index),desc['column_map']['duration'],traces=True)
        for f in original:
            if source=='traces' and f['population'] not in ('client_total','server_total','unknown_role_total'):
                continue
            groups[comparison_key(f)][f['phase']]=f
        all_trace_events=[]
        for key,parts in sorted(groups.items()):
            f=parts.get('POST') or parts['PRE']; m=desc['column_map']
            rows=[]
            for i in frame.data.index:
                owner=frame.data.at[i,m['entity']]
                if pd.isna(owner) or owner!=f['entity'] or frame.data.at[i,'_phase'] not in ('PRE','POST'):
                    continue
                if source=='traces':
                    operation=normalize_operation(frame.data.at[i,m['operation']],extraction.traces.operation_normalization)
                    role=str(frame.data.at[i,extraction.traces.role_column]).strip().upper() if extraction.traces.role_column else 'UNKNOWN'
                    if role not in ('CLIENT','SERVER'): role='UNKNOWN'
                    if operation!=f['operation'] or role!=f['filters']['role']:
                        continue
                    if extraction.traces.duration_unit_column:
                        unit=frame.data.at[i,extraction.traces.duration_unit_column]
                        unit=unit if unit in ('s','ms','us','ns') else 'unknown'
                        if unit!=f['filters']['duration_unit_group']:
                            continue
                elif purpose(frame.data.at[i,m['message']])!=f['filters']['purpose']:
                    continue
                rows.append(int(i))
            if source=='traces':
                records,events,complete=_records(frame,rows,m['duration'],traces=True)
                row=_observation(catalog,parts,records,policy,signal='span_duration',field=m['duration'],
                    recipe=dict(kind='trace_native_bins_v1',population=f['population']),role=f['filters']['role'],complete=complete,events=events)
                if f['filters']['purpose'] in ('telemetry_export','health_check'):
                    ev=_finding(row,'R-LA','not_assessable',['INSTRUMENTATION_OPERATION_CONTEXT'],{})
                else:
                    ev=_evaluate_numeric(row,policy)
                observations.append(row); evaluations.append(ev)
                for e in events:
                    e.update(owner=f['entity'],operation=f['operation'],role=f['filters']['role'],fact_refs=row['source_fact_refs'])
                    all_trace_events.append(e)
            else:
                # Text is exported from original summaries, never converted to a fabricated numeric anomaly.
                basis=dict(kind='literal_text_context',source_alias=desc['alias'])
                row=dict(comparison_key=key,source_alias=desc['alias'],source_sha256=desc['sha256'],entity=f['entity'],
                    entity_key=_raw_key(catalog.document['manifest_sha256'],f),field=m['message'],signal='text_record_summary',operation=None,
                    population='log_records',unit=f['unit'],source_fact_refs=sorted(p['fact_id'] for p in parts.values()),
                    basis=dict(basis_id=identifier('native-basis-',basis),definition=basis),recipe=dict(kind='literal_text_context'),
                    recipe_sha256=digest(dict(kind='literal_text_context')),
                    phases={p:dict(selection_sha256=parts[p]['scopes'][0]['selection_sha256'],raw_summary=parts[p]['value']) for p in parts},
                    role='UNKNOWN',support_complete=False,support_atoms=[])
                row['observation_id']=identifier('i4-observation-',row)
                observations.append(row)
            for contract in config['multimodal']['failure_contracts']:
                if (contract['source_alias'],contract['owner'],contract['operation'])!=(desc['alias'],f['entity'],f['operation']):
                    continue
                if f['filters'].get('purpose') in ('telemetry_export','health_check'):
                    continue
                require(contract['manifest_sha256']==catalog.document['manifest_sha256'] and contract['source_sha256']==desc['sha256'],'I4_CONTRACT_SCOPE')
                if source=='traces':
                    if not (f['filters']['role']=='SERVER' and contract['perspective']=='server' and contract['code_column']==m['status']):
                        qa[-1].update(CF_status='not_assessable',CF_reason='PROTOCOL_OR_SERVER_PERSPECTIVE_NOT_ESTABLISHED')
                        continue
                else:
                    require(extraction.logs.event_id_column==contract['event_id_column'] and contract['perspective']=='own','I4_EVENT_PROFILE')
                cfrow,cfeval,inv=_cf(catalog,frame,parts,rows,contract,policy)
                observations.append(cfrow); evaluations.append(cfeval); invalidations+=inv
                qa[-1].update(CF_status=cfeval['status'],CF_reason=cfeval['reason_codes'])
                if contract['required_predicates']:
                    qa[-1]['HC_status']='unknown' if any(i['status']=='unknown' for i in inv) else 'specific_premise_refuted' if inv else 'premises_satisfied'
        if source=='traces':
            ps_observations,ps_evaluations=_paired_gap_observations(catalog,frame,original,all_trace_events,policy)
            observations+=ps_observations;evaluations+=ps_evaluations
            if ps_observations:
                qa[-1].update(PS_status='assessed',PS_reason='PAIRED_OBSERVATIONS_NO_PACKET_LOSS_INFERENCE')
            # Operational direction requires explicit roles and full unique IDs, or a scoped neutral dependency contract.
            lookup={e['event_id']:e for e in all_trace_events if e['event_id']}
            server_children=defaultdict(set)
            for child in all_trace_events:
                if child['phase']!='POST' or child['role']!='SERVER' or not child['event_id']:
                    continue
                parent=frame.data.at[child['row'],desc['column_map']['parent_span_id']]
                trace=frame.data.at[child['row'],desc['column_map']['trace_id']]
                if not pd.isna(parent):
                    server_children[canonical([str(trace),str(parent)])].add(child['event_id'])
            for child in all_trace_events:
                if child['phase']!='POST' or not child['event_id']:
                    continue
                i=child['row']; parent=frame.data.at[i,desc['column_map']['parent_span_id']]
                trace=frame.data.at[i,desc['column_map']['trace_id']]
                ancestor=lookup.get(canonical([str(trace),str(parent)])) if not pd.isna(parent) else None
                if not ancestor or ancestor['phase']!='POST' or ancestor['operation']!=child['operation']:
                    continue
                explicit=ancestor['role']=='CLIENT' and child['role']=='SERVER' and len(server_children[ancestor['event_id']])==1
                contracts=[c for c in config['multimodal']['dependency_contracts'] if
                    (c['source_alias'],c['caller'],c['callee'],c['operation'])==(desc['alias'],ancestor['owner'],child['owner'],child['operation'])]
                for c in contracts:
                    require(c['manifest_sha256']==catalog.document['manifest_sha256'] and c['source_sha256']==desc['sha256'],'I4_CONTRACT_SCOPE')
                if not explicit and not contracts:
                    continue
                edge=dict(kind='directed_dependency',caller=ancestor['owner'],callee=child['owner'],operation=child['operation'],
                    source_alias=desc['alias'],source_sha256=desc['sha256'],phase='POST',direction='consumer_to_producer',
                    fact_refs=sorted(set(ancestor['fact_refs']+child['fact_refs'])),contracts=contracts,
                    event_pair=dict(client_event_id=ancestor['event_id'],server_event_id=child['event_id'],
                        server_parent_span_id=str(parent),client_span_id=str(frame.data.at[ancestor['row'],desc['column_map']['span_id']])))
                edge['edge_ref']=identifier('i4-edge-',edge)
                edges.append(edge)
        del frame,table
        checkpoint()
    fact_sources={f['fact_id']:f['source'] for f in facts}
    unit_references=[dict(observation_id=o['observation_id'],reference=units.field_reference(fact_sources[o['source_fact_refs'][0]],o['field'])) for o in observations]
    payload=dict(version=VERSION,metrics=metrics.document,units_context_sha256=units.sha256,unit_references=sorted(unit_references,key=lambda r:r['observation_id']),observations=sorted(observations,key=lambda o:o['observation_id']),
        evaluations=sorted(evaluations,key=lambda e:e['finding_id']),invalidations=sorted(invalidations,key=digest),
        edges=sorted({e['edge_ref']:e for e in edges}.values(),key=lambda e:e['edge_ref']),source_qa=qa)
    audit=dict(second_pass_compressed_bytes=metrics.document['audit']['second_pass_compressed_bytes'],total_second_pass_compressed_bytes=consumed,
        first_pass_compressed_bytes=first,sources=read_audit)
    return MetricsSidecar(canonical(signed_document(dict(analytical=payload,audit=audit),'multimodal-sidecar-')))
