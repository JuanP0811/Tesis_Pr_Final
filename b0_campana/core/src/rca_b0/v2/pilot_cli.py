"""I5-A separately authorized, read-only pilot entrypoint. Never calls a synthetic CLI."""
import argparse
import hashlib
from importlib.resources import files
import json
import os
import re
from pathlib import Path
import shutil
import sys
import time
import uuid
from importlib.metadata import version as package_version

from jsonschema import Draft202012Validator

from ..access import BundleAccess, check_chain
from ..contracts import strict_json, validate_manifest
from ..errors import BundleError
from ..extraction import extract_bundle, memory_counters
from ..fact_catalog import validate_catalog
from ..final_contracts import encode, extraction_config
from ..publishing import _commit, prepare_destination, root_path, safe_read
from ..rule_models import digest, require
from .contracts import ARTIFACTS, PUBLIC_SCHEMA, PUBLIC_SCHEMA_SHA256
from .multimodal_pipeline import validate_multimodal_schema
from .pilot_engine import configuration, build_approved_view, evaluate_approved_view, validate_approved_view, envelope
from .pilot_guard import install_guard
from .pilot_transport import VERSION, PilotPermit, prepare_snapshot, read_json, sha
from .units import UnitsContext

PILOT_SCHEMA=json.loads(files('rca_b0').joinpath('resources/v2-pilot.schema.json').read_bytes())
Draft202012Validator.check_schema(PILOT_SCHEMA)


def validate_envelope(name,document):
    schema=PUBLIC_SCHEMA if name=='evidence_package' else PILOT_SCHEMA
    require(not list(Draft202012Validator(schema).iter_errors(document)),'PILOT_SCHEMA')


def prepare_pilot_destination(output_root,read_only_roots):
    """Keep output guards; approved historical roots are protection paths, not synthetic inputs."""
    out=root_path(output_root)
    require(re.fullmatch(r'[A-Za-z0-9_-]{1,80}',out.name),'OUTPUT_NAME')
    for source in read_only_roots:
        source=Path(os.path.abspath(source))
        require(not (out==source or out.is_relative_to(source) or source.is_relative_to(out)),'OUTPUT_OVERLAPS_INPUT')
    require(not out.exists(),'OUTPUT_ALREADY_EXISTS')
    require(out.parent.is_dir(),'OUTPUT_PARENT_MISSING')
    check_chain(out.parent)
    return out


def _publish(output,staging,objects,limits,validate,checkpoint):
    require(set(n+'.json' for n in objects)==ARTIFACTS,'PILOT_ARTIFACT_SET')
    payloads={n+'.json':encode(v) for n,v in objects.items()}
    require(all(len(b)<=limits['max_artifact_bytes'] for b in payloads.values()),'PILOT_ARTIFACT_LIMIT')
    manifest=dict(completion_version=VERSION,files={n:dict(bytes=len(b),sha256=sha(b)) for n,b in sorted(payloads.items())})
    raw=encode(manifest); marker=(sha(raw)+'\n').encode()
    require(sum(map(len,payloads.values()))+len(raw)+len(marker)<=limits['max_output_bytes'],'PILOT_OUTPUT_LIMIT')
    created=False
    try:
        staging.mkdir();created=True
        for n,b in sorted(payloads.items()):
            checkpoint()
            with (staging/n).open('xb') as stream:
                stream.write(b);stream.flush();os.fsync(stream.fileno())
        decoded={n[:-5]:read_json(safe_read(staging/n,limits['max_artifact_bytes'],sha(b)),limits['max_artifact_bytes']) for n,b in payloads.items()}
        validate(decoded)
        for n,b in [('completion_manifest.json',raw),('COMPLETED',marker)]:
            with (staging/n).open('xb') as stream:
                stream.write(b);stream.flush();os.fsync(stream.fileno())
        checkpoint();_commit(staging,output)
    except BaseException:
        if created:shutil.rmtree(staging,ignore_errors=True)
        raise
    return manifest


