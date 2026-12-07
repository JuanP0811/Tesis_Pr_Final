"""I3 separate structural schemas, frozen synthetic config and code provenance."""
from dataclasses import asdict
import hashlib
from importlib.resources import files
import json

from jsonschema import Draft202012Validator

from ..contracts import reject_private_metadata
from ..final_contracts import PUBLIC_SCHEMA, PUBLIC_SCHEMA_SHA256, encode, extraction_config, ensure_public_schema
from ..rule_models import digest, require
from .models import DetectorPolicy, ReadLimits
from .ranking_models import RankingPolicyV2, IdentityBindingV2

VERSION = '2.0.0-i3'
SCHEMA = json.loads(files('rca_b0').joinpath('resources/v2-pipeline.schema.json').read_bytes())
Draft202012Validator.check_schema(SCHEMA)
SCHEMA_SHA256 = digest(SCHEMA)
ARTIFACTS = frozenset({'facts.json','extraction_audit.json','series_observations_v2.json',
    'heuristic_findings_v2.json','ranking_decision_v2.json','diagnosis_v2.json','evidence_package.json',
    'evidence_audit_v2.json','cross_reference_audit_v2.json','run_report_v2.json'})
NAMES = {'series_observations_v2.json':'observations','heuristic_findings_v2.json':'findings',
    'ranking_decision_v2.json':'ranking','diagnosis_v2.json':'diagnosis','evidence_audit_v2.json':'evidence_audit',
    'cross_reference_audit_v2.json':'cross_reference','run_report_v2.json':'run_report'}


def validate_schema(name, document):
    schema = dict(SCHEMA, **{'$ref':'#/$defs/'+NAMES[name]}) if name in NAMES else PUBLIC_SCHEMA
    require(name in NAMES or name=='evidence_package.json','V2_SCHEMA_NAME')
    require(not list(Draft202012Validator(schema).iter_errors(document)),'V2_SCHEMA_INVALID')
    encode(document)


def export_policy(doc):
    require(type(doc) is dict and set(doc)=={'max_evidences','max_artifact_bytes','max_output_bytes',
        'max_wall_seconds','budget_failure_policy'},'V2_EXPORT_CONFIG')
    require(all(type(doc[k]) is int and doc[k]>0 for k in ('max_artifact_bytes','max_output_bytes','max_wall_seconds')) and
        type(doc['max_evidences']) is int and doc['max_evidences']>=0 and doc['max_artifact_bytes']<=1048576 and
        doc['budget_failure_policy']=='abort_without_changing_decision','V2_EXPORT_CONFIG')
    return dict(doc)


def validate_configuration(doc):
    require(type(doc) is dict and set(doc)=={'version','mode','purpose','approval_status','extraction',
        'detector','ranking','read_limits','export','identity_bindings'},'V2_CONFIG')
    reject_private_metadata(doc)
    require(doc['version']==VERSION and doc['mode']=='metrics' and doc['purpose']=='synthetic_only' and
        doc['approval_status']=='fixture_defined','V2_SYNTHETIC_ONLY_REQUIRED')
    extraction_config(doc['extraction'])
    DetectorPolicy.from_dict(doc['detector'])
    RankingPolicyV2.from_dict(doc['ranking'])
    require(set(doc['read_limits'])==set(asdict(ReadLimits())),'V2_LIMIT_CONFIG')
    ReadLimits(**doc['read_limits']).validate()
    export_policy(doc['export'])
    require(type(doc['identity_bindings']) is list,'V2_CONFIG')
    for b in bindings(doc):
        b.to_dict()
    return json.loads(encode(doc))


def bindings(config):
    return tuple(IdentityBindingV2(**(dict(b)|{'member_keys':tuple(b['member_keys'])})) for b in config['identity_bindings'])


def code_hash():
    names=('contracts.py','export.py','pipeline.py','launcher.py','publishing.py','__main__.py',
           'models.py','observations.py','detectors.py','ranking.py','ranking_models.py','aggregation.py','diagnosis.py','units.py')
    return digest([(n,hashlib.sha256(files('rca_b0.v2').joinpath(n).read_bytes()).hexdigest()) for n in names])
