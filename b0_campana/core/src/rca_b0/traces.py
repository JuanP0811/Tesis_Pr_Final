"""Descriptive span populations and strictly explicit-role parent/child pairing.

The default profile does not infer CLIENT/SERVER or status meanings from names.
"""
from collections import Counter, defaultdict
import hashlib
import numpy as np

from .adapters.tabular_offline import require_profile_column, text
from .errors import BundleError
from .models import QualityIssue, canonical
from .statistics import describe


def normalize_operation(value, mode):
    value = text(value)
    if value is None or mode == 'literal':
        return value
    value = value.lstrip('/')
    while value.startswith('grpc.'):
        value = value[5:]
    return value


def operation_purpose(value):
    op = (value or '').lstrip('/')
    while op.startswith('grpc.'):
        op=op[5:]
    if op.endswith('TraceService/Export'): return 'telemetry_export'
    if op == 'health.v1.Health/Check': return 'health_check'
    return 'other_operation'


def status_summary(values, protocol):
    known=[int(v) for v in values if v is not None]
    raw=dict(sorted(Counter(str(v) for v in known).items()))
    return dict(records=len(values),known_raw_status_values=len(known),missing_raw_status_values=len(values)-len(known),raw_status_counts=raw,
        raw_nonzero_records=sum(v!=0 for v in known),
        semantic_success_records=sum(v==0 for v in known) if protocol=='grpc' else None,
        semantic_failure_records=sum(1<=v<=16 for v in known) if protocol=='grpc' else None,
        semantic_unknown_records=len(values)-sum(0<=v<=16 for v in known) if protocol=='grpc' else len(values),
        protocol=protocol or 'not_declared')