def verify_pilot_publication(output,*,maximum=268435456):
    root=Path(output)
    raw=safe_read(root/'completion_manifest.json',1048576)
    require(safe_read(root/'COMPLETED',65)==(sha(raw)+'\n').encode(),'PILOT_COMPLETION_MARKER')
    manifest=read_json(raw,1048576)
    require(manifest['completion_version']==VERSION and set(manifest['files'])==ARTIFACTS,'PILOT_COMPLETION')
    purposes=set(); payloads=[]
    for name,entry in manifest['files'].items():
        require(type(entry['bytes']) is int and 0<entry['bytes']<=maximum,'PILOT_COMPLETION_SIZE')
        value=safe_read(root/name,entry['bytes'],entry['sha256'])
        require(len(value)==entry['bytes'],'PILOT_COMPLETION_SIZE')
        document=read_json(value,maximum)
        validate_envelope(name[:-5],document)
        if name!='evidence_package.json':purposes.add(document['purpose'])
        payloads.append(value)
    require(len(purposes)==1,'PILOT_PURPOSE')
    if purposes=={'campaign_evaluation'}:
        require(all(b'development_integration' not in value for value in payloads),'PILOT_PURPOSE')
    return manifest


def run_pilot(permit,job_root,output_root,registry_bytes,operational_bytes,*,integration_pilot,guard=True):
    require(integration_pilot is True and isinstance(permit,PilotPermit),'PILOT_AUTHORIZATION_REQUIRED')
    p=permit.document
    purpose=p.get('purpose','development_integration')
    campaign=purpose=='campaign_evaluation'
    require(guard or p['data_kind']=='synthetic_structure','PILOT_HISTORICAL_GUARD_REQUIRED')
    units=UnitsContext.from_bytes(registry_bytes,operational_bytes)
    job=root_path(job_root);out=prepare_pilot_destination(output_root,(Path(p['approved_root']),job))
    require(not job.exists() and job.parent.is_dir(),'PILOT_NEW_JOB_ROOT_REQUIRED')
    job.mkdir()
    staging=out.parent/('.pilot-'+uuid.uuid4().hex)
    approved=Path(p['approved_root'])
    control=dict(network='not_installed_in_test_only',os_security_boundary_verified=False)
    # Resolve installed distribution metadata before restricting discovery. The
    # factual extractor subsequently uses the already cached package metadata.
    environment={n:package_version(n) for n in ('numpy','pandas','pyarrow','jsonschema')}
    if guard:
        control=install_guard(read_files=[approved/p['manifest_file']]+[approved/r['file'] for r in p['sources'].values()],
            read_roots=[Path(__file__).resolve().parents[1],Path(sys.prefix),Path(sys.base_prefix)],
            write_roots=[job,out,staging])
    start,cpu=time.monotonic(),time.process_time()
    def checkpoint():
        require(time.monotonic()-start<=p['limits']['max_wall_seconds'],'PILOT_TIME_LIMIT')
    receipt=prepare_snapshot(permit,job/'neutral_snapshot',checkpoint)
    snapshot=job/'neutral_snapshot'
    raw_manifest=(snapshot/'run_manifest.json').read_bytes()
    manifest=validate_manifest(strict_json(raw_manifest))
    config=configuration()
    # These are technical transport budgets, not detector/scoring parameters.
    config['export']['max_wall_seconds']=min(600,p['limits']['max_wall_seconds'])
    before=time.monotonic()
    facts,audit=extract_bundle(snapshot,config=extraction_config(config['extraction']))
    first_seconds=time.monotonic()-before
    catalog=validate_catalog(facts,audit,raw_manifest)
    before=time.monotonic()
    sidecar=build_approved_view(BundleAccess(snapshot),manifest,catalog,config,units,checkpoint,
        approved_snapshot_sha256=receipt['snapshot_manifest_sha256'])
    second_seconds=time.monotonic()-before
    checkpoint()
    objects=evaluate_approved_view(facts,audit,raw_manifest,sidecar,config,units)
    decision=objects['ranking_decision_v2']['analytical']
    outcome='EMPATE' if decision['abstention_reason']=='TOP_PRIORITY_TIE' else 'NO_EVIDENCIA_UTILIZABLE' if not decision['ranked_candidates'] else 'EXITO_TECNICO'
    provenance=dict(authorization_sha256=digest(p),original_manifest_sha256=p['manifest_sha256'],
        snapshot_manifest_sha256=receipt['snapshot_manifest_sha256'],source_adapter_receipt=receipt,
        parameters_status='fixture_defined_not_calibrated',units_context_sha256=units.sha256,
        excluded_from_reserved=p['excluded_from_reserved'],source_data_kind=p['data_kind'],
        legacy_view_note='Frozen contract enums describe compatibility format only, never the input data origin')
    if campaign:provenance['campaign_scope_sha256']=digest(p)
    def wrap(name,view):
        result=envelope(name,view,provenance)
        if campaign and name!='evidence_package':result['purpose']='campaign_evaluation'
        return result
    wrapped={n:wrap(n,v) for n,v in objects.items()}
    report=dict(version=VERSION,input_origin='authorized_neutral_pilot',purpose=purpose,case_id=p['case_id'],
        outcome=outcome,controls=control,authorization=p,source_adapter_receipt=receipt,
        first_pass_wall_seconds=first_seconds,second_pass_wall_seconds=second_seconds,
        wall_seconds_precommit=time.monotonic()-start,cpu_seconds_precommit=time.process_time()-cpu,
        memory=memory_counters(),second_pass_audit=sidecar.document['audit'],
        environment=environment,
        policy_parameter_snapshot=dict(detector=config['detector'],ranking=config['ranking']),
        numerical_policy_status='original_fixture_parameters_not_approved_or_calibrated',
        analytical_sha256=objects['cross_reference_audit_v2']['analytical_sha256'],
        public_evidence_schema_sha256=PUBLIC_SCHEMA_SHA256,
        outputs={n+'.json':sha(encode(v)) for n,v in wrapped.items()})
    wrapped['run_report_v2']=wrap('run_report_v2',report)
    if campaign:require(b'development_integration' not in encode(wrapped),'PILOT_PURPOSE')
    def validate(decoded):
        for n,v in decoded.items():validate_envelope(n,v)
        views={n:(v if n=='evidence_package' else v['frozen_contract_view']) for n,v in decoded.items() if n!='run_report_v2'}
        for n,v in views.items():
            if n not in ('facts','extraction_audit'):validate_multimodal_schema(n+'.json',v)
        validate_approved_view(views,raw_manifest,config,units)
        require(decoded==wrapped,'PILOT_EXACT_REPLAY')
    manifest_out=_publish(out,staging,wrapped,p['limits'],validate,checkpoint)
    return dict(status='I5A_COMPATIBLE_PILOT',case_id=p['case_id'],outcome=outcome,
        completion_manifest_sha256=sha(encode(manifest_out)),ranking_candidates=len(decision['ranked_candidates']),
        selected_service=decision['selected_service'],abstention_reason=decision['abstention_reason'],
        wall_seconds_end_to_end=time.monotonic()-start,cpu_seconds_end_to_end=time.process_time()-cpu,
        input_origin='authorized_neutral_pilot',output_root=str(out))


