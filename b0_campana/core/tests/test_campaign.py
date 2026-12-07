"""Configurable-window and explicit campaign-permit regressions, entirely artificial."""
import copy
import hashlib
import json
import subprocess
import sys

import pytest

from campaign_support import artificial_pilot, unit_bytes
from rca_b0.contracts import validate_manifest
from rca_b0.errors import BundleError
from rca_b0.fact_catalog import validate_catalog
from rca_b0.models import identity
from rca_b0.rule_models import digest
from rca_b0.v2.pilot_cli import run_pilot, verify_pilot_publication, validate_envelope
from rca_b0.v2.pilot_transport import PilotPermit, project_manifest


@pytest.mark.parametrize('pre,post', [(300,300),(120,240),(120,280),(720,720),(60,3600),(3600,60)])
def test_manifest_variable_windows(bundle, pre, post):
    _, doc = bundle
    doc['observation_windows'] = dict(reference=dict(start=0,end_exclusive=pre),
        analysis=dict(start=pre,end_exclusive=pre+post))
    assert validate_manifest(doc).data['observation_windows'] == doc['observation_windows']


@pytest.mark.parametrize('phase', ['reference','analysis'])
@pytest.mark.parametrize('duration', [59,3601])
def test_manifest_duration_rejected(bundle, phase, duration):
    _, doc = bundle
    window = doc['observation_windows'][phase]
    window['end_exclusive'] = window['start'] + duration
    with pytest.raises(BundleError, match='^WINDOW_DURATION$'):
        validate_manifest(doc)


@pytest.mark.parametrize('offset', [-1,1])
def test_manifest_contiguity(bundle, offset):
    _, doc = bundle
    doc['observation_windows']['analysis']['start'] += offset
    doc['observation_windows']['analysis']['end_exclusive'] += offset
    with pytest.raises(BundleError, match='^WINDOW_CONTIGUITY$'):
        validate_manifest(doc)


@pytest.mark.parametrize('pre,post', [(300,300),(120,240),(120,280),(720,720)])
def test_end_to_end_windows_and_direct_occupancy(tmp_path, pre, post):
    permit, times = artificial_pilot(tmp_path/'input', pre, post, multimodal=True)
    output = tmp_path/'output'
    result = run_pilot(permit,tmp_path/'job',output,*unit_bytes(),integration_pilot=True,guard=False)
    assert result['status'] == 'I5A_COMPATIBLE_PILOT'
    verify_pilot_publication(output)
    facts = json.loads((output/'facts.json').read_bytes())['frozen_contract_view']
    audit = json.loads((output/'extraction_audit.json').read_bytes())['frozen_contract_view']
    raw = (tmp_path/'job/neutral_snapshot/run_manifest.json').read_bytes()
    validate_catalog(facts,audit,raw)
    windows = project_manifest(permit)
    for fact in facts['facts']:
        if fact['source'] != 'metrics' or fact['statistic'] != 'distribution_summary':continue
        window = windows['reference' if fact['phase']=='PRE' else 'analysis']
        observed = len({t for t in times if window['start'] <= t < window['end_exclusive']})
        coverage = fact['value']['temporal_coverage']
        assert coverage['observed_second_bins'] == observed == 9
        assert coverage['second_bin_occupancy'] == observed / (window['end_exclusive']-window['start'])
    view = json.loads((output/'series_observations_v2.json').read_bytes())['frozen_contract_view']
    series = view['analytical']['metrics']['analytical']['series'][0]
    for phase in ('PRE','POST'):
        assert {b['block'] for b in series['phases'][phase]['bins']} == {0,1,2}
    # A self-consistently rehashed fact with the old denominator must still fail replay.
    if pre != 720:
        corrupt = copy.deepcopy(facts)
        fact = next(f for f in corrupt['facts'] if f['source']=='metrics' and f['statistic']=='distribution_summary' and f['phase']=='PRE')
        fact['value']['temporal_coverage']['second_bin_occupancy'] = 9/720
        fact['fact_id'] = identity('fact-', {k:v for k,v in fact.items() if k!='fact_id'})
        changed_audit = audit | {'analytical_sha256': digest(corrupt)}
        with pytest.raises(BundleError, match='FACT_COVERAGE'):
            validate_catalog(corrupt,changed_audit,raw)


@pytest.mark.parametrize('pre,post,gap', [(59,300,0),(300,3601,0),(300,300,1),(300,300,-1)])
def test_project_windows_rejected(tmp_path, pre, post, gap):
    permit, _ = artificial_pilot(tmp_path/'input')
    p = permit.document
    file = tmp_path/'input'/p['manifest_file']
    doc = json.loads(file.read_bytes())
    start = doc['temporal_policy']['reference']['start']
    doc['temporal_policy']['reference']['end'] = start+pre
    doc['temporal_policy']['analysis'] = dict(start=start+pre+gap,end=start+pre+gap+post)
    file.write_bytes(json.dumps(doc).encode())
    p['manifest_sha256'] = hashlib.sha256(file.read_bytes()).hexdigest()
    with pytest.raises(BundleError, match='PILOT_WINDOWS'):
        project_manifest(PilotPermit.from_document(p))


