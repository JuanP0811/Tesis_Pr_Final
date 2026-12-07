"""Fixed package contracts and pure P7.3 configuration/serialization checks."""
from dataclasses import asdict
import hashlib
from importlib.resources import files
import json

from jsonschema import Draft202012Validator
from referencing import Registry, Resource

from .contracts import reject_private_metadata
from .errors import BundleError
from .models import ExtractionConfig, LogProfile, TraceProfile, canonical
from .ranking import DECISION_SCHEMA
from .rule_models import clone, digest, finite, integer, require

PIPELINE_VERSION = '0.1.0-p73'
PUBLIC_SCHEMA_SHA256 = '87b773de79495f93a1c03f868e7ee3fd6a088a7aa2364fe2c39e76a7d64ff1bf'


def verify_public_schema_bytes(raw):
    require(hashlib.sha256(raw).hexdigest() == PUBLIC_SCHEMA_SHA256, 'PUBLIC_SCHEMA_HASH_MISMATCH')
    schema = json.loads(raw)
    Draft202012Validator.check_schema(schema)
    return schema


try:
    PUBLIC_SCHEMA_BYTES = files('rca_b0').joinpath('resources/evidence-package.schema.json').read_bytes()
except FileNotFoundError:
    PUBLIC_SCHEMA_BYTES = None
PUBLIC_SCHEMA = verify_public_schema_bytes(PUBLIC_SCHEMA_BYTES) if PUBLIC_SCHEMA_BYTES is not None else None
DIAGNOSIS_SCHEMA = json.loads(files('rca_b0').joinpath('resources/diagnosis.schema.json').read_text(encoding='utf-8'))
REPORT_SCHEMA = json.loads(files('rca_b0').joinpath('resources/run-report.schema.json').read_text(encoding='utf-8'))
LOCAL_REGISTRY = Registry().with_resource(DECISION_SCHEMA['$id'], Resource.from_contents(DECISION_SCHEMA))


def ensure_public_schema():
    require(PUBLIC_SCHEMA is not None and PUBLIC_SCHEMA_BYTES is not None, 'P6_7_PUBLIC_SCHEMA_NOT_AVAILABLE')
    verify_public_schema_bytes(PUBLIC_SCHEMA_BYTES)


def validate_json(obj, schema, code):
    require(not list(Draft202012Validator(schema, registry=LOCAL_REGISTRY).iter_errors(obj)), code)
    canonical(obj)


def encode(obj):
    return (canonical(obj)+'\n').encode('utf-8')


def extraction_config(document):
    doc = clone(document)
    reject_private_metadata(doc)
    require(isinstance(doc, dict) and set(doc) == set(asdict(ExtractionConfig())), 'EXTRACTION_CONFIG_INVALID')
    try:
        doc['logs'] = LogProfile(**doc['logs'])
        doc['traces'] = TraceProfile(**doc['traces'])
        config = ExtractionConfig(**doc)
        config.validate()
        for value in asdict(config.logs).values():
            require(value is None or isinstance(value, str) and bool(value), 'EXTRACTION_CONFIG_INVALID')
        for key in ('role_column', 'duration_unit_column'):
            value = getattr(config.traces, key)
            require(value is None or isinstance(value, str) and bool(value), 'EXTRACTION_CONFIG_INVALID')
        return config
    except (TypeError, KeyError, AttributeError) as exc:
        raise BundleError('EXTRACTION_CONFIG_INVALID') from exc


def export_policy(document):
    doc = clone(document)
    reject_private_metadata(doc)
    keys = {'export_version', 'purpose', 'approval_status', 'input_origin', 'max_evidences',
            'max_output_bytes', 'max_artifact_bytes', 'max_wall_seconds', 'budget_failure_policy'}
    require(isinstance(doc, dict) and set(doc) <= keys, 'EXPORT_CONFIG_INVALID')
    require(keys <= set(doc), 'CONFIG_INCOMPLETE')
    require(doc['export_version'] == '1.0.0' and doc['purpose'] == 'synthetic_only' and
            doc['approval_status'] == 'fixture_defined' and doc['input_origin'] == 'synthetic' and
            doc['budget_failure_policy'] == 'abort_without_changing_decision', 'SYNTHETIC_ONLY_REQUIRED')
    require(integer(doc['max_evidences']) and integer(doc['max_output_bytes'], 1) and
            integer(doc['max_artifact_bytes'], 1) and doc['max_artifact_bytes'] <= 1_048_576 and
            finite(doc['max_wall_seconds']) and doc['max_wall_seconds'] > 0, 'EXPORT_CONFIG_INVALID')
    return doc


def build_sha256():
    """Fixed package code only; called at import by pipeline, never observation discovery."""
    names = ('access.py', 'contracts.py', 'extraction.py', 'models.py', 'fact_catalog.py',
        'semantic_registry.py', 'correlation.py', 'rule_profiles.py', 'rules.py', 'predicates.py', 'rule_models.py',
        'decision_input.py', 'ranking_policy.py', 'ranking.py', 'final_contracts.py', 'evidence.py',
        'diagnosis.py', 'run_report.py', 'pipeline.py', 'publishing.py', 'launcher.py', 'cli.py')
    return digest([(name, hashlib.sha256(files('rca_b0').joinpath(name).read_bytes()).hexdigest()) for name in names])
