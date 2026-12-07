"""I4 adapter to the unchanged I2 allocator and I3 evidence/publication formats."""
from dataclasses import replace
import hashlib
import json
from importlib.resources import files

from jsonschema import Draft202012Validator

from ..fact_catalog import validate_catalog
from ..models import canonical
from ..rule_models import digest, identifier, require
from .contracts import SCHEMA, VERSION as TRANSPORT_VERSION, bindings, validate_schema
from .detectors import evaluate_findings_v2
from .diagnosis import _mirror
from .export import export_evidence_v2
from .launcher import MetricsEngine
from .models import DetectorPolicy, MetricsSidecar, signed_document, verify_signed
from .multimodal import VERSION, _evaluate_numeric, replay_cf, build_multimodal_sidecar, validate_multimodal_configuration
from .observations import bin_statistics
from .pipeline import PipelineResultV2
from .ranking import _adapt_i1, _compute, _raw_key
from .ranking_models import RankingPolicyV2, SupportClaimV2


def _auxiliary_observations(catalog,observations):
    covered={r for o in observations for r in o['source_fact_refs']}
    groups={}
    for f in catalog.document['facts']:
        if f['source']=='traces' and f['fact_id'] not in covered:
            key=identifier('aux-series-',dict(signal=f['signal'],entity=f['entity'],operation=f['operation'],population=f['population'],filters=f['filters']))
            groups.setdefault(key,{})[f['phase']]=f
    result=[]
    for key,parts in sorted(groups.items()):
        f=next(iter(parts.values())); basis=dict(kind='captured_relation_or_pair_context',scope=key)
        recipe=dict(kind='unaltered_factual_context')
        row=dict(comparison_key=key,source_alias=f['source_alias'],source_sha256=f['source_sha256'],
            entity=f['entity'],entity_key=_raw_key(catalog.document['manifest_sha256'],f) if f['entity'] else None,
            field=f['provenance']['column_map']['duration' if f['statistic']=='distribution_summary' else 'parent_span_id'],signal=f['signal'],operation=f['operation'],population=f['population'],
            source_fact_refs=sorted(x['fact_id'] for x in parts.values()),unit=f['unit'],recipe=recipe,recipe_sha256=digest(recipe),
            basis=dict(basis_id=identifier('native-basis-',basis),definition=basis),
            phases={p:dict(selection_sha256=parts[p]['scopes'][0]['selection_sha256'] if p in parts else None,
                raw_summary=parts[p]['value'] if p in parts else None) for p in ('PRE','POST')})
        row['observation_id']=identifier('i4-observation-',row)
        result.append(row)
    return result


