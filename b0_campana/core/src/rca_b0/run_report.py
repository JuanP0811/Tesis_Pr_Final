"""Measured launcher accounting, separate from deterministic analytical outputs."""
import hashlib
import sys

from .final_contracts import (DIAGNOSIS_SCHEMA, REPORT_SCHEMA, PIPELINE_VERSION, PUBLIC_SCHEMA_SHA256,
                             validate_json, build_sha256)
from .ranking import DECISION_SCHEMA_SHA256
from .rule_models import digest, require
from .rules import RULE_RUN_SCHEMA_SHA256

BUILD_SHA256 = build_sha256()


def build_run_report(facts, extraction_audit, manifest, result, configurations, output_bytes, resources, configuration_transport):
    run, dec = result['rule_run']['analytical'], result['ranking_decision']['analytical']
    audit = result['evidence_audit']
    sources = []
    for s in extraction_audit['sources']:
        row = {k: s[k] for k in ('source', 'alias', 'sha256', 'availability', 'read_status', 'rows_examined', 'rows_pre', 'rows_post', 'rows_outside')}
        row['timestamp_nulls'] = s.get('timestamp_nulls')
        row['compressed_bytes'] = s.get('reading', {}).get('compressed_snapshot_bytes')
        sources.append(row)
    report = dict(report_version='1.0.0', pipeline_version=PIPELINE_VERSION,
        status='completed' if dec['selected_service'] is not None else 'completed_with_abstention',
        run_id=manifest['run_id'], case_id=manifest['case_id'], purpose='synthetic_only', input_origin='synthetic',
        manifest_sha256=facts['manifest_sha256'], observation_windows=manifest['observation_windows'],
        analytical_sha256=result['analytical_sha256'], code_build_sha256=BUILD_SHA256,
        versions=dict(python=sys.version.split()[0], extractor=facts['extractor_version'], rule_engine=run['rule_engine_version'],
                      decision_engine=dec['decision_engine_version'], pipeline=PIPELINE_VERSION),
        schema_hashes=dict(evidence=PUBLIC_SCHEMA_SHA256, diagnosis=digest(DIAGNOSIS_SCHEMA), run_report=digest(REPORT_SCHEMA),
                          rule_run=RULE_RUN_SCHEMA_SHA256, ranking_decision=DECISION_SCHEMA_SHA256),
        configuration_hashes=dict(extraction=digest(configurations['extraction_config']), rules=run['configuration_sha256'],
            ranking=dec['policy_sha256'], registry=run['registry_sha256'], technical_contracts=dec['technical_contracts_sha256'],
            export=digest(configurations['export_policy'])),
        effective_configuration=dict(extraction=configurations['extraction_config'], rules=configurations['rule_configuration'],
                                     ranking=configurations['ranking_policy'], export=configurations['export_policy']),
        configuration_transport=configuration_transport,
        sources=sources, counts=dict(facts=len(facts['facts']), findings=len(run['findings']), invalidated_findings=len(run['invalidations']),
            evaluations=len(run['evaluations']), assessable=sum(e['eligibility'] == 'assessable' for e in run['evaluations']),
            not_assessable=sum(e['eligibility'] == 'not_assessable' for e in run['evaluations']), candidates=len(dec['candidate_services']),
            evidences=len(result['evidence_package']['evidences']), rejected=len(audit['rejected']), omitted=len(audit['omitted_evidence_ids'])),
        resources=resources, stages=[dict(stage=s, status='completed') for s in
            ('preflight', 'extraction', 'rules', 'decision', 'export', 'cross_validation')],
        warnings=['OS_ISOLATION_NOT_VERIFIED', 'COOPERATIVE_NOT_HARD_TIME_LIMIT', 'SYNTHETIC_POLICY_NOT_SCIENTIFIC_APPROVAL']+
                 (['OUTPUT_PRESENTATION_TRUNCATED'] if dec['presentation']['ranking_truncated'] else []),
        errors=[], outputs={name: hashlib.sha256(raw).hexdigest() for name, raw in sorted(output_bytes.items())},
        limits=dict(manifest=manifest['technical_limits'], export=configurations['export_policy']),
        selected_service=dec['selected_service'], abstention_reason=dec['abstention_reason'],
        isolation='OS_ISOLATION_NOT_VERIFIED', llm_calls=0, llm_tokens=0)
    validate_json(report, REPORT_SCHEMA, 'RUN_REPORT_SCHEMA')
    return report


def validate_run_report(report, *args):
    validate_json(report, REPORT_SCHEMA, 'RUN_REPORT_SCHEMA')
    require(report == build_run_report(*args), 'RUN_REPORT_MAPPING_MISMATCH')
