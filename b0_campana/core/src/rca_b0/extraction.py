"""Factual extraction orchestration and atomic new-output publication; no RCA."""
from dataclasses import asdict
from importlib.metadata import version
from pathlib import Path
import ctypes
import hashlib
import json
import os
import sys
import time
import uuid

from .access import BundleAccess, check_chain, DENIED_ROOT_PARTS
from .adapters.tabular_offline import normalize
from .contracts import strict_json, validate_manifest
from .errors import BundleError
from .ingestion import read_authorized_batches
from .logs import extract_logs
from .metrics import extract_metrics
from .models import EXTRACTOR_VERSION, ExtractionConfig, QualityIssue, canonical
from .traces import extract_traces


def memory_counters():
    if os.name != 'nt':
        return dict(working_set_bytes=None,peak_working_set_bytes=None,measurement='not_available_on_this_backend')
    try:
        from ctypes import wintypes
        class Counters(ctypes.Structure):
            _fields_=[('cb',wintypes.DWORD),('PageFaultCount',wintypes.DWORD),
                *[(name,ctypes.c_size_t) for name in ['PeakWorkingSetSize','WorkingSetSize','QuotaPeakPagedPoolUsage',
                    'QuotaPagedPoolUsage','QuotaPeakNonPagedPoolUsage','QuotaNonPagedPoolUsage','PagefileUsage','PeakPagefileUsage']]]
        c=Counters();c.cb=ctypes.sizeof(c)
        kernel=ctypes.WinDLL('kernel32',use_last_error=True);kernel.GetCurrentProcess.restype=wintypes.HANDLE
        psapi=ctypes.WinDLL('psapi',use_last_error=True)
        psapi.GetProcessMemoryInfo.argtypes=[wintypes.HANDLE,ctypes.c_void_p,wintypes.DWORD]
        if not psapi.GetProcessMemoryInfo(kernel.GetCurrentProcess(),ctypes.byref(c),c.cb):
            raise OSError('Memory counter unavailable')
        return dict(working_set_bytes=int(c.WorkingSetSize),peak_working_set_bytes=int(c.PeakWorkingSetSize),
                    measurement='Windows_GetProcessMemoryInfo_process_lifetime_peak_not_hard_quota')
    except Exception:
        return dict(working_set_bytes=None,peak_working_set_bytes=None,measurement='memory_measurement_failed')