def multimodal_inputs(catalog, sidecar, config, units):
    document=sidecar.document
    verify_signed(document,'multimodal-sidecar-')
    a=document['analytical']
    require(a['version']==VERSION,'I4_VERSION')
    metrics=MetricsSidecar(canonical(a['metrics']))
    detector=DetectorPolicy.from_dict(config['detector']); policy=RankingPolicyV2.from_dict(config['ranking'])
    facts={f['fact_id']:f for f in catalog.document['facts']}
    require(a['units_context_sha256']==units.sha256 and a['unit_references']==sorted([
        dict(observation_id=o['observation_id'],reference=units.field_reference(facts[o['source_fact_refs'][0]]['source'],o['field']))
        for o in a['observations']],key=lambda r:r['observation_id']),'I4_ADVISORY_UNITS_BINDING')
    expected_evaluations=[]
    expected_invalidations=[]
    for row in a['observations']:
        require(row['observation_id']==identifier('i4-observation-',{k:v for k,v in row.items() if k!='observation_id'}) and
                set(row['source_fact_refs'])<=set(facts),'I4_OBSERVATION_BINDING')
        matches=[e for e in a['evaluations'] if e['derived_refs']==[row['observation_id']]]
        for ev in matches:
            if ev['family']=='R-CF':
                parts={facts[r]['phase']:facts[r] for r in row['source_fact_refs']}
                replayed,invalidations=replay_cf(row,parts,detector)
                expected_invalidations+=invalidations
            elif ev['reason_codes']==['INSTRUMENTATION_OPERATION_CONTEXT']:
                from .multimodal import _finding
                replayed=_finding(row,'R-LA','not_assessable',['INSTRUMENTATION_OPERATION_CONTEXT'],{})
            else:
                for phase in ('PRE','POST'):
                    p=row['phases'][phase]
                    require(all(p[k]==v for k,v in bin_statistics(p['bins']).items()),'I4_NUMERIC_STATISTICS')
                replayed=_evaluate_numeric(row,detector,family=ev['family'])
            require(ev==replayed,'I4_FINDING_REPLAY')
            expected_evaluations.append(replayed)
    require(len(expected_evaluations)==len(a['evaluations']) and sorted(expected_invalidations,key=digest)==a['invalidations'],'I4_EVALUATION_SET')
    metric_findings=evaluate_findings_v2(catalog,metrics,units,detector)
    inputs=_adapt_i1(catalog,metrics,metric_findings,units,detector,policy,bindings(config))
    resolution={member:k for k,e in inputs['entities'].items() for member in e['service']['raw_member_keys']}
    observations=list(metrics.document['analytical']['series'])+list(a['observations'])
    observations+=_auxiliary_observations(catalog,observations)
    evals={r['observation_id']:[] for r in a['observations']}
    for evaluation in a['evaluations']:
        evals[evaluation['derived_refs'][0]].append(evaluation)
    capabilities={k:set(v) for k,v in inputs['capabilities'].items()}
    positive_server=set()
    for o in observations:
        if o in metrics.document['analytical']['series']:
            continue
        inputs['refs'][o['observation_id']]=o
        inputs['refs'][o['basis']['basis_id']]=o['basis']['definition']
        for f in evals.get(o['observation_id'],[]):
            inputs['refs'][f['finding_id']]=f
        key=resolution.get(o.get('entity_key'))
        if key is None:
            continue
        e=inputs['entities'][key]
        e['derived_refs'].append(o['observation_id']);e['basis_refs'].append(o['basis']['basis_id'])
        e['quality_flags']=[v for v in e['quality_flags'] if v!='MODALITY_OUTSIDE_METRICS_I2']
        e['reasons']=[v for v in e['reasons'] if v!='PRODUCER_NOT_IMPLEMENTED_I2']
        for f in evals.get(o['observation_id'],[]):
            e['evaluation_refs'].append(f['finding_id']);e['qa_refs'].append(f['finding_id'])
            e['coverage'].append(dict(series_key=o['comparison_key'],coverage=f['coverage']))
            if f['family']=='R-LA':
                e['assessed_a'] |= f['status']!='not_assessable'
                e['coverage_checks'].append(f['status']=='not_assessable')
                e['coverage_failure']=bool(e['coverage_checks']) and all(e['coverage_checks'])
            if f['family']=='R-CF' and f['status']!='not_assessable':
                capabilities[key].add('F')
            if f['family']=='R-LA' and o.get('role')=='SERVER' and o.get('support_complete'):
                capabilities[key].add('T')
            e['reasons']+=f['reason_codes'];e['quality_flags']+=f['quality_flags']
            if f['status']!='triggered' or f['family'] not in ('R-LA','R-CF'):
                continue
            grade=f['derived_values'].get('effective_grade',0) if f['family']=='R-LA' else 0
            own_trace=int(f['family']=='R-LA' and o.get('role')=='SERVER' and o.get('support_complete',False))
            inputs['claims'].append(SupportClaimV2(claim_id=f['claim_id'],entity_key=key,series_key=o['comparison_key'],
                recipe_key=o['recipe_sha256'],population_key=digest([o['population'],o['operation']]),meaning=f['claim_type'],
                fact_refs=tuple(f['fact_refs']),derived_refs=tuple(f['derived_refs']),finding_refs=(f['finding_id'],),
                basis_refs=tuple(f['semantic_basis_refs']),a=grade,f=int(f['family']=='R-CF'),t=own_trace,
                support_atoms=tuple(o.get('support_atoms',[])),support_complete=o.get('support_complete',False)))
            if grade and o.get('role')=='SERVER':
                positive_server.add((key,o['operation']))
    for edge in a['edges']:
        matching=[f for f in catalog.document['facts'] if f['source_alias']==edge['source_alias'] and f['entity'] in (edge['caller'],edge['callee'])]
        endpoints={f['entity']:resolution.get(_raw_key(catalog.document['manifest_sha256'],f)) for f in matching}
        consumer,producer=endpoints.get(edge['caller']),endpoints.get(edge['callee'])
        if consumer is None or producer is None or consumer==producer:
            continue
        capabilities[producer].add('D')
        if (producer,edge['operation']) not in positive_server or any(c.entity_key==consumer and (c.meaning=='observed_anomaly' or c.a>1 or c.f or c.t) for c in inputs['claims']):
            continue
        body=dict(kind='directed_dependency',producer_key=producer,consumer_key=consumer,phase='POST',
            direction='consumer_to_producer',operation=edge['operation'],fact_refs=edge['fact_refs'],source=edge)
        ref=identifier('i4-operational-edge-',body);inputs['refs'][ref]=body
        inputs['contexts'][producer]=dict(producer_key=producer,consumer_key=consumer,phase='POST',direction='consumer_to_producer',
            operation=edge['operation'],producer_local_typed=True,consumer_symptom_only=True,edge_ref=ref,refs=sorted(set(edge['fact_refs']+[ref])))
        for o in observations:
            if set(o['source_fact_refs']) & set(edge['fact_refs']):
                inputs['entities'][producer]['derived_refs'].append(o['observation_id'])
        inputs['entities'][producer]['fact_refs']+=edge['fact_refs']
    for q in a['source_qa']:
        ref='source:'+q['source_alias']; inputs['refs'][ref]=q
        inputs['source_qa'].append(dict(**q,audit_refs=[ref]))
    for e in inputs['entities'].values():
        for field in ('evaluation_refs','qa_refs','fact_refs','derived_refs','basis_refs','quality_flags','reasons'):
            e[field]=sorted(set(e[field]))
    inputs['capabilities']={k:tuple(sorted(v)) for k,v in capabilities.items()}
    inputs['provenance']=dict(inputs['provenance'],mode='i4_multimodal',multimodal_sidecar_sha256=document['analytical_sha256'])
    inputs['observation_count']=len(catalog.document['facts'])
    return inputs,observations,metric_findings


