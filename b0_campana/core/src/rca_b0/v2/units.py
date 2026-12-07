"""Read-only reuse of existing advisory units; no discovery or physical conversion."""
from dataclasses import dataclass
import hashlib
import json

from ..contracts import strict_json
from ..models import canonical
from ..rule_models import digest, require


@dataclass(frozen=True)
class UnitsContext:
    snapshot_json: str

    @classmethod
    def from_bytes(cls, registry_bytes, operational_bytes):
        registry, operational = strict_json(registry_bytes), strict_json(operational_bytes)
        registry_sha = hashlib.sha256(registry_bytes).hexdigest()
        require(registry.get('registry_version') == '1.0.0' and operational.get('version') == '2.0.0' and
                registry.get('activated') is False and operational.get('activated') is False and
                operational.get('supersedes_physical_confirmations') is False, 'V2_UNITS_CONTRACT')
        require(operational.get('prior_registry', {}).get('sha256') == registry_sha, 'V2_UNITS_PRIOR_HASH')
        # Only advisory field metadata is projected. Never follow paths, occurrences or URLs.
        fields = []
        prior = {r['id']: r for r in registry['fields']}
        require(len(prior) == len(registry['fields']), 'V2_UNITS_DUPLICATE')
        seen = set()
        for row in operational['fields']:
            key = row['id']
            require(key not in seen and key in prior, 'V2_UNITS_FIELD')
            seen.add(key)
            old = prior[key]
            require((row['source'], row['field']) == (old['source'], old['field']), 'V2_UNITS_FIELD')
            fields.append(dict(id=key, source=row['source'], field=row['field'],
                registry_status=old['status'], verified_unit=old['verified_unit'],
                physical_unit_status=row['physical_unit_status'], exported_unit=row['exported_unit'],
                operational_kind=row['operational_kind'], operational_policy=row['operational_policy'],
                scope='advisory_field_metadata_not_capture_certification'))
        return cls(canonical(dict(registry_sha256=registry_sha,
            operational_sha256=hashlib.sha256(operational_bytes).hexdigest(),
            activated=False, fields=sorted(fields, key=lambda x: x['id']))))

    @property
    def sha256(self):
        return digest(json.loads(self.snapshot_json))

    def field_reference(self, source, field):
        snapshot = json.loads(self.snapshot_json)
        row = next((r for r in snapshot['fields'] if r['source'] == source and r['field'] == field), None)
        return dict(context_sha256=self.sha256, registry_sha256=snapshot['registry_sha256'],
            operational_sha256=snapshot['operational_sha256'], matched_field=row,
            applied_conversion=False, physical_certification=False)
