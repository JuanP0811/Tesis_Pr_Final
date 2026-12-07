"""Serialize the actual RankingDecision; never choose a second winner."""
from .final_contracts import DIAGNOSIS_SCHEMA, PIPELINE_VERSION, validate_json
from .rule_models import clone, digest, require


def build_diagnosis(catalog, run, decision, package, evidence_audit, export_policy):
    a = decision['analytical']
    bindings = evidence_audit['bindings']
    result = dict(diagnosis_version='1.0.0', pipeline_version=PIPELINE_VERSION,
        run_id=catalog.manifest['run_id'], case_id=catalog.manifest['case_id'],
        status='hypothesis' if a['selected_service'] is not None else 'abstained',
        strategy=a['strategy'], **{k: clone(a[k]) for k in ('selected_service', 'abstention_reason', 'abstention_reasons',
            'abstention_refs', 'observable_class', 'fault_family', 'mechanism_claim_status', 'candidate_services', 'alternatives', 'presentation')},
        candidate_evidence=[dict(candidate_id=c['candidate_id'], evidence_refs=sorted(b['evidence_id'] for b in bindings if
            set(c['finding_refs']) & set(b['finding_ids']) or set(c['factual_refs']) & set(b['fact_ids']))) for c in a['candidate_services']],
        evidence_refs=sorted(e['evidence_id'] for e in package['evidences']),
        selection_evidence_refs=sorted(b['evidence_id'] for b in bindings if a['selected_service'] is not None and
            set(b['represented_refs']) & set(a['selection_evidence_refs'])),
        rule_run_analytical_sha256=digest(run['analytical']), ranking_decision_analytical_sha256=decision['analytical_sha256'],
        rules_configuration_sha256=run['analytical']['configuration_sha256'], ranking_policy_sha256=a['policy_sha256'],
        export_policy_sha256=digest(export_policy))
    validate_json(result, DIAGNOSIS_SCHEMA, 'DIAGNOSIS_SCHEMA')
    return result


def validate_diagnosis(result, catalog, run, decision, package, evidence_audit, export_policy):
    validate_json(result, DIAGNOSIS_SCHEMA, 'DIAGNOSIS_SCHEMA')
    require(result == build_diagnosis(catalog, run, decision, package, evidence_audit, export_policy), 'DIAGNOSIS_DECISION_MISMATCH')
