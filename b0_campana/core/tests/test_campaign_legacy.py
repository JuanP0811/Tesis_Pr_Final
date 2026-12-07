"""Byte hashes captured against untouched B0, before production edits."""
import hashlib
import json
from pathlib import Path

from campaign_support import artificial_pilot, deterministic_legacy, unit_bytes
from rca_b0.v2.pilot_cli import run_pilot, verify_pilot_publication


def test_legacy_publication_bytes(tmp_path, monkeypatch):
    permit, _ = artificial_pilot(tmp_path / 'input')
    deterministic_legacy(monkeypatch)
    output = tmp_path / 'output'
    run_pilot(permit, tmp_path / 'job', output, *unit_bytes(), integration_pilot=True, guard=False)
    verify_pilot_publication(output)
    actual = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(output.iterdir())}
    expected = json.loads((Path(__file__).with_name('campaign_legacy_hashes.json')).read_bytes())
    assert actual == expected
