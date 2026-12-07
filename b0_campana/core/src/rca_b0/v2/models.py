"""Small immutable I1 contracts and exact binary64-derived arithmetic."""
from dataclasses import asdict, dataclass
from fractions import Fraction
import json

from ..contracts import reject_private_metadata
from ..errors import BundleError
from ..rule_models import digest, identifier, require

FORMAT_VERSION = '2.0.0-draft.1'


def rational(value):
    if value is None:
        return None
    return dict(numerator=str(value.numerator), denominator=str(value.denominator))


def fraction(value):
    require(isinstance(value, dict) and set(value) == {'numerator', 'denominator'}, 'V2_RATIONAL')
    try:
        n, d = value['numerator'], value['denominator']
        require(type(n) is str and type(d) is str and len(n) <= 4096 and len(d) <= 4096, 'V2_RATIONAL')
        require(int(d) > 0, 'V2_RATIONAL')
        result = Fraction(int(n), int(d))
        require(rational(result) == value, 'V2_RATIONAL')
        return result
    except (ValueError, TypeError, ZeroDivisionError) as exc:
        raise BundleError('V2_RATIONAL') from exc


def median(values):
    ordered = sorted(values)
    if not ordered:
        return None
    mid = len(ordered) // 2
    return ordered[mid] if len(ordered) % 2 else (ordered[mid-1] + ordered[mid]) / 2


def effect(before, after):
    denominator = abs(before) + abs(after)
    return abs(after-before) / denominator if denominator else Fraction(0)


@dataclass(frozen=True)
class DetectorPolicy:
    """Defaults are explicitly fixture-defined, never calibrated scientific values."""
    version: str = FORMAT_VERSION
    purpose: str = 'synthetic_only'
    approval_status: str = 'fixture_defined'
    min_bins: int = 3
    min_bins_per_block: int = 1
    bin_width_ns: int = 1_000_000_000
    min_valid_fraction: Fraction = Fraction(4, 5)
    min_effect: Fraction = Fraction(1, 5)
    min_mad_effect: Fraction = Fraction(3)
    grade_thresholds: tuple = (Fraction(1, 5), Fraction(2, 5), Fraction(3, 5))
    persistence_blocks: int = 2
    direction: str = 'two_sided'

    def validate(self):
        require(self.version == FORMAT_VERSION and self.purpose == 'synthetic_only' and
                self.approval_status == 'fixture_defined', 'V2_SYNTHETIC_ONLY_REQUIRED')
        for value in (self.min_bins, self.min_bins_per_block, self.bin_width_ns):
            require(type(value) is int and value > 0, 'V2_POLICY_INVALID')
        require(type(self.persistence_blocks) is int and 1 <= self.persistence_blocks <= 3, 'V2_POLICY_INVALID')
        require(self.direction in ('two_sided', 'increase', 'decrease'), 'V2_POLICY_INVALID')
        require(type(self.min_valid_fraction) is Fraction and 0 < self.min_valid_fraction <= 1, 'V2_POLICY_INVALID')
        require(type(self.min_effect) is Fraction and 0 < self.min_effect <= 1, 'V2_POLICY_INVALID')
        require(type(self.min_mad_effect) is Fraction and self.min_mad_effect > 0, 'V2_POLICY_INVALID')
        require(type(self.grade_thresholds) is tuple and len(self.grade_thresholds) == 3 and
                all(type(x) is Fraction for x in self.grade_thresholds) and
                self.grade_thresholds[0] == self.min_effect and
                0 < self.grade_thresholds[0] < self.grade_thresholds[1] < self.grade_thresholds[2] <= 1,
                'V2_POLICY_INVALID')

    def to_dict(self):
        self.validate()
        result = asdict(self)
        for key in ('min_valid_fraction', 'min_effect', 'min_mad_effect'):
            result[key] = rational(result[key])
        result['grade_thresholds'] = [rational(x) for x in self.grade_thresholds]
        return result

    @classmethod
    def from_dict(cls, document):
        try:
            reject_private_metadata(document)
            require(set(document) == set(cls().to_dict()), 'V2_POLICY_INVALID')
            values = dict(document)
            for key in ('min_valid_fraction', 'min_effect', 'min_mad_effect'):
                values[key] = fraction(values[key])
            require(type(values['grade_thresholds']) is list, 'V2_POLICY_INVALID')
            values['grade_thresholds'] = tuple(fraction(x) for x in values['grade_thresholds'])
            result = cls(**values)
            result.validate()
            return result
        except (TypeError, KeyError, AttributeError) as exc:
            raise BundleError('V2_POLICY_INVALID') from exc


@dataclass(frozen=True)
class ReadLimits:
    max_second_pass_bytes: int = 134_217_728
    max_total_read_bytes: int = 268_435_456
    max_rows_per_source: int = 1_000_000
    max_decoded_bytes: int = 536_870_912
    max_records_per_series: int = 1_000_000
    batch_rows: int = 16384

    def validate(self):
        require(all(type(x) is int and x > 0 for x in asdict(self).values()), 'V2_LIMIT_CONFIG')
        require(self.batch_rows <= 65536 and self.max_decoded_bytes <= 536_870_912, 'V2_LIMIT_CONFIG')


@dataclass(frozen=True)
class NativeComparisonBasis:
    """A declared local assumption, deliberately not a v1 verified receipt."""
    kind: str = 'same_capture_declared'
    stable_scale: bool = True
    stable_transform: bool = True
    stable_filters: bool = True
    stable_population: bool = True
    ownership: str = 'unknown'

    def validate(self):
        require(self.kind in ('same_capture_declared', 'synthetic_construction', 'documented'), 'V2_BASIS_INVALID')
        require(all(type(getattr(self, k)) is bool for k in
                    ('stable_scale', 'stable_transform', 'stable_filters', 'stable_population')), 'V2_BASIS_INVALID')
        require(self.ownership in ('own', 'remote', 'unknown'), 'V2_BASIS_INVALID')


@dataclass(frozen=True)
class CounterRateRecipe:
    basis: str
    transformation: str = 'counter_rate_nonnegative_v1'

    def validate(self):
        require(type(self.basis) is str and bool(self.basis) and
                self.transformation == 'counter_rate_nonnegative_v1', 'V2_COUNTER_RECIPE')
        reject_private_metadata(self.basis)


@dataclass(frozen=True)
class MetricsSidecar:
    """Immutable canonical snapshot. Validate against its dependencies before use."""
    document_json: str

    @property
    def document(self):
        return json.loads(self.document_json)


def signed_document(payload, prefix):
    return dict(**payload, analytical_sha256=digest(payload), document_id=identifier(prefix, payload))


def verify_signed(document, prefix):
    require(type(document) is dict and {'analytical_sha256', 'document_id'} <= set(document), 'V2_DOCUMENT')
    payload = {k: v for k, v in document.items() if k not in ('analytical_sha256', 'document_id')}
    require(document['analytical_sha256'] == digest(payload) and
            document['document_id'] == identifier(prefix, payload), 'V2_DOCUMENT_HASH')
    return payload
