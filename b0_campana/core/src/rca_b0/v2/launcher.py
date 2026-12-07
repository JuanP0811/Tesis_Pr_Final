"""I3 synthetic-only launcher with pinned config/units and measured second pass."""
from dataclasses import asdict
import hashlib
import time

from ..access import BundleAccess
from ..contracts import strict_json, validate_manifest
from ..errors import BundleError
from ..extraction import extract_bundle, memory_counters
from ..fact_catalog import validate_catalog
from ..final_contracts import encode, extraction_config
from ..publishing import prepare_destination, root_path, safe_read
from ..rule_models import digest, require
from .contracts import (VERSION, SCHEMA_SHA256, code_hash, validate_configuration, validate_schema)
from .models import DetectorPolicy, ReadLimits
from .observations import build_sidecar_v2
from .pipeline import evaluate_pipeline_v2, validate_pipeline_v2
from .publishing import publish_v2
from .units import UnitsContext

CONFIG_FILES = {'execution.json','units_registry.v1.json','operational_units.v2.json'}


class MetricsEngine:
    mode = 'metrics'
    version = VERSION
    schema_sha256 = SCHEMA_SHA256
    configuration = staticmethod(validate_configuration)
    evaluate = staticmethod(evaluate_pipeline_v2)
    validate = staticmethod(validate_pipeline_v2)
    schema = staticmethod(validate_schema)
    code_hash = staticmethod(code_hash)

    @staticmethod
    def build(access, manifest, catalog, config, units, checkpoint):
        return build_sidecar_v2(access,manifest,catalog,DetectorPolicy.from_dict(config['detector']),
            ReadLimits(**config['read_limits']),checkpoint,units_context=units)


def _run(input_root, configuration_root, output_root, *, synthetic_only, engine, cancelled=None):
    require(synthetic_only is True,'V2_SYNTHETIC_ONLY_REQUIRED')
    start,cpu_start = time.monotonic(),time.process_time()
    source,settings = root_path(input_root),root_path(configuration_root)
    prepare_destination(output_root,(source,settings))
    BundleAccess(settings)
    index = strict_json(safe_read(settings/'configuration_manifest.json',1048576))
    require(set(index)=={'version','mode','purpose','input_origin','manifest_sha256','files'} and
        index['version']==VERSION and index['mode']==engine.mode and index['purpose']=='synthetic_only' and
        index['input_origin']=='synthetic' and set(index['files'])==CONFIG_FILES,'V2_CONFIGURATION_ALLOWLIST')
    raw = {n:safe_read(settings/n,1048576,index['files'][n]) for n in sorted(CONFIG_FILES)}
    config = engine.configuration(strict_json(raw['execution.json']))
    units = UnitsContext.from_bytes(raw['units_registry.v1.json'],raw['operational_units.v2.json'])
    access = BundleAccess(source)
    manifest_raw = access.manifest_bytes()
    require(hashlib.sha256(manifest_raw).hexdigest()==index['manifest_sha256'],'V2_MANIFEST_HASH')
    manifest = validate_manifest(strict_json(manifest_raw))
    limit = min(config['export']['max_wall_seconds'],manifest.data['technical_limits']['max_wall_seconds'])
    def checkpoint():
        require(time.monotonic()-start<=limit,'V2_TIME_LIMIT')
        require(cancelled is None or not cancelled(),'V2_CANCELLED')
    checkpoint()
    facts,audit = extract_bundle(source,config=extraction_config(config['extraction']))
    require(facts['manifest_sha256']==index['manifest_sha256'],'V2_INPUT_CHANGED')
    catalog = validate_catalog(facts,audit,manifest_raw)
    before_second = time.monotonic()
    sidecar = engine.build(access,manifest,catalog,config,units,checkpoint)
    second_seconds = time.monotonic()-before_second
    checkpoint()
    objects = engine.evaluate(facts,audit,manifest_raw,sidecar,config,units).document
    payloads = {n+'.json':encode(obj) for n,obj in objects.items()}
    resources = dict(wall_seconds_precommit=time.monotonic()-start,cpu_seconds_precommit=time.process_time()-cpu_start,
        second_pass_wall_seconds=second_seconds,memory=memory_counters(),measurement_scope='preflight_to_report_before_commit',
        monetary_cost=None)
    reads = dict(first_pass_compressed_bytes=sum(s.get('reading',{}).get('compressed_snapshot_bytes',0) for s in audit['sources']),
        metrics_second_pass_compressed_bytes=sidecar.document['audit'].get('second_pass_compressed_bytes',0),
        second_pass=sidecar.document['audit'])
    report = dict(version=VERSION,mode=engine.mode,purpose='synthetic_only',approval_status='fixture_defined',
        status='completed' if objects['diagnosis_v2']['analytical']['selected_service'] else 'completed_with_abstention',
        versions=dict(pipeline=engine.version,extractor=facts['extractor_version'],ranking='2.0.0-i2'),
        manifest_sha256=facts['manifest_sha256'],configuration_sha256=digest(index),schema_sha256=engine.schema_sha256,
        code_sha256=engine.code_hash(),analytical_sha256=objects['cross_reference_audit_v2']['analytical_sha256'],
        resources=resources,reads=reads,outputs={n:hashlib.sha256(b).hexdigest() for n,b in sorted(payloads.items())},
        configuration=config,unit_inputs={n:index['files'][n] for n in CONFIG_FILES if n!='execution.json'},
        warnings=['OS_ISOLATION_NOT_VERIFIED','FIXTURE_PARAMETERS_NOT_CALIBRATED'],llm_calls=0,llm_tokens=0)
    engine.schema('run_report_v2.json',report)
    payloads['run_report_v2.json'] = encode(report)
    def validate(decoded):
        require(set(decoded)==set(payloads),'V2_PUBLICATION_SET')
        for n,obj in decoded.items():
            if n not in ('facts.json','extraction_audit.json'):
                engine.schema(n,obj)
        plain = {n[:-5]:v for n,v in decoded.items()}
        engine.validate(plain,manifest_raw,config,units)
        require(plain['run_report_v2']==report and plain['run_report_v2']['outputs']==
            {n:hashlib.sha256(encode(v)).hexdigest() for n,v in decoded.items() if n!='run_report_v2.json'},'V2_RUN_REPORT_REPLAY')
    receipt = publish_v2(output_root,payloads,config['export'],protected_roots=(source,settings),checkpoint=checkpoint,validate=validate)
    return dict(**receipt,mode=engine.mode,analytical_sha256=report['analytical_sha256'],
        selected_service=objects['diagnosis_v2']['analytical']['selected_service'],
        wall_seconds_end_to_end=time.monotonic()-start,cpu_seconds_end_to_end=time.process_time()-cpu_start,
        isolation='OS_ISOLATION_NOT_VERIFIED')


def run_pipeline_v2(input_root, configuration_root, output_root, *, synthetic_only, cancelled=None):
    return _run(input_root,configuration_root,output_root,synthetic_only=synthetic_only,engine=MetricsEngine(),cancelled=cancelled)
