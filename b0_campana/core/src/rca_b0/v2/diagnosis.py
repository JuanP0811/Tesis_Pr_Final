"""I2 diagnosis is a validated mirror of the in-memory decision, not a selector."""
from ..models import canonical
from ..rule_models import require
from .ranking import validate_decision_v2
from .ranking_models import DiagnosisV2, seal, verify_envelope


def _mirror(decision):
    document = decision.document
    a = document['analytical']
    status = ('heuristic_hypothesis' if a['selected_service'] is not None else
              'ranked_with_tie' if a['ranked_candidates'] else 'abstained')
    payload = dict(status=status,decision_id=document['document_id'],
        ranking_decision_sha256=document['analytical_sha256'],
        **{k:a[k] for k in ('strategy','purpose','approval_status','input_provenance',
            'complete_observed_entities','ranked_candidates','tie_groups','top_k','presentation',
            'selected_service','abstention_reason','open_alternatives','fault_family_hypothesis',
            'mechanism_claim_status','required_reference_ids','uncertainty','source_qa','source_availability')},
        candidate_explanations=[dict(candidate_id=c['candidate_id'],explanation=c['explanation'])
                                for c in a['complete_observed_entities']])
    return DiagnosisV2(canonical(seal(payload,'diagnosis-v2-',display_aliases=document['display_aliases'])))


def build_diagnosis_v2(decision, catalog, sidecar, findings_v2, ranking_policy_v2, **dependencies):
    validate_decision_v2(decision,catalog,sidecar,findings_v2,ranking_policy_v2,**dependencies)
    return _mirror(decision)


def validate_diagnosis_v2(diagnosis, decision, catalog, sidecar, findings_v2, ranking_policy_v2, **dependencies):
    require(isinstance(diagnosis,DiagnosisV2),'I2_DOCUMENT')
    verify_envelope(diagnosis.document,'diagnosis-v2-')
    expected = build_diagnosis_v2(decision,catalog,sidecar,findings_v2,ranking_policy_v2,**dependencies)
    require(diagnosis.document == expected.document,'I2_DIAGNOSIS_REPLAY')
