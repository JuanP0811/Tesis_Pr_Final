"""Synthetic-only launcher: explicit roots, fixed config allowlist, actual P7.1 extraction."""
import hashlib
import os
import time

from .access import BundleAccess, check_chain
from .contracts import reject_private_metadata, strict_json, validate_manifest
from .errors import BundleError
from .extraction import extract_bundle, memory_counters
from .final_contracts import (encode, ensure_public_schema, export_policy, extraction_config, PIPELINE_VERSION)
from .pipeline import evaluate_pipeline
from .publishing import prepare_destination, publish, root_path, safe_read
from .ranking_policy import validate_policy
from .rule_models import digest, require
from .rule_profiles import validate_profiles
from .run_report import build_run_report, validate_run_report

CONFIG_NAMES = ('extraction_config', 'rule_configuration', 'ranking_policy', 'semantic_registry', 'technical_contracts', 'export_policy')


def read_configurations(configuration_root):
    root = root_path(configuration_root)
    BundleAccess(root)  # same root/chain confinement; no directory enumeration
    index_raw = safe_read(root/'configuration_manifest.json', 1_048_576)
    index = strict_json(index_raw)
    reject_private_metadata(index)
    require(set(index) == {'configuration_version', 'input_origin', 'purpose', 'manifest_sha256', 'files'} and
            index['configuration_version'] == '1.0.0' and index['input_origin'] == 'synthetic' and index['purpose'] == 'synthetic_only',
            'SYNTHETIC_ONLY_REQUIRED')
    require(isinstance(index['files'], dict) and set(index['files']) == {name+'.json' for name in CONFIG_NAMES}, 'CONFIGURATION_ALLOWLIST')
    require(isinstance(index['manifest_sha256'], str) and len(index['manifest_sha256']) == 64 and
            all(c in '0123456789abcdef' for c in index['manifest_sha256']), 'CONFIGURATION_MANIFEST_HASH')
    result = {}
    for name in CONFIG_NAMES:
        expected = index['files'][name+'.json']
        require(isinstance(expected, str) and len(expected) == 64 and all(c in '0123456789abcdef' for c in expected), 'CONFIGURATION_FILE_HASH')
        value = strict_json(safe_read(root/(name+'.json'), 1_048_576, expected))
        reject_private_metadata(value)
        result[name] = value
    return result, index, dict(configuration_manifest_sha256=hashlib.sha256(index_raw).hexdigest(), files=index['files'])


def run_pipeline(input_root, configuration_root, output_root, *, synthetic_only, manifest_name='run_manifest.json', cancelled=None):
    require(synthetic_only is True, 'SYNTHETIC_ONLY_REQUIRED')
    ensure_public_schema()
    started, cpu_started = time.monotonic(), time.process_time()
    input_path, config_path = root_path(input_root), root_path(configuration_root)
    prepare_destination(output_root, (input_path, config_path))
    config, index, config_transport = read_configurations(config_path)
    extraction = extraction_config(config['extraction_config'])
    policy = export_policy(config['export_policy'])
    try:
        validate_profiles(config['rule_configuration'], input_origin='synthetic')
        validate_policy(config['ranking_policy'], input_origin='synthetic')
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError) as exc:
        raise BundleError('CONFIG_INVALID') from exc
    access = BundleAccess(input_path)
    raw_manifest = access.manifest_bytes(manifest_name)
    require(hashlib.sha256(raw_manifest).hexdigest() == index['manifest_sha256'], 'CONFIGURATION_MANIFEST_HASH')
    manifest = validate_manifest(strict_json(raw_manifest))
    limit = min(policy['max_wall_seconds'], manifest.data['technical_limits']['max_wall_seconds'])
    def checkpoint():
        if cancelled is not None and cancelled():
            raise BundleError('PIPELINE_CANCELLED')
        require(time.monotonic()-started <= limit, 'PIPELINE_TIME_LIMIT')
    def check_sources():
        for source in manifest.data['sources']:
            if source['availability']['status'] in ('available', 'partial'):
                path = input_path/source['relative_path']
                check_chain(path)
                require(path.stat().st_nlink == 1, 'UNEXPECTED_HARDLINK_OR_FILE')
    checkpoint()
    check_sources()
    facts, extraction_audit = extract_bundle(input_path, manifest_name, extraction)
    # P7.1's public API revalidates the manifest; sources themselves are read once.
    require(facts['manifest_sha256'] == index['manifest_sha256'], 'INPUT_CHANGED')
    require(safe_read(input_path/'run_manifest.json', 1_048_576, index['manifest_sha256']) == raw_manifest, 'INPUT_CHANGED')
    check_sources()
    checkpoint()
    kwargs = dict(rule_configuration=config['rule_configuration'], ranking_policy=config['ranking_policy'],
        semantic_registry=config['semantic_registry'], technical_contracts=config['technical_contracts'],
        export_configuration=policy, input_origin='synthetic')
    result = evaluate_pipeline(facts, extraction_audit, raw_manifest, **kwargs)
    checkpoint()
    cross = result['cross_reference_audit']
    objects = dict(facts=facts, extraction_audit=extraction_audit, rule_run=result['rule_run'], ranking_decision=result['ranking_decision'],
        evidence_package=result['evidence_package'], evidence_audit=result['evidence_audit'], diagnosis=result['diagnosis'], cross_reference_audit=cross)
    payloads = {name+'.json': encode(obj) for name, obj in objects.items()}
    memory = memory_counters()
    resources = dict(wall_seconds=time.monotonic()-started, cpu_seconds=time.process_time()-cpu_started,
        peak_rss_bytes=memory['peak_working_set_bytes'], memory_measurement=memory['measurement'],
        measurement_scope='launcher_start_to_report_serialization_before_directory_commit', monetary_cost=None, cost_measurement='not_measured')
    report = build_run_report(facts, extraction_audit, manifest.data, result, config, payloads, resources, config_transport)
    objects['run_report'] = report
    payloads['run_report.json'] = encode(report)
    def validate(decoded):
        # P7.1 DTOs can contain tuples; JSON transport represents those as arrays.
        # Compare canonical content, then run the unchanged semantic validators.
        require(digest(decoded) == digest({name+'.json': obj for name, obj in objects.items()}), 'PUBLICATION_CONTENT_MISMATCH')
        replay = evaluate_pipeline(decoded['facts.json'], decoded['extraction_audit.json'], raw_manifest, **kwargs)
        require(replay == result, 'PIPELINE_REPLAY_MISMATCH')
        validate_run_report(decoded['run_report.json'], facts, extraction_audit, manifest.data, result, config,
                            {name: raw for name, raw in payloads.items() if name != 'run_report.json'}, resources, config_transport)
    receipt = publish(output_root, payloads, policy, protected_roots=(input_path, config_path), checkpoint=checkpoint, validate=validate)
    return dict(**receipt, pipeline_version=PIPELINE_VERSION, analytical_sha256=result['analytical_sha256'],
                selected_service=result['diagnosis']['selected_service'], abstention_reason=result['diagnosis']['abstention_reason'],
                llm_calls=0, llm_tokens=0, isolation='OS_ISOLATION_NOT_VERIFIED')
