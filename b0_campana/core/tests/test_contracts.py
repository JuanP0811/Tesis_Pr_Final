import copy
from importlib.resources import files
import json
from pathlib import Path

import pytest
from rca_b0.contracts import strict_json,validate_manifest
from rca_b0.errors import BundleError


def test_valid_contract(bundle):
    _,doc=bundle
    manifest=validate_manifest(doc)
    assert manifest.reference.start==0
    assert manifest.analysis.end_exclusive==1440


@pytest.mark.parametrize('raw',[b'{"x":1,"x":2}',b'{"x":NaN}',b'{"x":Infinity}',b'{"x":-Infinity}',b'[]',b'bad',b'\xff'])
def test_strict_json_rejects(raw):
    with pytest.raises(BundleError): strict_json(raw)


@pytest.mark.parametrize('key',['ground_truth','target_service','inject_time','egt_label','expected_fault','root_cause_service','scoring','fault_family','$ref','include'])
def test_extra_or_private_fields(bundle,key):
    _,doc=bundle
    doc[key]='forbidden'
    with pytest.raises(BundleError): validate_manifest(doc)


@pytest.mark.parametrize('slot',['network','plugins','discovery'])
def test_manifest_cannot_elevate_capabilities(bundle,slot):
    _,doc=bundle
    doc['read_capabilities'][slot]=True
    with pytest.raises(BundleError): validate_manifest(doc)


def test_duplicate_alias(bundle):
    _,doc=bundle
    doc['sources'][1]['alias']=doc['sources'][0]['alias']
    with pytest.raises(BundleError): validate_manifest(doc)


def test_duplicate_source(bundle):
    _,doc=bundle
    doc['sources'][1]['source']='metrics'
    with pytest.raises(BundleError): validate_manifest(doc)


@pytest.mark.parametrize('path',['../secret.parquet','/absolute','C:\\private','\\\\host\\share','data//x','data/./x','data/%2e%2e/file','data/x:stream','data/CON.parquet'])
def test_bad_paths_in_manifest(bundle,path):
    _,doc=bundle;doc['sources'][0]['relative_path']=path
    with pytest.raises(BundleError): validate_manifest(doc)


def test_inconsistent_unavailable(bundle):
    _,doc=bundle;doc['sources'][1]['relative_path']='data/'+doc['sources'][1]['alias']+'.parquet'
    with pytest.raises(BundleError): validate_manifest(doc)


@pytest.mark.parametrize('change',['duration','gap','overlap','timezone','unit','timestamp_column','extra_column_role','too_many_bytes'])
def test_contract_semantics(bundle,change):
    _,doc=bundle
    if change=='duration':doc['observation_windows']['reference']['end_exclusive']=59
    if change=='gap':
        doc['observation_windows']['analysis']={'start':721,'end_exclusive':1441}
    if change=='overlap':doc['observation_windows']['analysis']={'start':719,'end_exclusive':1439}
    if change=='timezone':doc['sources'][0]['timestamp']['timezone']='local'
    if change=='unit':doc['sources'][0]['timestamp']['unit']='unknown'
    if change=='timestamp_column':doc['sources'][0]['timestamp']['column']='value'
    if change=='extra_column_role':doc['sources'][0]['column_map']['other']='value'
    if change=='too_many_bytes':doc['technical_limits']['max_input_bytes']=999999999
    with pytest.raises(BundleError): validate_manifest(doc)


def test_packaged_schema_is_canonical_copy():
    canonical=Path(__file__).resolve().parents[1]/'schemas/run-manifest.schema.json'
    assert files('rca_b0').joinpath('resources/run-manifest.schema.json').read_bytes()==canonical.read_bytes()


def test_validation_defensive_copy(bundle):
    _,doc=bundle
    validated=validate_manifest(doc)
    doc['observation_windows']['reference']['start']=88
    assert validated.reference.start==0 and validated.data['observation_windows']['reference']['start']==0


def test_yaml_executable_input_not_supported():
    with pytest.raises(BundleError,match='INVALID_JSON'):
        strict_json(b'!!python/object/apply:os.system [fictional-command]')