def test_campaign_publication(tmp_path):
    permit, _ = artificial_pilot(tmp_path/'input',300,300,case='case-2001',
        purpose='campaign_evaluation',excluded_from_reserved=False,campaign_scope=['case-2001','case-2029'])
    output = tmp_path/'output'
    run_pilot(permit,tmp_path/'job',output,*unit_bytes(),integration_pilot=True,guard=False)
    verify_pilot_publication(output)
    for path in output.iterdir():
        assert b'development_integration' not in path.read_bytes()
        if path.suffix!='.json' or path.name in ('completion_manifest.json','evidence_package.json'):continue
        doc = json.loads(path.read_bytes())
        assert doc['purpose']=='campaign_evaluation'
        assert doc['provenance']['excluded_from_reserved'] is False
        assert doc['provenance']['campaign_scope_sha256']==digest(permit.document)
    report = json.loads((output/'run_report_v2.json').read_bytes())
    assert report['frozen_contract_view']['purpose']=='campaign_evaluation'
    for change in ({'excluded_from_reserved':True},{'campaign_scope_sha256':'bad'}):
        corrupt = report | {'provenance': report['provenance'] | change}
        with pytest.raises(BundleError,match='PILOT_SCHEMA'):validate_envelope('run_report_v2',corrupt)


def test_explicit_development_case(tmp_path):
    permit, _ = artificial_pilot(tmp_path/'input',120,240,case='case-dev0001',purpose='development_integration')
    output = tmp_path/'output'
    run_pilot(permit,tmp_path/'job',output,*unit_bytes(),integration_pilot=True,guard=False)
    verify_pilot_publication(output)
    report = json.loads((output/'run_report_v2.json').read_bytes())
    assert report['purpose']=='development_integration_not_reserved_evaluation'
    assert report['frozen_contract_view']['purpose']=='development_integration'
    assert report['provenance']['excluded_from_reserved'] is True
    assert 'campaign_scope_sha256' not in report['provenance']


@pytest.mark.parametrize('change,code', [
    ({'excluded_from_reserved':True},'PILOT_AUTHORIZATION'),
    ({'campaign_scope':['case-2029']},'PILOT_PERMIT'),
    ({'campaign_scope':None},'PILOT_PERMIT'),
    ({'campaign_scope':[]},'PILOT_PERMIT'),
    ({'campaign_scope':['case-7001']*2},'PILOT_PERMIT'),
    ({'campaign_scope':['case-7001']+[f'case-{i:04}' for i in range(64)]},'PILOT_PERMIT'),
    ({'campaign_scope':['case-7001','case-dev001']},'PILOT_PERMIT'),
    ({'authorization_basis':'  '},'PILOT_AUTHORIZATION'),
    ({'data_kind':'unknown'},'PILOT_DATA_KIND'),
    ({'unknown_key':True},'PILOT_PERMIT'),
])
def test_invalid_campaign_permits(tmp_path, change, code):
    permit, _ = artificial_pilot(tmp_path/'input')
    doc = permit.document | dict(purpose='campaign_evaluation',excluded_from_reserved=False,campaign_scope=['case-7001']) | change
    with pytest.raises(BundleError,match='^'+code+'$'):PilotPermit.from_document(doc)


@pytest.mark.parametrize('extra', [
    {'purpose':'campaign_evaluation','excluded_from_reserved':False},
    {'purpose':'development_integration','campaign_scope':['case-7001']},
    {'campaign_scope':['case-7001']}, {'unknown_key':True}, {'purpose':'unknown'},
    {'purpose':None}, {'purpose':'campaign_evaluation','campaign_scope':['case-7001'],'data_kind':None},
])
def test_invalid_permit_key_sets(tmp_path, extra):
    permit, _ = artificial_pilot(tmp_path/'input')
    with pytest.raises(BundleError):PilotPermit.from_document(permit.document | extra)


@pytest.mark.parametrize('purpose', ['development_integration','campaign_evaluation'])
def test_missing_data_kind_rejected(tmp_path, purpose):
    permit, _ = artificial_pilot(tmp_path/'input')
    doc = permit.document | {'purpose':purpose}
    if purpose=='campaign_evaluation':doc.update(excluded_from_reserved=False,campaign_scope=['case-7001'])
    del doc['data_kind']
    with pytest.raises(BundleError,match='^PILOT_PERMIT$'):PilotPermit.from_document(doc)


def test_campaign_guarded_cli(tmp_path):
    permit, _ = artificial_pilot(tmp_path/'input',300,300,case='case-2001',multimodal=True,
        purpose='campaign_evaluation',excluded_from_reserved=False,campaign_scope=['case-2001'])
    (tmp_path/'permit.json').write_text(permit.document_json,encoding='utf-8')
    for name, raw in zip(('registry.json','operational.json'),unit_bytes()):(tmp_path/name).write_bytes(raw)
    result = subprocess.run([sys.executable,'-B','-m','rca_b0.v2.pilot_cli','run',
        '--permit',str(tmp_path/'permit.json'),'--job-root',str(tmp_path/'job'),'--output-root',str(tmp_path/'output'),
        '--units-registry',str(tmp_path/'registry.json'),'--operational-units',str(tmp_path/'operational.json'),
        '--integration-pilot'],capture_output=True,text=True)
    assert result.returncode==0,result.stderr
    verify_pilot_publication(tmp_path/'output')


def test_scope_maximum_and_development_id_format(tmp_path):
    scope = ['case-dev0001']+[f'case-{i:04}' for i in range(63)]
    permit, _ = artificial_pilot(tmp_path/'input',case='case-dev0001',purpose='campaign_evaluation',
        excluded_from_reserved=False,campaign_scope=scope)
    assert len(permit.document['campaign_scope'])==64
