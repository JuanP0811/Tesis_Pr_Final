"""Persist installation and synthetic-test gate; no real data or private mapping."""
from pathlib import Path
import hashlib
from importlib.metadata import distributions
import json
import platform
import sys
import xml.etree.ElementTree as ET


def main():
    root=Path(__file__).resolve().parents[1]
    report=root/'reports'
    junit=report/'P7_1_A_synthetic_tests_final.xml'
    suite=ET.parse(junit).getroot().find('testsuite')
    assert suite is not None
    failures=int(suite.attrib['failures']);errors=int(suite.attrib['errors'])
    tests=int(suite.attrib['tests']);skipped=int(suite.attrib['skipped'])
    assert tests>0 and failures==errors==0
    config=(Path(sys.prefix)/'pyvenv.cfg').read_text(encoding='utf-8').lower()
    assert 'include-system-site-packages = false' in config
    versions={d.metadata['Name']:d.version for d in distributions()}
    state=dict(python=sys.version,executable=sys.executable,platform=platform.platform(),
        venv_verified=sys.prefix!=sys.base_prefix,system_site_packages=False,
        dependencies=dict(sorted(versions.items())),pip_version=versions.get('pip'),
        synthetic_tests=dict(tests=tests,passed=tests-skipped,skipped=skipped,failures=failures,errors=errors,
            junit_file=junit.name,junit_sha256=hashlib.sha256(junit.read_bytes()).hexdigest(),seconds=float(suite.attrib['time'])),
        isolation='OS_ISOLATION_NOT_VERIFIED',real_data_access_authorized_only_after_synthetic_gate=True)
    target=report/'P7_1_A_environment_and_test_gate.json'
    if target.exists():
        assert json.loads(target.read_text(encoding='utf-8'))==state,'No sobrescribir un gate de pruebas diferente'
    else:
        with target.open('x',encoding='utf-8') as f: json.dump(state,f,ensure_ascii=False,indent=2)
    print(json.dumps(state,ensure_ascii=False,indent=2))


if __name__=='__main__':main()
