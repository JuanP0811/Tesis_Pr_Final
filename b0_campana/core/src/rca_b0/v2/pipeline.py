"""I3 pure Metrics integration and independent structural/semantic validation."""
from dataclasses import dataclass
import json

from ..fact_catalog import validate_catalog
from ..models import canonical
from ..rule_models import digest, require
from .contracts import VERSION, bindings, validate_configuration, validate_schema
from .detectors import evaluate_findings_v2
from .diagnosis import build_diagnosis_v2
from .export import export_evidence_v2
from .models import DetectorPolicy, MetricsSidecar
from .ranking import _adapt_i1, rank_v2
from .ranking_models import RankingPolicyV2


@dataclass(frozen=True)
class PipelineResultV2:
    document_json: str

    @property
    def document(self):
        return json.loads(self.document_json)


def finish_outputs(catalog, sidecar_document, findings, decision, diagnosis, view, export):
    package,audit = export_evidence_v2(catalog,view['observations'],view['findings'],decision,view['refs'],export)
    a = decision.document['analytical']
    require(set(a['required_reference_ids']) <= set(view['refs']),'V2_CROSS_REFERENCE')
    require(diagnosis.document['analytical']['selected_service']==a['selected_service'],'V2_DIAGNOSIS_MISMATCH')
    objects = dict(facts=catalog.document,extraction_audit=catalog.audit,series_observations_v2=sidecar_document,
        heuristic_findings_v2=findings,ranking_decision_v2=decision.document,diagnosis_v2=diagnosis.document,
        evidence_package=package,evidence_audit_v2=audit)
    analytical_sha = digest({k:v for k,v in objects.items() if k!='extraction_audit'})
    objects['cross_reference_audit_v2'] = dict(version=VERSION,status='PASS',all_references_resolve=True,
        all_ranked_support_exported=True,selection_matches=True,evidence_count=len(package['evidences']),analytical_sha256=analytical_sha)
    return objects


def evaluate_pipeline_v2(facts, extraction_audit, manifest_bytes, sidecar, configuration, units_context):
    config = validate_configuration(configuration)
    catalog = validate_catalog(facts,extraction_audit,manifest_bytes)
    detector,ranking = DetectorPolicy.from_dict(config['detector']),RankingPolicyV2.from_dict(config['ranking'])
    identities = bindings(config)
    findings = evaluate_findings_v2(catalog,sidecar,units_context,detector)
    deps = dict(units_context=units_context,detector_policy=detector,identity_bindings=identities)
    decision = rank_v2(catalog,sidecar,findings,ranking,**deps)
    diagnosis = build_diagnosis_v2(decision,catalog,sidecar,findings,ranking,**deps)
    inputs = _adapt_i1(catalog,sidecar,findings,units_context,detector,ranking,identities)
    view = dict(observations=sidecar.document['analytical']['series'],findings=findings['findings'],refs=inputs['refs'])
    objects = finish_outputs(catalog,sidecar.document,findings,decision,diagnosis,view,config['export'])
    for name,obj in objects.items():
        if name not in ('facts','extraction_audit'):
            validate_schema(name+'.json',obj)
    return PipelineResultV2(canonical(objects))


def validate_pipeline_v2(objects, manifest_bytes, configuration, units_context):
    expected = evaluate_pipeline_v2(objects['facts'],objects['extraction_audit'],manifest_bytes,
        MetricsSidecar(canonical(objects['series_observations_v2'])),configuration,units_context).document
    actual = {k:v for k,v in objects.items() if k!='run_report_v2'}
    require(actual==expected,'V2_PIPELINE_REPLAY')
