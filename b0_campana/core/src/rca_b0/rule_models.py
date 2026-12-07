"""P7.2-A intermediate objects. No candidate selection or diagnostic output."""
from dataclasses import asdict, dataclass
import hashlib
import json
import math

from .errors import BundleError
from .models import canonical

RULE_ENGINE_VERSION = '0.1.0-p72a'
RULE_RUN_VERSION = '1.0.0'
FAMILIES = ('R-LA', 'R-CF', 'R-IM', 'R-PS', 'R-HC', 'R-QA')


def require(condition, code):
    if not condition:
        raise BundleError(code)


def digest(value):
    try:
        return hashlib.sha256(canonical(value).encode('utf-8')).hexdigest()
    except (TypeError, ValueError, OverflowError, RecursionError) as exc:
        raise BundleError('RULE_NONFINITE_OR_INVALID_JSON') from exc


def clone(value):
    try:
        return json.loads(canonical(value))
    except (TypeError, ValueError, OverflowError, RecursionError) as exc:
        raise BundleError('RULE_NONFINITE_OR_INVALID_JSON') from exc


def identifier(prefix, value):
    return prefix + digest(value)


def integer(value, minimum=0):
    return type(value) is int and value >= minimum


def finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def comparison_key(fact):
    """Phase-free capture/signal/population/recipe identity; samples stay separate."""
    obj = {k: fact[k] for k in (
        'source', 'source_alias', 'source_sha256', 'entity', 'signal', 'operation',
        'population', 'unit', 'filters', 'provenance')}
    # These three paired fields describe the selected sample, not its filter recipe.
    obj['filters'] = {k: v for k, v in fact['filters'].items() if k not in {
        'paired_valid_duration_population_sha256', 'identity_pairs', 'duration_excluded_pairs'}}
    return identifier('comparison-', obj)


def pair_key(fact):
    return identifier('pair-group-', dict(manifest=fact['provenance']['manifest_sha256'],
        source_alias=fact['source_alias'], source_sha256=fact['source_sha256'],
        caller=(fact['relation'] or {}).get('caller'), callee=(fact['relation'] or {}).get('callee'),
        operation=fact['operation'], semantic_config=fact['provenance']['semantic_config_sha256']))


def local_entity_key(manifest_sha256, source_alias, source_sha256, raw_kind, raw_name):
    return identifier('entity-', dict(manifest_sha256=manifest_sha256, source_alias=source_alias,
        source_sha256=source_sha256, raw_kind=raw_kind, raw_name=raw_name))


@dataclass(frozen=True)
class EntityResolution:
    local_key: str
    raw_name: str
    raw_kind: str
    source_alias: str
    canonical_key: str | None
    canonical_name: str | None
    status: str
    proof_refs: tuple

    def to_dict(self):
        return clone(asdict(self))


@dataclass(frozen=True)
class CorrelationLink:
    level: int
    granularity: str
    parent: dict | None
    child: dict | None
    operation: str | None
    phase: str | None
    fact_refs: tuple
    proof_refs: tuple
    scope_key: str
    detail: dict
    limitations: tuple

    def to_dict(self):
        obj = clone(asdict(self))
        return dict(link_id=identifier('link-', obj), **obj)


@dataclass(frozen=True)
class RuleFinding:
    rule_id: str
    family: str
    variant: str
    status: str
    claim_type: str
    entity_scope: dict
    factual_refs: tuple
    audit_refs: tuple
    precondition_results: tuple
    reason_code: str | None
    caveats: tuple
    support_function: str
    scope_key: str
    config_hash: str
    provenance: dict
    value: dict
    premise_refs: tuple = ()

    def to_dict(self):
        obj = clone(asdict(self))
        return dict(finding_id=identifier('finding-', obj), **obj)


@dataclass(frozen=True)
class RuleEvaluation:
    rule_id: str
    family: str
    variant: str
    scope_key: str
    eligibility: str
    outcome: str
    reason_codes: tuple
    precondition_results: tuple
    factual_refs: tuple
    finding_refs: tuple
    predicate_results: dict

    def to_dict(self):
        obj = clone(asdict(self))
        return dict(evaluation_id=identifier('evaluation-', obj), **obj)
