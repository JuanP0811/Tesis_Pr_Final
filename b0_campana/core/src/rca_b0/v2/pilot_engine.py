"""I5-A authorized domain adapter over frozen numerical/producers code.

The historical data origin is carried by the pilot envelope. Frozen I1-I4 DTOs
retain their original contract tags inside an explicitly labelled compatibility
view; they are not a claim that historical observations are artificial. Neither
synthetic CLI is called and no global/module guard is changed.
"""
from dataclasses import asdict
import json
import types

from ..adapters.tabular_offline import normalize
from ..ingestion import read_authorized_batches
from ..metrics import extract_metrics
from ..models import canonical
from ..rule_models import digest, require
from .models import DetectorPolicy, ReadLimits, NativeComparisonBasis, MetricsSidecar, signed_document
from .multimodal import build_multimodal_sidecar
from .multimodal_pipeline import evaluate_multimodal_v2, validate_multimodal_pipeline
from .observations import metric_groups, _series
from .ranking_models import RankingPolicyV2
from .pilot_transport import VERSION


def configuration():
    from ..models import ExtractionConfig
    return dict(version='2.0.0-i4',mode='multimodal',purpose='synthetic_only',approval_status='fixture_defined',
        extraction=asdict(ExtractionConfig()),detector=DetectorPolicy().to_dict(),ranking=RankingPolicyV2().to_dict(),
        read_limits=asdict(ReadLimits()),export=dict(max_evidences=100000,max_artifact_bytes=1048576,
            max_output_bytes=8000000,max_wall_seconds=600,budget_failure_policy='abort_without_changing_decision'),
        identity_bindings=[],multimodal=dict(failure_contracts=[],dependency_contracts=[]))


def build_approved_view(access,manifest,catalog,config,units,checkpoint,*,approved_snapshot_sha256):
    """Inject only the authorized Metrics reader, never a detector or guard bypass."""
    require(catalog.document['manifest_sha256']==approved_snapshot_sha256,'PILOT_SNAPSHOT_BINDING')
    def authorized_metrics(access,manifest,catalog,policy,limits,checkpoint,*,units_context):
        require(catalog.document['manifest_sha256']==approved_snapshot_sha256,'PILOT_SNAPSHOT_BINDING')
        require(access.manifest_bytes()==catalog.manifest_bytes,'PILOT_INPUT_CHANGED')
        access.authorize(manifest);series=[];audits=[];reads=[];qa=[]
        first=sum(s.get('reading',{}).get('compressed_snapshot_bytes',0) for s in catalog.audit['sources'])
        remaining=min(limits.max_second_pass_bytes,manifest.data['technical_limits']['max_input_bytes'])
        for desc in manifest.data['sources']:
            if desc['source']!='metrics':continue
            qa.append(dict(source='metrics',source_alias=desc['alias'],availability=desc['availability']))
            if desc['availability']['status'] not in ('available','partial'):continue
            checkpoint()
            table,consumed,reading=read_authorized_batches(access,desc,min(remaining,limits.max_total_read_bytes-first),
                limits.max_rows_per_source,limits.batch_rows,limits.max_decoded_bytes)
            remaining-=consumed
            frame=normalize(table,desc,manifest,catalog.document['manifest_sha256'],catalog.document['semantic_config_sha256'])
            actual,_,_=extract_metrics(frame,None)
            expected=[f for f in catalog.document['facts'] if f['source_alias']==desc['alias']]
            require(digest(sorted(actual,key=lambda f:f['fact_id']))==digest(sorted(expected,key=lambda f:f['fact_id'])),'PILOT_FACT_SOURCE_MISMATCH')
            for key,parts in metric_groups(catalog).items():
                row,audit=_series(key,parts,frame,policy,units_context,NativeComparisonBasis(),None,limits,checkpoint)
                series.append(row);audits.append(audit)
            reads.append(dict(source_alias=desc['alias'],source_sha256=desc['sha256'],compressed_bytes=consumed,rows=len(frame.data),reading=reading))
            del frame,table,actual
        analytical=dict(version='2.0.0-draft.1',manifest_sha256=catalog.document['manifest_sha256'],catalog_sha256=catalog.catalog_sha256,
            policy_sha256=digest(policy.to_dict()),units_context_sha256=units_context.sha256,
            series=sorted(series,key=lambda r:r['comparison_key']),source_qa=qa)
        # This is a legacy schema view used only by pure frozen validators below.
        # Actual execution origin is never inferred from this inherited enum.
        audit=dict(input_origin='synthetic',contract_projection='legacy_enum_not_execution_origin',
            authorized_snapshot_sha256=approved_snapshot_sha256,limits=asdict(limits),
            first_pass_compressed_bytes=first,second_pass_compressed_bytes=sum(r['compressed_bytes'] for r in reads),
            sources=reads,series=audits,isolation='OS_ISOLATION_NOT_VERIFIED',transformations_do_not_activate_historical_registries=True)
        return MetricsSidecar(canonical(signed_document(dict(analytical=analytical,audit=audit),'sidecar-')))
    # Local dependency composition of an immutable, pinned function body. No
    # monkeypatch of the original module or changes to its accepted entrypoints.
    namespace=dict(build_multimodal_sidecar.__globals__,build_sidecar_v2=authorized_metrics)
    builder=types.FunctionType(build_multimodal_sidecar.__code__,namespace,'build_authorized_multimodal_view',build_multimodal_sidecar.__defaults__)
    return builder(access,manifest,catalog,config,units,checkpoint)


def evaluate_approved_view(facts,audit,manifest_bytes,sidecar,config,units):
    """Use the exact frozen producer/scoring/replay code, with original parameters."""
    return evaluate_multimodal_v2(facts,audit,manifest_bytes,sidecar,config,units).document


def validate_approved_view(objects,manifest_bytes,config,units):
    validate_multimodal_pipeline(objects,manifest_bytes,config,units)


def envelope(name,view,provenance):
    if name=='evidence_package':
        return view  # Exact public schema, with original/normalized binding in audit.
    return dict(pilot_format_version=VERSION,input_origin='authorized_neutral_pilot',
        purpose='development_integration_not_reserved_evaluation',artifact_name=name,
        frozen_view_semantics='I1_I4_contract_tags_not_actual_data_origin',
        provenance=provenance,frozen_contract_view=view)