def extract_traces(frame, config):
    data,desc=frame.data,frame.descriptor
    profile=config.traces;m=desc['column_map']
    require_profile_column(frame,profile.role_column)
    require_profile_column(frame,profile.duration_unit_column)
    n=len(data)
    get=lambda name:data[m[name]].to_numpy(dtype=object,na_value=None)
    trace,span,parent,owner,raw_op=get('trace_id'),get('span_id'),get('parent_span_id'),get('entity'),get('operation')
    owner=np.asarray([text(v) for v in owner],dtype=object)
    op=np.asarray([normalize_operation(v,profile.operation_normalization) for v in raw_op],dtype=object)
    phase=data._phase.to_numpy()
    roles=np.full(n,'UNKNOWN',dtype=object)
    if profile.role_column:
        for i,v in enumerate(data[profile.role_column].to_numpy(dtype=object,na_value=None)):
            if isinstance(v,str) and v.strip().upper() in {'CLIENT','SERVER'}:roles[i]=v.strip().upper()
    units_base=frame.unit(m['duration'])
    row_units=np.full(n,units_base['unit'],dtype=object)
    if profile.duration_unit_column:
        row_units=data[profile.duration_unit_column].to_numpy(dtype=object,na_value=None)
        if units_base['unit']!='unknown' and any(v!=units_base['unit'] for v in row_units):
            raise BundleError('DURATION_UNIT_CONFLICT')
        row_units=np.asarray([v if v in {'s','ms','us','ns'} else 'unknown' for v in row_units],dtype=object)
    def duration_unit(name):
        unit={**units_base,'unit':name}
        if profile.duration_unit_column:
            unit['status']='documented' if name!='unknown' else 'unknown'
            unit['declaration_column']=profile.duration_unit_column
        return unit
    duration=data[m['duration']]
    duration_null=frame.null_masks[m['duration']]
    duration_numeric=duration.to_numpy(dtype=float,na_value=np.nan)
    statuses=get('status')
    valid_id=np.asarray([isinstance(a,str) and bool(a) and isinstance(b,str) and bool(b) for a,b in zip(trace,span)])
    key_counts=Counter((trace[i],span[i]) for i in range(n) if valid_id[i])
    duplicate=np.asarray([valid_id[i] and key_counts[(trace[i],span[i])]>1 for i in range(n)])
    unique={ (trace[i],span[i]):i for i in range(n) if valid_id[i] and not duplicate[i] }
    facts=[];issues=[]
    categories=np.asarray([operation_purpose(v) for v in op],dtype=object)
    groups=defaultdict(list)
    for i in range(n):
        if phase[i] in {'PRE','POST'}:
            groups[(owner[i],op[i],roles[i],categories[i],row_units[i])].append(i)
    for key in sorted(groups,key=lambda x:canonical(x)):
        entity,operation,role,category,unit_name=key
        all_rows=np.asarray(groups[key],dtype=np.int64)
        unit=duration_unit(unit_name)
        population={'CLIENT':'client_total','SERVER':'server_total','UNKNOWN':'unknown_role_total'}[role]
        for ph in ['PRE','POST']:
            rows=all_rows[phase[all_rows]==ph]
            summary=describe(duration.iloc[rows],duration_null[rows],nonnegative=True)
            summary['status']=status_summary(statuses[rows],profile.status_protocol)
            summary['purpose']=category
            summary['duplicate_id_records_retained_in_captured_total']=int(duplicate[rows].sum())
            summary['id_examples']=[dict(row_index=int(i),trace_id=trace[i],span_id=span[i],parent_span_id=parent[i]) for i in rows[:3]]
            facts.append(frame.fact(entity,'span_duration',population,ph,'distribution_summary',summary,unit,
                [frame.scope(rows,ph,population,summary)],dict(owner=entity,operation=operation,role=role,purpose=category,
                    duration_column=m['duration'],duration_unit_group=unit_name,
                    duplicates='retained_in_captured_totals_excluded_from_pairing'),operation=operation,
                assessability='assessable' if summary['n_valid'] else 'not_assessable',
                limitations=('duration_native_if_not_documented','captured_span_populations_not_all_requests','no_loss_or_mechanism_inference')))
    # Raw parent/child links are observable even when semantic CLIENT/SERVER roles are unknown.
    graph=defaultdict(list)
    for child in range(n):
        if not valid_id[child] or duplicate[child] or not isinstance(parent[child],str):continue
        p=unique.get((trace[child],parent[child]))
        if p is None or phase[child] not in {'PRE','POST'}:continue
        graph[(owner[p],owner[child],op[child],str(phase[p]),str(phase[child]))].append(child)
    for key in sorted(graph,key=lambda x:canonical(x)):
        po,co,operation,parent_phase,child_phase=key;rows=np.asarray(graph[key],dtype=np.int64)
        facts.append(frame.fact(co,'observed_parent_child','observed_parent_child',child_phase,'relation_record_count',
            dict(links=len(rows),parent_owner=po,child_owner=co,parent_phase=parent_phase,
                 rpc_client_server_roles_established=False),dict(unit='count',status='documented',native_identity='parent_child_records'),
            [frame.scope(rows,child_phase,'observed_parent_child')],dict(join='same_trace_parent_span_id',unique_ids_only=True,parent_phase=parent_phase),
            operation=operation,relation=dict(parent_owner=po,child_owner=co),limitations=('not_automatically_rpc_or_causal_dependency',)))
    known_roles=int(np.isin(roles,['CLIENT','SERVER']).sum())
    if not profile.role_column or not known_roles:
        issues.append(QualityIssue(desc['alias'],'CLIENT_SERVER_ROLE_NOT_ASSESSABLE',n,
            'Default tabular-v1 has no role semantics: no inferred CLIENT/SERVER, no verified pairs or gap.').to_dict())
        return facts,issues,dict(rows_examined=n,rows_selected=int(np.isin(phase,['PRE','POST']).sum()),
            unknown_role_records=int((roles=='UNKNOWN').sum()),pairing_status='not_assessable',pairs_verified=None,
            eligible_clients=None,eligible_servers=None,paired_fraction=None,
            observed_parent_child_links=sum(len(v) for v in graph.values()),duplicate_id_rows=int(duplicate.sum()),
            invalid_id_rows=int((~valid_id).sum()),gap_status='not_assessable',operation_groups=len(groups),pair_key_examples=[])
    # Verified semantic roles provided by an explicit technical extraction profile.
    eligible_base=valid_id & ~duplicate & np.asarray([v is not None for v in owner]) & np.asarray([v is not None for v in op])
    clients=[i for i in range(n) if eligible_base[i] and roles[i]=='CLIENT']
    servers=[i for i in range(n) if eligible_base[i] and roles[i]=='SERVER']
    candidates=defaultdict(list);reasons=Counter()
    for s in servers:
        c=unique.get((trace[s],parent[s])) if isinstance(parent[s],str) else None
        if c is None:reasons['server_parent_not_observed_or_ambiguous']+=1;continue
        if not eligible_base[c] or roles[c]!='CLIENT':reasons['parent_role_not_compatible']+=1;continue
        if op[c]!=op[s]:reasons['operation_mismatch']+=1;continue
        candidates[c].append(s)
    client_state={i:'no_compatible_server_observed' for i in clients}
    server_state={i:'no_compatible_client_observed' for i in servers}
    accepted=[]
    for c,children in candidates.items():
        if len(children)!=1:
            client_state[c]='ambiguous'
            for s in children:server_state[s]='ambiguous'
            reasons['multi_server_for_client']+=len(children)
            continue
        s=children[0]
        if phase[c]==phase[s] and phase[c] in {'PRE','POST'}:
            accepted.append((c,s));client_state[c]=server_state[s]='paired_same_phase'
        else:
            client_state[c]=server_state[s]='cross_phase_outside_or_missing_time'
            reasons['cross_phase_outside_or_missing_time']+=1
    coverage=[]
    for ph in ['PRE','POST']:
        cr=[i for i in clients if phase[i]==ph];sr=[i for i in servers if phase[i]==ph]
        cc=Counter(client_state[i] for i in cr);sc=Counter(server_state[i] for i in sr)
        row=dict(phase=ph,eligible_clients=len(cr),eligible_servers=len(sr),client_states=dict(sorted(cc.items())),server_states=dict(sorted(sc.items())),
            paired_fraction=cc['paired_same_phase']/len(cr) if cr else None,
            unknown_role_records=int(((phase==ph)&(roles=='UNKNOWN')).sum()))
        if sum(cc.values())!=len(cr) or sum(sc.values())!=len(sr):raise BundleError('PAIRING_ACCOUNTING')
        coverage.append(row)
        union=np.asarray(sorted(cr+sr),dtype=np.int64)
        facts.append(frame.fact(None,'pairing_observation_coverage','known_role_capture',ph,'coverage_summary',row,
            dict(unit='fraction_and_count',status='documented',native_identity='eligible_known_role_records'),
            [frame.scope(union,ph,'known_role_capture')],dict(role_column=profile.role_column,unique_ids_only=True),
            limitations=('unpaired_not_packet_loss','eligible_known_roles_not_all_spans')))
    paired_groups=defaultdict(list)
    for c,s in accepted:paired_groups[(owner[c],owner[s],op[c],row_units[c],row_units[s])].append((c,s))
    gap_pairs=0;invalid_pairs=0
    for key in sorted(paired_groups,key=lambda x:canonical(x)):
        caller,callee,operation,cu,su=key
        for ph in ['PRE','POST']:
            pop=[(c,s) for c,s in paired_groups[key] if phase[c]==ph]
            null_pairs=[(c,s) for c,s in pop if duration_null[c] or duration_null[s]]
            good=[(c,s) for c,s in pop if not duration_null[c] and not duration_null[s] and
                  np.isfinite(duration_numeric[c]) and np.isfinite(duration_numeric[s]) and duration_numeric[c]>=0 and duration_numeric[s]>=0]
            n_invalid=len(pop)-len(null_pairs)-len(good);invalid_pairs+=n_invalid+len(null_pairs)
            pop_sha=hashlib.sha256(canonical(sorted(good)).encode()).hexdigest()
            filters=dict(caller=caller,callee=callee,operation=operation,join='trace_id_and_server_parent_equals_client_span',
                         paired_valid_duration_population_sha256=pop_sha,identity_pairs=len(pop),duration_excluded_pairs=len(pop)-len(good))
            for side,name in [(0,'paired_client'),(1,'paired_server')]:
                rows=np.asarray([p[side] for p in pop],dtype=np.int64)
                good_rows=np.asarray([p[side] for p in good],dtype=np.int64)
                summary=describe(duration_numeric[good_rows],np.zeros(len(good_rows),dtype=bool),nonnegative=True)
                counts=dict(n_valid=len(good),n_null=len(null_pairs),n_invalid=n_invalid)
                summary.update(n_rows=len(pop),n_valid=len(good),n_null=len(null_pairs),n_invalid=n_invalid)
                summary['exclusion_scope']='n_null/n_invalid count pairs with a null/invalid duration on either side'
                summary['own_null_duration_records']=int(duration_null[rows].sum())
                unit=duration_unit(cu if side==0 else su)
                facts.append(frame.fact(caller if side==0 else callee,'span_duration',name,ph,'distribution_summary',summary,unit,
                    [frame.scope(rows,ph,name,counts)],filters,operation=operation,relation=dict(caller=caller,callee=callee),
                    assessability='assessable' if good else 'not_assessable',limitations=('paired_subset_only','both_sides_use_same_valid_pair_set')))
            unit_documented=profile.duration_unit_column is not None or units_base['status']=='documented'
            if cu==su and cu in {'s','ms','us','ns'} and unit_documented:
                gap=np.asarray([duration_numeric[c]-duration_numeric[s] for c,s in good])
                summary=describe(gap,np.zeros(len(gap),dtype=bool))
                summary['negative_gap_records']=int((gap<0).sum());gap_pairs+=len(good)
                rows=np.asarray([c for c,s in good],dtype=np.int64)
                facts.append(frame.fact(caller,'client_minus_server_by_pair','paired_gap',ph,'distribution_summary',summary,
                    duration_unit(cu),[frame.scope(rows,ph,'paired_gap',summary)],filters,operation=operation,
                    relation=dict(caller=caller,callee=callee),assessability='assessable' if good else 'not_assessable',
                    limitations=('not_RTT_or_network_time','quantile_of_pairwise_differences_not_difference_of_quantiles')))
            elif pop:
                issues.append(QualityIssue(desc['alias'],'GAP_UNIT_NOT_COMPARABLE',len(pop),
                    'Pair identity verified but duration units unknown or different; gap omitted.').to_dict())
    if duplicate.any():issues.append(QualityIssue(desc['alias'],'DUPLICATE_SPAN_IDS_QUARANTINED',int(duplicate.sum()),'All duplicate keys excluded from linking, not arbitrarily resolved.').to_dict())
    return facts,issues,dict(rows_examined=n,rows_selected=int(np.isin(phase,['PRE','POST']).sum()),
        unknown_role_records=int((roles=='UNKNOWN').sum()),pairing_status='assessed_for_explicit_known_roles_only',
        pairs_verified=len(accepted),eligible_clients=sum(phase[i] in {'PRE','POST'} for i in clients),
        eligible_servers=sum(phase[i] in {'PRE','POST'} for i in servers),coverage_by_phase=coverage,
        observed_parent_child_links=sum(len(v) for v in graph.values()),duplicate_id_rows=int(duplicate.sum()),invalid_id_rows=int((~valid_id).sum()),
        exclusion_reasons=dict(sorted(reasons.items())),gap_pairs_comparable=gap_pairs,duration_invalid_pairs=invalid_pairs,
        operation_groups=len(groups),pair_key_examples=[dict(trace_id=trace[c],client_span_id=span[c],server_span_id=span[s],server_parent_span_id=parent[s]) for c,s in accepted[:5]])
