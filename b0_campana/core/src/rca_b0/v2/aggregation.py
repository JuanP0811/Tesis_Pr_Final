"""I2 support normalization, conservative overlap groups and exact 16-state DP."""
from dataclasses import asdict

from ..models import canonical
from ..rule_models import digest, identifier, require
from .ranking_models import SupportClaimV2, WEIGHTS


def normalize_claims(claims):
    by_id, semantic = {}, {}
    for claim in claims:
        require(isinstance(claim, SupportClaimV2), 'I2_CLAIM_INVALID')
        claim.validate()
        doc = asdict(claim)
        for k in ('fact_refs', 'derived_refs', 'finding_refs', 'basis_refs',
                  'support_atoms', 'redundancy_tokens'):
            doc[k] = sorted(set(doc[k]))
        require(claim.claim_id not in by_id or by_id[claim.claim_id] == doc, 'I2_DUPLICATE_CONFLICT')
        by_id[claim.claim_id] = doc
    for doc in by_id.values():
        # Rule/finding multiplicity is excluded; meaning, scope and support are not.
        key = digest({k:doc[k] for k in ('entity_key', 'series_key', 'recipe_key', 'population_key',
                                       'meaning', 'fact_refs', 'derived_refs')})
        if key not in semantic:
            semantic[key] = dict(normalized_claim_id='normalized-'+key, **doc, claim_refs=[doc['claim_id']])
        else:
            previous = semantic[key]
            require(all(previous[k] == doc[k] for k in ('a','f','t','support_complete','support_atoms')),
                    'I2_SEMANTIC_CONFLICT')
            previous['claim_refs'] = sorted(set(previous['claim_refs']) | {doc['claim_id']})
            previous['claim_id'] = min(previous['claim_id'],doc['claim_id'])
            for k in ('finding_refs','basis_refs','redundancy_tokens'):
                previous[k] = sorted(set(previous[k]) | set(doc[k]))
    return sorted(semantic.values(), key=lambda c:c['normalized_claim_id'])


def support_groups(claims):
    """Union indexed overlap; incomplete population merges conservatively per entity."""
    rows = normalize_claims(claims)
    require(len({c['entity_key'] for c in rows}) <= 1, 'I2_MIXED_ENTITY_SUPPORT')
    parent = list(range(len(rows)))
    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    def union(i,j):
        a,b = find(i),find(j)
        if a != b:
            parent[max(a,b)] = min(a,b)
    tokens = {}
    for i, row in enumerate(rows):
        for category in ('fact_refs', 'derived_refs', 'support_atoms', 'redundancy_tokens'):
            for token in row[category]:
                key = (category,token)
                if key in tokens:
                    union(i,tokens[key])
                else:
                    tokens[key] = i
    unknown = any(not c['support_complete'] for c in rows) and len(rows)>1
    if unknown:
        for i in range(1,len(rows)):
            union(0,i)
    parts = {}
    for i,row in enumerate(rows):
        parts.setdefault(find(i), []).append(row)
    groups = []
    for members in parts.values():
        doc = dict(entity_key=members[0]['entity_key'],
            member_refs=sorted(c['normalized_claim_id'] for c in members),
            claim_refs=sorted({r for c in members for r in c['claim_refs']}),
            finding_refs=sorted({r for c in members for r in c['finding_refs']}),
            fact_refs=sorted({r for c in members for r in c['fact_refs']}),
            derived_refs=sorted({r for c in members for r in c['derived_refs']}),
            basis_refs=sorted({r for c in members for r in c['basis_refs']}),
            values=[max(c[k] for c in members) for k in ('a','f','t')],
            reasons=['OVERLAP_UNKNOWN'] if unknown else ['SHARED_SUPPORT_OR_REDUNDANCY' if len(members)>1 else 'SINGLE_CLAIM'],
            independence_status='not_asserted')
        groups.append(dict(**doc, group_id=identifier('support-group-v2-', doc)))
    return sorted(groups, key=lambda g:g['group_id']), rows


def allocate_support(groups):
    """Exact, bounded DP. Witnesses contain at most three category/group pairs."""
    unique = {}
    for group in groups:
        key = group['group_id']
        require(key not in unique or unique[key] == group,'I2_DUPLICATE_CONFLICT')
        unique[key] = group
    states = {(0,0,0):()}
    for group in sorted(unique.values(), key=lambda g:g['group_id']):
        require(type(group['values']) is list and len(group['values']) == 3 and
                all(type(v) is int and 0 <= v <= cap for v,cap in zip(group['values'],(3,1,1))), 'I2_GROUP_VALUE')
        next_states = dict(states)
        for state,witness in states.items():
            for category,value in enumerate(group['values']):
                if value <= state[category]:
                    continue
                updated = list(state)
                updated[category] = value
                key = tuple(updated)
                assignment = dict(witness)
                assignment[category] = group['group_id']
                proof = tuple(sorted(assignment.items()))
                if key not in next_states or proof < next_states[key]:
                    next_states[key] = proof
        states = next_states
        require(len(states) <= 16, 'I2_DP_STATE_LIMIT')
    state = min(states, key=lambda s:(-sum(w*v for w,v in zip(WEIGHTS,s)), states[s], s))
    return dict(values=list(state), score_without_context=sum(w*v for w,v in zip(WEIGHTS,state)),
        assignments=[dict(category='AFT'[c], group_id=g) for c,g in states[state]],
        final_state_count=len(states), algorithm='exact_16_state_dp')


def anchored_bands(candidates, delta):
    require(type(delta) is int and delta >= 0, 'I2_POLICY_INVALID')
    require(len({c['candidate_id'] for c in candidates})==len(candidates) and
            all(type(c['heuristic_score']) is int and 0 <= c['heuristic_score'] <= 36 for c in candidates),
            'I2_CANDIDATE_SCORE')
    rows = sorted(candidates, key=lambda c:(-c['heuristic_score'],c['candidate_id']))
    bands, offset = [], 0
    while offset < len(rows):
        anchor = rows[offset]['heuristic_score']
        end = offset+1
        while end < len(rows) and anchor-rows[end]['heuristic_score'] <= delta:
            end += 1
        members = rows[offset:end]
        doc = dict(anchor_score=anchor, rank_min=offset+1, rank_max=end,
                   candidate_refs=[c['candidate_id'] for c in members])
        band = dict(**doc, tie_group_id=identifier('tie-band-v2-',doc))
        bands.append(band)
        for row in members:
            row.update(rank_min=offset+1,rank_max=end,tie_group_id=band['tie_group_id'])
        offset = end
    return rows,bands
