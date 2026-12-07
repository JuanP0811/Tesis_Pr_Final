"""Baseline hashes captured before implementation: protected numerical code stays frozen."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tomllib

import pytest


PROTECTED = {
    'v2/aggregation.py': '05d25b603e819ccc8eedb2f202e2b7176df18021e15117e4c7a2ea918f5dcb74',
    'v2/detectors.py': '62e4c73908e87bef940210ba3719717b3a0a0ea95d28ff644713a28c93ba361c',
    'v2/diagnosis.py': '3771d9e61b4e0b3c3f547e9df8b32294deba4279cbf34847976041a853722601',
    'v2/export.py': '6f6afed34adc02724c33b2686738d786ab8b56e006e506959c7fb632eae1b2f0',
    'v2/observations.py': 'ce21cdd9f1d39fd33ff5a64e85f05386813aa6641820623cb6b5cf5ee8a742c7',
    'v2/ranking.py': 'c5a5045309cf0aecdc6badf8a2f1352c1db52409c30cf339d01736123df3ea3a',
    'v2/models.py': '06e626c8b45748f8cef461133820099fcc8f105bf421b00bc741ea951c58b37a',
    'v2/ranking_models.py': '4014b4a57c17b07ab9e5da4ab97bacd19623cc65857c97bf1a76bc2c0760a0cd',
    'v2/pilot_engine.py': 'd40b9a3ea9ddb6005884dd27a35298495142bc4dc58a28c60844f663f066ed02',
    'ranking_policy.py': 'c0200136719686ed8f76363a89e5d49f6e0ab34d22cb885087a5fcc63ec69114',
}
CORE = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize('name,expected', PROTECTED.items())
def test_protected_baseline_bytes(name, expected):
    assert hashlib.sha256((CORE/'src/rca_b0'/name).read_bytes()).hexdigest() == expected


def test_deviation_hash_tool():
    result = subprocess.run([sys.executable,'-B',str(CORE/'tools/verify_core_deviation.py'),
        str(CORE/'src/rca_b0')], capture_output=True, text=True, check=True)
    hashes = json.loads(result.stdout)
    assert list(hashes)==sorted(hashes)
    assert 'resources/v2-pilot.schema.json' in hashes
    for name, expected in PROTECTED.items():assert hashes[name]==expected
    assert all(name.endswith('.py') or name.startswith('resources/') and name.endswith('.json') for name in hashes)


def test_campaign_package_and_frozen_format_version():
    from rca_b0.v2.pilot_transport import VERSION
    metadata = tomllib.loads((CORE/'pyproject.toml').read_text(encoding='utf-8'))
    assert metadata['project']['name']=='rca-b0'
    assert metadata['project']['version']=='0.1.0+campana1'
    assert VERSION=='2.0.0-i5a'