def main(argv=None):
    parser=argparse.ArgumentParser(prog='python -m rca_b0.v2.pilot_cli')
    sub=parser.add_subparsers(dest='operation',required=True);run=sub.add_parser('run')
    for name in ('permit','job-root','output-root','units-registry','operational-units'):
        run.add_argument('--'+name,required=True)
    run.add_argument('--integration-pilot',action='store_true',required=True)
    args=parser.parse_args(argv)
    try:
        permit=PilotPermit.from_document(read_json(safe_read(Path(args.permit).absolute(),1048576),1048576))
        registry=safe_read(Path(args.units_registry).absolute(),1048576)
        operational=safe_read(Path(args.operational_units).absolute(),1048576)
        result=run_pilot(permit,args.job_root,args.output_root,registry,operational,integration_pilot=args.integration_pilot)
    except (BundleError,PermissionError,ValueError,TypeError) as exc:
        code=exc.code if isinstance(exc,BundleError) else type(exc).__name__
        print(json.dumps(dict(status='ERROR_TECNICO',code=code,input_origin='authorized_neutral_pilot')),file=sys.stderr);return 2
    except (MemoryError,KeyboardInterrupt):
        print(json.dumps(dict(status='ERROR_TECNICO',code='PILOT_RESOURCE_OR_CANCELLED')),file=sys.stderr);return 3
    except Exception as exc:
        print(json.dumps(dict(status='ERROR_TECNICO',code='PILOT_INTERNAL_'+type(exc).__name__)),file=sys.stderr);return 3
    print(json.dumps(result,ensure_ascii=False,allow_nan=False));return 0


if __name__=='__main__':
    sys.exit(main())
