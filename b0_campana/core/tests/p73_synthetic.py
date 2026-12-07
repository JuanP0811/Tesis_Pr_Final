"""Launch fixtures constructed entirely from artificial P7.2-B inputs."""
import copy
import hashlib
import json
from pathlib import Path

from p72b_synthetic import decision_fixture
from rca_b0.final_contracts import encode
from rca_b0.pipeline import evaluate_pipeline

EXPORT = dict(export_version='1.0.0', purpose='synthetic_only', approval_status='fixture_defined', input_origin='synthetic',
    max_evidences=100, max_output_bytes=4_000_000, max_artifact_bytes=1_048_576, max_wall_seconds=120.,
    budget_failure_policy='abort_without_changing_decision')


def write_configs(root, fixture, *, export=None):
    root = Path(root)
    root.mkdir()
    values = dict(extraction_config=fixture['inputs'][1]['execution_config'], rule_configuration=fixture['rule_configuration'],
        ranking_policy=fixture['policy'], semantic_registry=fixture['semantic_registry'],
        technical_contracts=fixture['technical_contracts'], export_policy=copy.deepcopy(export or EXPORT))
    hashes = {}
    for name, obj in values.items():
        raw = encode(obj)
        (root/(name+'.json')).write_bytes(raw)
        hashes[name+'.json'] = hashlib.sha256(raw).hexdigest()
    (root/'configuration_manifest.json').write_bytes(encode(dict(configuration_version='1.0.0', input_origin='synthetic',
        purpose='synthetic_only', manifest_sha256=hashlib.sha256(fixture['inputs'][2]).hexdigest(), files=hashes)))
    return values


def fixture(root, scenario='selection', *, export=None, **options):
    root = Path(root)
    root.mkdir()
    kwargs = dict(selection={}, tie=dict(states={'service-a': (1., 3., 5., 7.), 'service-z': (1., 3., 5., 7.)}, intrinsic=('service-a', 'service-z')),
        insufficiency=dict(intrinsic=()), contradiction=dict(refute=True),
        event_bridge=dict(states={}, intrinsic=(), traces=True, logs=8, event_bridge=True), missing=dict(states={}, intrinsic=()))[scenario]
    f = decision_fixture(root/'input', **(kwargs | options))
    if scenario == 'tie': f['policy']['top_k'] = 1
    config = write_configs(root/'configuration', f, export=export)
    return f, config, root/'input', root/'configuration', root/'output'


def evaluate(f, config):
    return evaluate_pipeline(*f['inputs'], rule_configuration=config['rule_configuration'], ranking_policy=config['ranking_policy'],
        semantic_registry=config['semantic_registry'], technical_contracts=config['technical_contracts'],
        export_configuration=config['export_policy'], input_origin='synthetic')


def load_output(root):
    return {name: json.loads((Path(root)/(name+'.json')).read_text(encoding='utf-8')) for name in
            ('facts', 'extraction_audit', 'rule_run', 'ranking_decision', 'evidence_package', 'evidence_audit', 'diagnosis', 'run_report', 'cross_reference_audit')}


def rewrite_config(root, name, value):
    root = Path(root)
    raw = encode(value)
    (root/(name+'.json')).write_bytes(raw)
    index = json.loads((root/'configuration_manifest.json').read_text(encoding='utf-8'))
    index['files'][name+'.json'] = hashlib.sha256(raw).hexdigest()
    (root/'configuration_manifest.json').write_bytes(encode(index))


def pin_manifest(source, settings, document):
    source, settings = Path(source), Path(settings)
    raw = encode(document)
    (source/'run_manifest.json').write_bytes(raw)
    index = json.loads((settings/'configuration_manifest.json').read_text(encoding='utf-8'))
    index['manifest_sha256'] = hashlib.sha256(raw).hexdigest()
    (settings/'configuration_manifest.json').write_bytes(encode(index))