def evaluate_multimodal_v2(facts, extraction_audit, manifest_bytes, sidecar, configuration, units_context):
    config=validate_multimodal_configuration(configuration)
    catalog=validate_catalog(facts,extraction_audit,manifest_bytes)
    inputs,observations,metric_findings=multimodal_inputs(catalog,sidecar,config,units_context)
    decision=_compute(inputs,RankingPolicyV2.from_dict(config['ranking']),{})
    diagnosis=_mirror(decision)
    extra=sidecar.document['analytical']
    findings=signed_document(dict(version=VERSION,metrics=metric_findings,evaluations=extra['evaluations'],
        findings=metric_findings['findings']+[f for f in extra['evaluations'] if f['status']=='triggered'],
        invalidations=extra['invalidations'],source_qa=extra['source_qa']),'multimodal-findings-')
    package,audit=export_evidence_v2(catalog,observations,findings['findings'],decision,inputs['refs'],config['export'])
    for binding in audit['bindings']:
        for key,context in inputs['contexts'].items():
            edge=inputs['refs'][context['edge_ref']]
            if set(edge['fact_refs']) & set(binding['fact_refs']):
                binding['roles']=sorted(set(binding['roles'])|{'score_support'})
                binding['component_refs']=sorted(set(binding['component_refs'])|{'D'})
                binding['represented_refs']=sorted(set(binding['represented_refs'])|set(context['refs']))
                binding.setdefault('component_assignments',[]).append(dict(candidate_id=key,component='D'))
                binding.setdefault('context_documents',{})[context['edge_ref']]=edge
    represented={r for b in audit['bindings'] for r in b['represented_refs']}
    require(all(set(c['refs'])<=represented for c in inputs['contexts'].values()),'EXPORT_PREMISES_INCOMPLETE_V2')
    objects=dict(facts=catalog.document,extraction_audit=catalog.audit,series_observations_v2=sidecar.document,
        heuristic_findings_v2=findings,ranking_decision_v2=decision.document,diagnosis_v2=diagnosis.document,
        evidence_package=package,evidence_audit_v2=audit)
    require(set(decision.document['analytical']['required_reference_ids'])<=set(inputs['refs']),'I4_REFERENCE_CLOSURE')
    objects['cross_reference_audit_v2']=dict(version=TRANSPORT_VERSION,status='PASS',all_references_resolve=True,
        all_ranked_support_exported=True,selection_matches=True,evidence_count=len(package['evidences']),
        analytical_sha256=digest({k:v for k,v in objects.items() if k!='extraction_audit'}))
    for name,value in objects.items():
        if name not in ('facts','extraction_audit'):
            validate_multimodal_schema(name+'.json',value)
    return PipelineResultV2(canonical(objects))


def validate_multimodal_pipeline(objects, manifest_bytes, configuration, units_context):
    expected=evaluate_multimodal_v2(objects['facts'],objects['extraction_audit'],manifest_bytes,
        MetricsSidecar(canonical(objects['series_observations_v2'])),configuration,units_context).document
    require({k:v for k,v in objects.items() if k!='run_report_v2'}==expected,'I4_PIPELINE_REPLAY')


I4_SCHEMA=json.loads(files('rca_b0').joinpath('resources/v2-multimodal.schema.json').read_bytes())
Draft202012Validator.check_schema(I4_SCHEMA)


def validate_multimodal_schema(name, document):
    if name in ('series_observations_v2.json','heuristic_findings_v2.json'):
        key='observations' if name=='series_observations_v2.json' else 'findings'
        schema=dict(I4_SCHEMA,**{'$ref':'#/$defs/'+key})
        require(not list(Draft202012Validator(schema).iter_errors(document)),'I4_SCHEMA_INVALID')
        verify_signed(document,'multimodal-sidecar-' if key=='observations' else 'multimodal-findings-')
    else:
        validate_schema(name,document)


class MultimodalEngine(MetricsEngine):
    mode='multimodal'
    version=VERSION
    schema_sha256=digest([SCHEMA,I4_SCHEMA])
    configuration=staticmethod(validate_multimodal_configuration)
    build=staticmethod(build_multimodal_sidecar)
    evaluate=staticmethod(evaluate_multimodal_v2)
    validate=staticmethod(validate_multimodal_pipeline)
    schema=staticmethod(validate_multimodal_schema)

    @staticmethod
    def code_hash():
        return digest([MetricsEngine.code_hash(),[(name,hashlib.sha256(files('rca_b0.v2').joinpath(name).read_bytes()).hexdigest())
            for name in ('multimodal.py','multimodal_pipeline.py','multimodal_cli.py')]])