def extract_bundle(input_root, manifest_name='run_manifest.json', config=None):
    config=config or ExtractionConfig();config.validate()
    started=time.monotonic();cpu_started=time.process_time()
    access=BundleAccess(input_root);raw_manifest=access.manifest_bytes(manifest_name)
    manifest=validate_manifest(strict_json(raw_manifest));access.authorize(manifest)
    manifest_sha=hashlib.sha256(raw_manifest).hexdigest()
    semantic=config.semantic_dict();semantic_sha=hashlib.sha256(canonical(semantic).encode()).hexdigest()
    facts=[];issues=[];source_audits=[]
    limits=manifest.data['technical_limits'];remaining=min(limits['max_input_bytes'],134217728)
    for descriptor in manifest.data['sources']:
        source_started=time.monotonic()
        audit=dict(source=descriptor['source'],alias=descriptor['alias'],sha256=descriptor['sha256'],availability=descriptor['availability'])
        if descriptor['availability']['status'] not in {'available','partial'}:
            audit.update(rows_examined=None,rows_pre=None,rows_post=None,rows_outside=None,read_status='not_available',facts=0)
            issues.append(QualityIssue(descriptor['alias'],'SOURCE_NOT_AVAILABLE',None,
                'No rows read or zero measurements imputed; declared '+descriptor['availability']['status']).to_dict())
            source_audits.append(audit);continue
        table,consumed,reading=read_authorized_batches(access,descriptor,remaining,min(limits['max_rows_per_source'],1000000),
                                                      config.batch_rows,config.max_decoded_bytes)
        remaining-=consumed
        frame=normalize(table,descriptor,manifest,manifest_sha,semantic_sha)
        adapter_seconds=time.monotonic()-source_started
        extractor={'metrics':extract_metrics,'logs':extract_logs,'traces':extract_traces}.get(descriptor['source'])
        if extractor is None:raise BundleError('EXTRACTOR_UNAVAILABLE')
        fs,qs,detail=extractor(frame,config);facts.extend(fs);issues.extend(qs)
        audit.update(read_status='read',rows_examined=len(frame.data),rows_pre=int(frame.data._phase.eq('PRE').sum()),
            rows_post=int(frame.data._phase.eq('POST').sum()),rows_outside=int(frame.data._phase.eq('OUT').sum()),
            timestamp_nulls=int(frame.data._time_ns.isna().sum()),
            rows_outside_includes_missing_timestamps=True,nulls_by_column={c:int(mask.sum()) for c,mask in frame.null_masks.items()},
            reading=reading,details=detail,facts=len(fs),adapter_seconds=adapter_seconds,
            source_wall_seconds=time.monotonic()-source_started,
            dataframe_logical_bytes=int(frame.data.memory_usage(deep=True).sum()),memory=memory_counters())
        source_audits.append(audit)
        if time.monotonic()-started>limits['max_wall_seconds']:raise BundleError('COOPERATIVE_TIME_LIMIT')
        del frame,table
    facts.sort(key=lambda f:f['fact_id']);issues=sorted({i['issue_id']:i for i in issues}.values(),key=lambda i:i['issue_id'])
    if len({f['fact_id'] for f in facts})!=len(facts):raise BundleError('DUPLICATE_FACT_ID')
    # allow_nan=False validates actual serialization, not only numeric masks.
    analytical=dict(facts_format_version='0.1.0',extractor_version=EXTRACTOR_VERSION,case_id=manifest.data['case_id'],
        run_id=manifest.data['run_id'],manifest_sha256=manifest_sha,semantic_config=semantic,
        semantic_config_sha256=semantic_sha,facts=facts,quality_issues=issues)
    analytical_sha=hashlib.sha256(canonical(analytical).encode()).hexdigest()
    audit=dict(extraction_format_version='0.1.0',extractor_version=EXTRACTOR_VERSION,
        case_id=manifest.data['case_id'],run_id=manifest.data['run_id'],manifest_sha256=manifest_sha,
        analytical_sha256=analytical_sha,fact_count=len(facts),quality_issue_count=len(issues),sources=source_audits,
        execution_config=asdict(config),files_read=access.audit,wall_seconds=time.monotonic()-started,
        cpu_seconds=time.process_time()-cpu_started,memory=memory_counters(),
        environment=dict(python=sys.version.split()[0],**{p:version(p) for p in ['numpy','pandas','pyarrow','jsonschema']}),
        isolation='OS_ISOLATION_NOT_VERIFIED',diagnosis_performed=False,llm_calls=0,llm_tokens=0,
        limitations=['verified_snapshot_of_whole_compressed_file','batched_decode_but_full_source_dataframe_and_exact_sample_quantiles',
            'cooperative_not_hard_RAM_CPU_time_limits','no_implicit_roles_or_status_protocol','no_inference_of_packet_loss_or_root_cause'])
    canonical(audit)
    return analytical,audit


def write_extraction(output_root,input_root,analytical,audit):
    out=Path(os.path.abspath(output_root));source=Path(input_root).resolve()
    if out==source or out.is_relative_to(source) or source.is_relative_to(out):raise BundleError('OUTPUT_OVERLAPS_INPUT')
    if any(part.casefold() in DENIED_ROOT_PARTS or 're2ob_' in part.casefold() for part in out.parts):raise BundleError('PRIVATE_OUTPUT_ROOT')
    if out.exists():raise BundleError('OUTPUT_ALREADY_EXISTS')
    if not out.parent.is_dir():raise BundleError('OUTPUT_PARENT_MISSING')
    check_chain(out.parent)
    staging=out.parent/('.extract-'+uuid.uuid4().hex);staging.mkdir()
    for name,obj in [('facts.json',analytical),('extraction_audit.json',audit)]:
        with (staging/name).open('x',encoding='utf-8') as f:
            json.dump(obj,f,ensure_ascii=False,sort_keys=True,indent=2,allow_nan=False)
    # Completed directory is only exposed after both JSONs serialize successfully.
    if out.exists():raise BundleError('OUTPUT_ALREADY_EXISTS')
    staging.rename(out)
    return dict(status='EXTRACTED',fact_count=len(analytical['facts']),quality_issue_count=len(analytical['quality_issues']),
                analytical_sha256=audit['analytical_sha256'],output_files=['facts.json','extraction_audit.json'],
                isolation='OS_ISOLATION_NOT_VERIFIED',diagnosis_performed=False)
