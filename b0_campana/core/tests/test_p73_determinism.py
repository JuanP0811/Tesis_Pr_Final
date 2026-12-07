import copy
import hashlib
import json
from pathlib import Path
import subprocess
import sys

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from rca_b0.extraction import extract_bundle
from rca_b0.launcher import run_pipeline
from p73_synthetic import fixture, load_output, pin_manifest, rewrite_config


def test_profile_registry_permutations_preserve_analytical_outputs(tmp_path):
    _, cfg, source, settings, destination = fixture(tmp_path/'capture')
    first = run_pipeline(source, settings, destination, synthetic_only=True)
    for name in ('rule_configuration', 'semantic_registry'):
        obj = copy.deepcopy(cfg[name])
        for key in ('profiles', 'entries', 'proofs'):
            if key in obj: obj[key].reverse()
        rewrite_config(settings, name, obj)
    second = run_pipeline(source, settings, destination.parent/'permuted', synthetic_only=True)
    assert first['analytical_sha256'] == second['analytical_sha256']
    assert load_output(destination)['diagnosis'] == load_output(destination.parent/'permuted')['diagnosis']


@pytest.mark.parametrize('name', ['service-a', 'service-z', 'frontendservice'])
def test_neutral_service_renaming_changes_keys_not_eligibility(tmp_path, name):
    _, _, source, settings, destination = fixture(tmp_path/'capture', states={name: (1., 3., 5., 7.)}, intrinsic=(name,))
    run_pipeline(source, settings, destination, synthetic_only=True)
    diagnosis = load_output(destination)['diagnosis']
    assert diagnosis['status'] == 'hypothesis'
    assert next(c for c in diagnosis['candidate_services'] if c['service_key'] == diagnosis['selected_service'])['display_name'] == name


@pytest.mark.parametrize('unit,factor', [('s', 1), ('ms', 1000), ('us', 1000000)])
def test_actual_pipeline_keeps_half_open_windows_with_declared_integer_units(tmp_path, unit, factor):
    _, cfg, source, settings, destination = fixture(tmp_path/'capture', 'insufficiency')
    manifest = json.loads((source/'run_manifest.json').read_text(encoding='utf-8'))
    desc = next(s for s in manifest['sources'] if s['source'] == 'metrics')
    path = source/desc['relative_path']
    table = pa.table({'time': pa.array([0, 719*factor, 720*factor, 1439*factor, 1440*factor, None], type=pa.int64()),
                      'service-a_state': [1., 3., 5., 7., 9., 11.]})
    pq.write_table(table, path)
    desc['sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()
    desc['timestamp']['unit'] = unit
    next(u for u in desc['units'] if u['field'] == 'time')['unit'] = unit
    pin_manifest(source, settings, manifest)
    rewrite_config(settings, 'semantic_registry', dict(registry_version='1.0.0', entries=[], proofs=[]))
    rewrite_config(settings, 'technical_contracts', {})
    run_pipeline(source, settings, destination, synthetic_only=True)
    metrics = next(s for s in load_output(destination)['run_report']['sources'] if s['source'] == 'metrics')
    assert (metrics['rows_pre'], metrics['rows_post'], metrics['rows_outside'], metrics['timestamp_nulls']) == (2, 2, 2, 1)


def test_optimized_cli_has_identical_analytical_hash(tmp_path):
    _, _, source, settings, destination = fixture(tmp_path/'capture')
    expected = run_pipeline(source, settings, destination, synthetic_only=True)
    other = destination.parent/'optimized'
    proc = subprocess.run([sys.executable, '-O', '-I', '-B', '-m', 'rca_b0', 'run', '--input-root', str(source),
        '--configuration-root', str(settings), '--output-root', str(other), '--synthetic-only'], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout)['analytical_sha256'] == expected['analytical_sha256']
    assert load_output(other)['diagnosis'] == load_output(destination)['diagnosis']


def test_cli_help_and_historical_inspect_still_work(tmp_path):
    _, _, source, settings, destination = fixture(tmp_path/'capture')
    help_run = subprocess.run([sys.executable, '-I', '-m', 'rca_b0', 'run', '--help'], capture_output=True, text=True)
    assert help_run.returncode == 0 and '--configuration-root' in help_run.stdout and '--synthetic-only' in help_run.stdout
    inspection = subprocess.run([sys.executable, '-I', '-m', 'rca_b0', 'inspect', '--input-root', str(source)], capture_output=True, text=True)
    assert inspection.returncode == 0 and not json.loads(inspection.stdout)['diagnosis_performed']
    assert not destination.exists()


def test_exact_factual_transport_duplicates_and_permutation_do_not_change_analytics(tmp_path):
    from p73_synthetic import evaluate
    from p72_synthetic import refresh
    f, cfg, *_ = fixture(tmp_path/'capture')
    expected = evaluate(f, cfg)
    g = copy.deepcopy(f)
    doc, audit, raw = g['inputs']
    doc['facts'].reverse()
    doc['facts'].append(copy.deepcopy(doc['facts'][0]))
    refresh(doc, audit)
    actual = evaluate(g, cfg)
    assert expected['analytical_sha256'] == actual['analytical_sha256']
    assert actual['diagnosis'] == expected['diagnosis']
    assert actual['rule_run']['audit']['exact_fact_duplicates_ignored'] == 1


def test_new_runtime_has_no_assert_dynamic_eval_private_or_llm_imports():
    import ast
    import rca_b0
    root = Path(rca_b0.__file__).parent
    for name in ('final_contracts.py', 'pipeline.py', 'evidence.py', 'diagnosis.py', 'run_report.py', 'publishing.py', 'launcher.py'):
        tree = ast.parse((root/name).read_text(encoding='utf-8'))
        assert not any(isinstance(node, ast.Assert) for node in ast.walk(tree))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                assert node.func.id not in ('eval', 'exec', '__import__')
            if isinstance(node, ast.ImportFrom):
                assert not (node.module or '').startswith(('evaluator_private', 'experiment_controller', 'openai', 'anthropic'))
