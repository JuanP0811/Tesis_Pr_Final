"""I2 internal DTOs, not the formal/export Schemas reserved for I3."""
from dataclasses import asdict, dataclass
import json

from ..contracts import reject_private_metadata
from ..errors import BundleError
from ..models import canonical
from ..rule_models import digest, identifier, require
from .models import FORMAT_VERSION

ENGINE_VERSION = '2.0.0-i2'
STRATEGY = 'heuristic_native_fixed_caps_v2'
WEIGHTS = (10, 3, 2, 1)


@dataclass(frozen=True)
class RankingPolicyV2:
    version: str = FORMAT_VERSION
    purpose: str = 'synthetic_only'
    approval_status: str = 'fixture_defined'
    top_k: int = 3
    tie_margin_delta: int = 0
    max_entities: int = 10000
    max_claims: int = 100000
    max_references: int = 1000000

    def validate(self):
        require(self.version == FORMAT_VERSION and self.purpose == 'synthetic_only' and
                self.approval_status == 'fixture_defined', 'I2_SYNTHETIC_ONLY_REQUIRED')
        for value in (self.top_k, self.max_entities, self.max_claims, self.max_references):
            require(type(value) is int and value > 0, 'I2_POLICY_INVALID')
        require(type(self.tie_margin_delta) is int and self.tie_margin_delta >= 0, 'I2_POLICY_INVALID')

    def to_dict(self):
        self.validate()
        return asdict(self)

    @classmethod
    def from_dict(cls, document):
        try:
            reject_private_metadata(document)
            require(type(document) is dict and set(document) == set(asdict(cls())), 'I2_POLICY_INVALID')
            result = cls(**document)
            result.validate()
            return result
        except (TypeError, KeyError, AttributeError) as exc:
            raise BundleError('I2_POLICY_INVALID') from exc


@dataclass(frozen=True)
class IdentityBindingV2:
    """Caller-provisioned neutral identity contract, never inferred from spelling."""
    manifest_sha256: str
    member_keys: tuple
    canonical_name: str
    basis: str
    evidence_sha256: str
    origin: str = 'synthetic_fixture'

    def to_dict(self):
        require(type(self.member_keys) is tuple and bool(self.member_keys) and
                all(type(k) is str and bool(k) for k in self.member_keys) and
                len(set(self.member_keys)) == len(self.member_keys), 'I2_IDENTITY_BINDING')
        require(type(self.canonical_name) is str and bool(self.canonical_name) and
                type(self.basis) is str and bool(self.basis) and
                self.origin in ('synthetic_fixture', 'technical_documentation'), 'I2_IDENTITY_BINDING')
        for value in (self.manifest_sha256, self.evidence_sha256):
            require(type(value) is str and len(value) == 64 and all(c in '0123456789abcdef' for c in value),
                    'I2_IDENTITY_BINDING')
        row = asdict(self)
        row['member_keys'] = sorted(row['member_keys'])
        reject_private_metadata(row)
        return dict(**row, binding_id=identifier('identity-binding-v2-', row))


@dataclass(frozen=True)
class SupportClaimV2:
    """Input to the pure allocator; refs/authority are checked by its adapter.

    Complete support_atoms denote a documented record population, not statistical
    independence. No atom completeness is inferred from different file hashes.
    """
    claim_id: str
    entity_key: str
    series_key: str
    recipe_key: str
    population_key: str
    meaning: str
    fact_refs: tuple
    derived_refs: tuple
    finding_refs: tuple
    basis_refs: tuple
    a: int = 0
    f: int = 0
    t: int = 0
    support_atoms: tuple = ()
    support_complete: bool = False
    redundancy_tokens: tuple = ()
    invalidated: bool = False

    def validate(self):
        for value in (self.claim_id, self.entity_key, self.series_key, self.recipe_key,
                      self.population_key, self.meaning):
            require(type(value) is str and bool(value), 'I2_CLAIM_INVALID')
        require(type(self.a) is int and 0 <= self.a <= 3 and
                type(self.f) is int and 0 <= self.f <= 1 and
                type(self.t) is int and 0 <= self.t <= 1 and (self.a or self.f or self.t), 'I2_CLAIM_VALUE')
        require(self.invalidated is False, 'I2_INVALIDATED_CLAIM')
        require(type(self.support_complete) is bool, 'I2_CLAIM_INVALID')
        for refs in (self.fact_refs, self.derived_refs, self.finding_refs, self.basis_refs,
                     self.support_atoms, self.redundancy_tokens):
            require(type(refs) is tuple and all(type(r) is str and bool(r) for r in refs), 'I2_CLAIM_INVALID')
        require(bool(self.fact_refs) and bool(self.derived_refs) and bool(self.finding_refs) and
                bool(self.basis_refs), 'I2_CLAIM_PROVENANCE')
        require(not self.support_complete or bool(self.support_atoms), 'I2_SUPPORT_POPULATION')


@dataclass(frozen=True)
class RankingDecisionV2:
    document_json: str

    @property
    def document(self):
        return json.loads(self.document_json)


@dataclass(frozen=True)
class DiagnosisV2:
    document_json: str

    @property
    def document(self):
        return json.loads(self.document_json)


def seal(analytical, kind, *, audit=None, display_aliases=None):
    """Analytical IDs exclude transport counts and cosmetic display labels."""
    return dict(version=FORMAT_VERSION, engine_version=ENGINE_VERSION,
        analytical=analytical, analytical_sha256=digest(analytical),
        document_id=identifier(kind, analytical), audit=audit or {}, display_aliases=display_aliases or {})


def verify_envelope(document, kind):
    require(type(document) is dict and set(document) == {'version', 'engine_version', 'analytical',
        'analytical_sha256', 'document_id', 'audit', 'display_aliases'}, 'I2_DOCUMENT')
    require(document['version'] == FORMAT_VERSION and document['engine_version'] == ENGINE_VERSION and
            document['analytical_sha256'] == digest(document['analytical']) and
            document['document_id'] == identifier(kind, document['analytical']), 'I2_DOCUMENT_HASH')
    canonical(document)
