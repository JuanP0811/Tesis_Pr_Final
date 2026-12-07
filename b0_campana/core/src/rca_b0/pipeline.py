"""Pure connection of pinned factual artifacts to actual A/B stages and final outputs."""
from .contracts import reject_private_metadata
from .diagnosis import build_diagnosis, validate_diagnosis
from .evidence import build_evidence, validate_evidence
from .fact_catalog import validate_catalog
from .final_contracts import export_policy
from .ranking import evaluate_decision, validate_decision
from .rule_models import digest, require
from .rules import evaluate_catalog, validate_rule_run
from .semantic_registry import SemanticRegistry


def cross_reference_audit(catalog, result):
    run, dec = result['rule_run']['analytical'], result['ranking_decision']['analytical']
    audit, package, diagnosis = result['evidence_audit'], result['evidence_package'], result['diagnosis']
    fact_ids = {f['fact_id'] for f in catalog.document['facts']}
    finding_ids = {f['finding_id'] for f in run['findings']}
    invalid = {r['finding_id'] for r in run['invalidations']}
    universe = fact_ids | finding_ids | {e['evaluation_id'] for e in run['evaluations']} | {l['link_id'] for l in run['correlations']}
    universe |= {e['local_key'] for e in run['entities']} | {p['proof_id'] for p in audit['semantic_registry_snapshot']['proofs']}
    universe |= {r for f in run['findings'] for r in f['premise_refs']}
    rows = {e['evidence_id']: e for e in package['evidences']}
    bindings = {b['evidence_id']: b for b in audit['bindings']}
    require(len(rows) == len(package['evidences']) and set(rows) == set(bindings), 'EVIDENCE_REFERENCE_MISMATCH')
    represented = set()
    for ref, b in bindings.items():
        require(set(b['fact_ids']) <= fact_ids and set(b['finding_ids']) <= finding_ids-invalid and
                set(b['represented_refs']) <= universe and b['evidence_sha256'] == digest(rows[ref]), 'EVIDENCE_REFERENCE_MISMATCH')
        represented.update(b['represented_refs'])
    require(set(dec['selection_evidence_refs']) <= represented, 'EXPORT_PREMISES_INCOMPLETE')
    require(set(diagnosis['evidence_refs']) == set(rows) and set(diagnosis['selection_evidence_refs']) <= set(rows) and
            all(set(c['evidence_refs']) <= set(rows) for c in diagnosis['candidate_evidence']), 'DIAGNOSIS_EVIDENCE_REFERENCE')
    require(diagnosis['selected_service'] == dec['selected_service'] and diagnosis['abstention_reasons'] == dec['abstention_reasons'], 'DIAGNOSIS_DECISION_MISMATCH')
    return dict(audit_version='1.0.0', status='PASS', analytical_sha256=result['analytical_sha256'],
        all_references_resolve=True, selection_matches_ranking_decision=True, all_selection_premises_represented=True,
        evidence_count=len(rows), evidence_ids=sorted(rows), fact_count=len(fact_ids), finding_count=len(finding_ids),
        rejected=audit['rejected'], omitted_evidence_ids=audit['omitted_evidence_ids'])


def finalize_pipeline(catalog, run, decision, *, rule_configuration, ranking_policy,
                      semantic_registry, technical_contracts, export_configuration, input_origin):
    require(input_origin == 'synthetic', 'SYNTHETIC_ONLY_REQUIRED')
    policy = export_policy(export_configuration)
    for obj in (rule_configuration, ranking_policy, semantic_registry, technical_contracts):
        reject_private_metadata(obj)
    validate_rule_run(run)
    kw = dict(catalog=catalog, rule_configuration=rule_configuration, semantic_registry=semantic_registry,
              technical_contracts=technical_contracts, input_origin=input_origin)
    validate_decision(decision, run, ranking_policy, **kw)
    registry = SemanticRegistry(semantic_registry, catalog, input_origin=input_origin)
    package, audit = build_evidence(catalog, run, decision, registry, policy, semantic_registry=semantic_registry, technical_contracts=technical_contracts)
    diagnosis = build_diagnosis(catalog, run, decision, package, audit, policy)
    validate_evidence(package, audit, catalog, run, decision, registry, policy, semantic_registry=semantic_registry, technical_contracts=technical_contracts)
    validate_diagnosis(diagnosis, catalog, run, decision, package, audit, policy)
    analytical_sha = digest(dict(facts=catalog.document, rule_run=run['analytical'], decision=decision['analytical'],
                                evidence_package=package, evidence_audit=audit, diagnosis=diagnosis))
    result = dict(rule_run=run, ranking_decision=decision, evidence_package=package,
                  evidence_audit=audit, diagnosis=diagnosis, analytical_sha256=analytical_sha)
    result['cross_reference_audit'] = cross_reference_audit(catalog, result)
    return result


def evaluate_pipeline(facts, extraction_audit, manifest_bytes, *, rule_configuration, ranking_policy,
                      semantic_registry, technical_contracts, export_configuration, input_origin):
    require(input_origin == 'synthetic', 'SYNTHETIC_ONLY_REQUIRED')
    export_policy(export_configuration)
    catalog = validate_catalog(facts, extraction_audit, manifest_bytes)
    run = evaluate_catalog(catalog, rule_configuration, semantic_registry, input_origin=input_origin)
    decision = evaluate_decision(run, ranking_policy, catalog=catalog, rule_configuration=rule_configuration,
        semantic_registry=semantic_registry, technical_contracts=technical_contracts, input_origin=input_origin)
    return finalize_pipeline(catalog, run, decision, rule_configuration=rule_configuration, ranking_policy=ranking_policy,
        semantic_registry=semantic_registry, technical_contracts=technical_contracts,
        export_configuration=export_configuration, input_origin=input_origin)
