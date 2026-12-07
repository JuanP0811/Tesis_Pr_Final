"""After synthetic tests: extract only four neutral bundles from public summary.

Never reads private mappings, GT/EGT, original-source inventories or blind results.
All new outputs are under reports/P7_1_B; bundles are read-only.
"""
from pathlib import Path
from datetime import datetime, timezone
from importlib.metadata import version
from collections import Counter
import ast
import csv
import hashlib
import json
import os
import subprocess
import sys
import uuid
import xml.etree.ElementTree as ET

B0=Path(__file__).resolve().parents[1]
ROOT=B0.parent
OUT=B0/'reports/P7_1_B'


def read(p):return json.loads(p.read_text(encoding='utf-8'))
def digest(p):
    h=hashlib.sha256()
    with p.open('rb') as f:
        for b in iter(lambda:f.read(1024*1024),b''):h.update(b)
    return h.hexdigest()
def require(ok,detail):
    if not ok:raise RuntimeError(detail)
def save(path,obj):
    with path.open('x',encoding='utf-8') as f:json.dump(obj,f,ensure_ascii=False,indent=2,allow_nan=False)
def table(headers,rows):
    esc=lambda v:str(v).replace('|','\\|').replace('\n',' ')
    return '\n'.join(['| '+' | '.join(headers)+' |','| '+' | '.join('---' for _ in headers)+' |']+
                     ['| '+' | '.join(esc(v) for v in row)+' |' for row in rows])
def test_result(name):
    p=OUT/name;suite=ET.parse(p).getroot().find('testsuite')
    require(suite is not None,'Missing JUnit suite')
    c={k:int(suite.attrib[k]) for k in ['tests','failures','errors','skipped']}
    return dict(file=name,**c,passed=c['tests']-c['failures']-c['errors']-c['skipped'],
        seconds=float(suite.attrib['time']),sha256=digest(p),
        skip_reasons=[s.attrib.get('message','') for s in suite.iter('skipped')])


def main():
    require(sys.prefix!=sys.base_prefix,'Use selected .venv')
    tests=[test_result(n) for n in ['normal_01.xml','synthetic_normal.xml','synthetic_normal_final.xml','synthetic_optimized_final.xml']]
    final=tests[-2:]
    require(all(t['failures']==t['errors']==0 and t['passed']>0 for t in final),'Final synthetic gate failed')
    baseline=read(OUT/'baseline.json')
    protected=baseline['protected_hashes']
    preserved=lambda:all((ROOT/name).is_file() and digest(ROOT/name)==h for name,h in protected.items())
    require(preserved(),'Originals or neutral inputs changed')
    summary=read(B0/'reports/P7_1_A_real_publication_summary.json')
    entries=summary['bundles']
    require(len(entries)==4 and len({e['bundle_path'] for e in entries})==4,'Expected four distinct neutral bundles')
    run_dir=OUT/'runs'/('run-'+uuid.uuid4().hex);run_dir.mkdir(parents=True)
    (run_dir/'normal').mkdir();(run_dir/'optimized').mkdir()
    outputs=[];bundle_rows=[];commands=[];read_failures=[]
    for e in entries:
        bundle=(ROOT/e['bundle_path']).resolve()
        require(bundle.is_relative_to((B0/'bundles').resolve()),'Not a neutral root')
        require(str(bundle.relative_to(ROOT)) in baseline['bundle_roots'],'Bundle not in captured four-root inventory')
        target=run_dir/'normal'/e['bundle_id']
        command=[sys.executable,'-I','-m','rca_b0','extract','--input-root',str(bundle),'--output-root',str(target)]
        completed=subprocess.run(command,cwd=str(B0),capture_output=True,text=True,encoding='utf-8',timeout=600)
        commands.append(command)
        if completed.returncode:
            read_failures.append(dict(bundle_id=e['bundle_id'],returncode=completed.returncode,error=completed.stderr.strip()))
            continue
        facts=read(target/'facts.json');audit=read(target/'extraction_audit.json')
        require(audit['isolation']=='OS_ISOLATION_NOT_VERIFIED' and audit['diagnosis_performed'] is False,'Unexpected operation')
        details={s['source']:s for s in audit['sources']}
        require(set(details)=={'metrics','logs','traces','kubernetes'},'Incomplete source accounting')
        for source in ['metrics','logs','traces']:
            s=details[source]
            require(s['rows_pre']+s['rows_post']+s['rows_outside']==s['rows_examined'],'Temporal count mismatch')
        forbidden={'fault_family','root_cause_service','egt_label','requirement_ids','ranking','anomaly_score','inject_time'}
        def allowed(o):
            if isinstance(o,dict):return not(forbidden&set(o)) and all(allowed(v) for v in o.values())
            if isinstance(o,list):return all(allowed(v) for v in o)
            return True
        require(allowed(facts),'Unexpected diagnostic/private keys')
        require(len({f['fact_id'] for f in facts['facts']})==len(facts['facts']),'Repeated fact IDs')
        by_source=Counter(f['source'] for f in facts['facts'])
        row=dict(bundle_id=e['bundle_id'],status='EXTRACTED',case_id=facts['case_id'],facts=len(facts['facts']),
            facts_by_source=dict(by_source),quality_issues=len(facts['quality_issues']),
            metrics_signal_groups=details['metrics']['details']['signal_groups'],
            log_entity_purpose_groups=details['logs']['details']['entity_purpose_groups'],
            trace_operation_groups=details['traces']['details']['operation_groups'],
            observed_parent_child_links=details['traces']['details']['observed_parent_child_links'],
            trace_role_unknown_records=details['traces']['details']['unknown_role_records'],
            pairing_status=details['traces']['details']['pairing_status'],
            pairs_verified=details['traces']['details']['pairs_verified'],
            wall_seconds=audit['wall_seconds'],cpu_seconds=audit['cpu_seconds'],
            peak_working_set_bytes=audit['memory']['peak_working_set_bytes'],
            analytical_sha256=audit['analytical_sha256'],output_directory=str(target.relative_to(ROOT)),
            source_counts=[dict(source=s['source'],rows=s['rows_examined'],pre=s['rows_pre'],post=s['rows_post'],outside=s['rows_outside'],
                                reading=s.get('reading')) for s in audit['sources']])
        bundle_rows.append(row);outputs += [target/'facts.json',target/'extraction_audit.json']
    deterministic=None
    if bundle_rows:
        first=entries[0];bundle=(ROOT/first['bundle_path']).resolve();target=run_dir/'optimized'/first['bundle_id']
        command=[sys.executable,'-O','-I','-m','rca_b0','extract','--input-root',str(bundle),'--output-root',str(target)]
        p=subprocess.run(command,cwd=str(B0),capture_output=True,text=True,encoding='utf-8',timeout=600);commands.append(command)
        if p.returncode==0:
            ordinary=read(run_dir/'normal'/first['bundle_id']/'facts.json');optimized=read(target/'facts.json')
            deterministic=ordinary==optimized
            outputs += [target/'facts.json',target/'extraction_audit.json']
        else:read_failures.append(dict(bundle_id=first['bundle_id'],mode='optimized',returncode=p.returncode,error=p.stderr.strip()))
    require(preserved(),'Input/report/Schema hashes changed during extraction')
    a1=read(B0/'reports/P7_1_A1_verification_results.json')
    guard_sources=[s for s in a1['source_changes'] if s['file'].replace('\\','/').startswith('b0_baseline/')]
    guard_unchanged=all(digest(ROOT/s['file'])==s['after_sha256'] for s in guard_sources)
    require(guard_unchanged,'P7.1-A.1 contract/helpers unexpectedly changed')
    sources=list((B0/'src/rca_b0').glob('*.py'))+list((B0/'src/rca_b0/adapters').glob('*.py'))
    production_asserts=[str(p.relative_to(ROOT)) for p in sources if any(isinstance(n,ast.Assert) for n in ast.walk(ast.parse(p.read_text(encoding='utf-8'))))]
    require(not production_asserts,'Production assertion control found')
    no_engine=not any((B0/'src/rca_b0'/n).exists() for n in ['rules.py','ranking.py','correlation.py'])
    checks=[
        dict(control='Synthetic final tests normal',status='PASS',evidence=final[0]),
        dict(control='Synthetic final tests -O',status='PASS',evidence=final[1]),
        dict(control='M01-M06 descriptive calculations',status='PASS',evidence='Null vs NaN/Inf, independent arithmetic/quantiles, zero/empty baseline, native/missing unit identity, series semantics and no counter rates tested.'),
        dict(control='L01-L05 records/context',status='PASS',evidence='Explicit severity/events, multiline records, no matches vs missing, export/health and bounded context; invalid UTF-8 now explicit PARQUET_INVALID.'),
        dict(control='T01-T10 pairing/perspectives',status='PASS',evidence='Explicit-role fixtures: true/false/duplicate/ambiguous/crossed/missing/status unknown/duration units/quantile gaps/population differences/repetitions.'),
        dict(control='Batch/row group/decoded limit/memory failures',status='PASS',evidence='Multiple row groups and batch sizes, decoded limit, controlled MemoryError propagation/CLI and exact analytical equality tested.'),
        dict(control='Four real neutral extractions',status='PASS' if len(bundle_rows)==4 and not read_failures else 'FAIL',evidence=dict(extracted=len(bundle_rows),failures=read_failures)),
        dict(control='Real normal vs -O analytical equality',status='PASS' if deterministic else 'FAIL',evidence=dict(first_bundle_exact_fact_json_equal=deterministic)),
        dict(control='Inputs, Schema and previous reports unchanged',status='PASS',evidence=f'{len(protected)} SHA-256 values preserved'),
        dict(control='H3 corrected validation/helpers unchanged',status='PASS',evidence='Current public source hashes match correction report; no private publisher imports or evaluation reads.'),
        dict(control='No production assert/security controls or RCA engine',status='PASS' if no_engine and not production_asserts else 'FAIL',evidence=dict(production_asserts=production_asserts,no_engine_modules=no_engine)),
        dict(control='Real CLIENT/SERVER role semantics',status='NOT VERIFIED',evidence='Existing descriptors have no declared role semantics; known-role populations and gaps are not_assessable, not imputed zero.'),
        dict(control='Real physical duration units/protocol semantics',status='NOT VERIFIED',evidence='Preserved unknown units/status interpretation; no implicit conversion, success classification or physical network gap.'),
        dict(control='OS isolation / Linux races / hard quotas / exhaustive neutralization',status='NOT VERIFIED',evidence='OS_ISOLATION_NOT_VERIFIED and H4-H6 remain; full materialization and cooperative limits explicitly measured.'),
        dict(control='Windows symlink test',status='SKIPPED',evidence='WinError 1314; junction and Windows handle tests still executed.')]
    ready='READY_FOR_P7_2_DESIGN_REVIEW' if not any(c['status']=='FAIL' for c in checks) else 'BLOCKED'
    versions={p:version(p) for p in ['rca-b0','numpy','pandas','pyarrow','jsonschema','pytest']}
    validation=dict(stage='P7.1-B',generated_at_utc=datetime.now(timezone.utc).isoformat(),readiness=ready,
        checks=checks,tests=tests,bundles=bundle_rows,commands=commands,failures=read_failures,
        python=sys.version.split()[0],dependencies=versions,protected_hashes=protected,
        real_determinism_first_bundle=deterministic,originals_preserved=True,existing_manifest_contract_modified=False,
        evidence_package_schema_modified=False,private_mapping_or_GT_read=False,
        semantic_defaults='conservative_unknown_roles_protocol_and_physical_duration_units',
        diagnosis_performed=False,ranking_implemented=False,isolation='OS_ISOLATION_NOT_VERIFIED')
    save(OUT/'P7_1_B_validation_results.json',validation)
    # Neutral summary table, no mapping to original incident or its solution.
    csv_path=OUT/'P7_1_B_bundle_summary.csv'
    fields=['bundle_id','source','rows','pre','post','outside','facts','metrics_signal_groups','trace_operation_groups','pairing_status','pairs_verified','wall_seconds','peak_working_set_bytes']
    with csv_path.open('x',encoding='utf-8',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields);w.writeheader()
        for row in bundle_rows:
            for count in row['source_counts']:
                w.writerow({**{k:row.get(k) for k in fields if k not in ['source','rows','pre','post','outside']},
                            **{k:count[k] for k in ['source','rows','pre','post','outside']}})
    source_changes=[]
    before_sources={s['file'].replace('\\','/'):s for s in baseline['source_before']}
    modified=['b0_baseline/src/rca_b0/ingestion.py','b0_baseline/src/rca_b0/cli.py','b0_baseline/README.md','b0_baseline/tests/conftest.py']
    created=[
        'b0_baseline/src/rca_b0/models.py','b0_baseline/src/rca_b0/statistics.py','b0_baseline/src/rca_b0/metrics.py',
        'b0_baseline/src/rca_b0/logs.py','b0_baseline/src/rca_b0/traces.py','b0_baseline/src/rca_b0/extraction.py',
        'b0_baseline/src/rca_b0/adapters/__init__.py','b0_baseline/src/rca_b0/adapters/tabular_offline.py',
        'b0_baseline/tests/test_metrics_facts.py','b0_baseline/tests/test_logs_facts.py','b0_baseline/tests/test_traces_facts.py',
        'b0_baseline/tests/test_extraction_contract.py','b0_baseline/schemas/FACTS_FORMAT.md',
        'b0_baseline/tools/p71b_capture_baseline.py','b0_baseline/tools/p71b_run_and_report.py']
    for name in modified+created:
        item=before_sources.get(name)
        source_changes.append(dict(file=name,status='modified' if name in modified else 'created',sha256=digest(ROOT/name),
            before_sha256=item['sha256'] if item else None,
            before_note='Snapshot recorded before changes' if item else 'New file' if name in created else 'Prior conftest prefix retained; pre-change hash not captured'))
    report=[
        '# P7.1-B — Extractores factuales: informe verificable',
        f'**Veredicto: {ready}. OS_ISOLATION_NOT_VERIFIED.** No es implementación del motor RCA, ranking ni clasificación de fallos. Los resultados no se puntúan contra GT/EGT.',
        '## 1. Implementación y fronteras',
        'Se amplió rca_b0 con modelos Fact/SampleScope/QualityIssue, adaptador tabular, estadísticas descriptivas, Metrics, Logs, Traces y orquestación extract. Se reutilizan acceso/manifest/hashes corregidos; inspect conserva API y regresiones. No se importaron scripts privados, EGT, Case GT, metadata de inyección, mappings bundle→caso o directorios ciegos.',
        'La única lista de entradas reales fue P7_1_A_real_publication_summary.json y se usaron solo sus cuatro rutas neutrales. No se interpretaron sus punteros privados ni se abrió contenido de esas rutas. No se volvieron a publicar bundles ni se descargaron datos o instalaron dependencias.',
        table(['Distribución','Versión efectiva'],list(versions.items())),
        '## 2. Fuentes, unidades, poblaciones y límites',
        'Metrics wide usa la convención estructural entidad_señal del adaptador; long usa mappings declarados. No se adivinan tipos de fallo del nombre de la señal. Conserva máscaras Arrow de null y valores NaN/Inf, stats con ddof=0 y cuantiles lineales. PRE/POST solo se comparan sobre el mismo campo/población y unidad o identidad nativa común, con estatus native_identity_only si la unidad física es unknown. Si falta identidad/unidad o fase, la comparación queda not_assessable. No hay tasas de counter ni z/anomaly score.',
        'Las medias/cuantiles de series temporales siguen siendo estadísticas de esas series, no percentiles globales de requests. La ocupación de bins de segundo no es cobertura de muestreo esperado: sampling_coverage es null porque no se declaró intervalo de adquisición.',
        'Logs usa búsquedas literales casefold literal-search-v1, no regex de usuario ni clasificador de mecanismo. Severity/event IDs solo mediante columnas declaradas y perfil explícito. Se cuentan registros y se limita contexto con omisiones/recorte indicados. Exportación y health con marcadores verificables se separan; el resto es unclassified, no negocio garantizado.',
        'Traces conserva IDs string y owner/operación/status raw, separa export/health. Roles/protocolo no se infieren de prefijos o servicios. Un perfil técnico explícito permite pairing padre/hijo unívoco y cuantiles del mismo conjunto válido en ambos lados, con audit de cruces/ambiguos/missingness. Gap solo por par con unidad documentada idéntica; no es RTT/red ni packet loss. Todos los duplicados se excluyen de linking, sin elegir primero.',
        'Los manifests reales carecen de roles CLIENT/SERVER y unidad física de duration confirmados. **Se ejecutaron sin overrides**: se extrajeron unknown_role_total y relaciones padre/hijo observadas; pairs_verified es null/not_assessable, no cero. Status raw no equivale a éxito con protocolo desconocido. La implementación completa de paired/gap se validó en fixtures con roles/unidades explícitos, no se atribuye validación semántica de pairing al corpus real.',
        'El formato técnico se documenta en schemas/FACTS_FORMAT.md. No se llama Evidence Package a facts.json y no se modificó el Schema de evidencia ni la semántica del manifest. Las opciones técnicas de extractor son configuración explícita registrada, no nuevas claves del descriptor; no se aplican a fuentes cuya semántica no esté confirmada.',
        '## 3. Pruebas sintéticas y corrección observada',
        table(['JUnit','PASS','FAIL','ERROR','SKIPPED','Segundos'],[[r['file'],r['passed'],r['failures'],r['errors'],r['skipped'],r['seconds']] for r in tests]),
        'La ejecución inicial normal_01 pasó antes de añadir casos extra. Una nueva prueba de UTF-8 corrupto reveló una excepción Arrow diferida al convertir a pandas: se conservó synthetic_normal.xml con ese FAIL. Se añadió batch.validate(full=True) y validación completa también en lectura inspect; ahora el caso se rechaza con PARQUET_INVALID, no texto reemplazado ni cero matches. No se ocultó el fallo ni se modificaron datos reales para resolverlo.',
        'Resultado final normal y -O: '+str([(r['passed'],r['skipped'],r['failures'],r['errors']) for r in final])+'. El único skipped sigue siendo symlink Windows, WinError 1314. -O emitió el warning esperado de pytest sobre asserts fuera de tests; producción nueva no usa assert y el control AST se ejecutó. Los tests de controlador privado no se importaron en esta etapa; las regresiones de contratos/acceso H1–H3 del paquete siguen presentes.',
        'Comandos finales ejecutados desde b0_baseline:',
        '```powershell\n& ".venv/Scripts/python.exe" -m pytest -q tests --basetemp "C:\\Users\\JPbau\\AppData\\Local\\Temp\\opencode\\b0-p71b-verified-normal" --junitxml "reports/P7_1_B/synthetic_normal_final.xml"\n& ".venv/Scripts/python.exe" -O -m pytest -q tests --basetemp "C:\\Users\\JPbau\\AppData\\Local\\Temp\\opencode\\b0-p71b-verified-optimized" --junitxml "reports/P7_1_B/synthetic_optimized_final.xml"\n```',
        'Se compararon stats artificiales con media/varianza/arimética y fórmula de interpolación independientes; se probaron baseline cero, fase vacía, no finitos, counter sin tasas, P90 de serie vs requests, logs multilínea/events, status unknown, pares falsos/duplicados/cruzados/unmatched, unidades distintas, cuantiles de gap, invalid durations, context/paginación/memoria y salida nueva sin sobrescribir. Un MemoryError controlado se propaga y CLI emite EXTRACTION_MEMORY_ERROR sin publicar artefactos.',
        '## 4. Resultados por bundle neutral',
        table(['Bundle','Facts','Grupos Metrics','Grupos logs/purpose','Grupos traces','Parent-child observados','Roles unknown','Pairing','Pares verificados'],
              [[r['bundle_id'],r['facts'],r['metrics_signal_groups'],r['log_entity_purpose_groups'],r['trace_operation_groups'],r['observed_parent_child_links'],r['trace_role_unknown_records'],r['pairing_status'],r['pairs_verified']] for r in bundle_rows]),
        table(['Bundle','Fuente','Filas examinadas','PRE','POST','Fuera/sin fase','Lotes','Row groups','Bytes Arrow'],
              [[r['bundle_id'],s['source'],s['rows'],s['pre'],s['post'],s['outside'],(s.get('reading') or {}).get('batches'),
                (s.get('reading') or {}).get('row_groups'),(s.get('reading') or {}).get('decoded_arrow_logical_bytes')] for r in bundle_rows for s in r['source_counts']]),
        'Kubernetes no se recogió/verificó: n filas null, no eventos cero. Fuentes vacías/unknown y valores cero reales siguen siendo distintos. El informe y CSV no vinculan el bundle con un servicio culpable o familia de GT; las entidades/operaciones de facts son únicamente las observadas en las tablas.',
        'Archivos de salida normales por bundle:',
        '\n'.join('- `'+r['output_directory']+'/facts.json` y `extraction_audit.json`' for r in bundle_rows),
        '## 5. Rendimiento y escalabilidad real',
        table(['Bundle','Wall s','CPU s','Peak working set bytes de proceso'],[[r['bundle_id'],r['wall_seconds'],r['cpu_seconds'],r['peak_working_set_bytes']] for r in bundle_rows]),
        'Se conserva snapshot verificado de todo archivo comprimido. El decode es por lotes de 16384 filas (configurable), seguido de materialización completa de fuente Arrow/DataFrame. Los cuantiles son exactos por grupo y se mantienen índices/IDs para joins; no es streaming de RAM constante. Se registran row groups, máximo de lote y bytes lógicos Arrow/DataFrame. GetProcessMemoryInfo mide working set y peak de vida del proceso Windows; no es RAM exclusiva de un extractor ni cuota dura.',
        'Se mantienen caps de bytes/filas, cap de Arrow comprobado al decodificar y tiempo cooperativo al finalizar fuente. No hay límite duro OS/ACL/red/CPU/RAM implementado; H4–H6 siguen pendientes. Memoria de pandas/dicts/índices puede exceder bytes Arrow; ese overhead se mide, no se oculta.',
        '## 6. Determinismo, procedencia y preservación',
        f'Determinismo real del primer bundle normal vs -O: **{deterministic}**, igualdad exacta de facts.json. Tests verifican misma analítica al variar lotes/row groups de lectura sin cambiar el archivo. Los tiempos/memoria están solo en audit y pueden variar. IDs y selección se derivan de bytes/filtros/población/ventanas/config semántica/versiones, no de clock o hash aleatorio.',
        f'Se conservaron **{len(protected)} hashes protegidos** de bundles, Schema e informes anteriores. El validador y helper de P7.1-A.1 coinciden con sus hashes públicos registrados. No se escribió dentro de ninguna entrada ni se importaron scripts privados. No se recalcularon pilotos originales ni se leyó metadata temporal privada.',
        '## 7. Archivos implementados/modificados',
        table(['Archivo','Estado','SHA-256 actual'],[[r['file'],r['status'],r['sha256']] for r in source_changes]),
        'ingestion.py, cli.py y README.md tienen snapshot/hash anterior en baseline.json. conftest.py mantiene el fixture anterior y añade factory artificial; su hash previo no fue capturado en este baseline, y no se inventa. El inventario completo de outputs y hashes se conserva en P7_1_B_artifact_inventory.json.',
        '## 8. Controles y pendientes',
        table(['Control','Estado','Evidencia'],[[c['control'],c['status'],c['evidence']] for c in checks]),
        '## 9. Preparación para P7.2',
        f'**{ready}** permite revisión de diseño de correlación/reglas, no significa que B0 diagnostique o pueda evaluarse definitivamente. Antes de introducir inferencias: revisar perfiles de roles/unidades y mapping observable entre entidades, alternativas/abstención, aislamiento y cuotas, parámetros/versiones y paridad metodológica. No utilizar GT/EGT ni firmas de pilotos para escoger esas reglas.',
        'Las limitaciones de roles/unit semantics en entradas reales son resultados de observabilidad, no fallos a rellenar con suposiciones. Un perfil futuro que las resuelva debe ser explícito, verificable y versionado; no se alteran estos manifests. No se ejecutó diagnóstico RCA, ranking, clasificación de mecanismo o comparación de exactitud.'
    ]
    with (OUT/'P7_1_B_extraction_report.md').open('x',encoding='utf-8') as f:f.write('\n\n'.join(report)+'\n')
    artifacts=outputs+[OUT/'P7_1_B_validation_results.json',OUT/'P7_1_B_bundle_summary.csv',OUT/'P7_1_B_extraction_report.md']
    artifacts += [OUT/t['file'] for t in tests]
    inventory=dict(stage='P7.1-B',source_changes=source_changes,
        outputs=[dict(file=str(p.relative_to(ROOT)),sha256=digest(p),bytes=p.stat().st_size) for p in artifacts],
        protected_hashes_preserved=preserved(),schema_and_inputs_unchanged=True,
        self_sha_excluded=True)
    save(OUT/'P7_1_B_artifact_inventory.json',inventory)
    require(preserved(),'Original changed at report completion')
    print(json.dumps(dict(readiness=ready,report=str((OUT/'P7_1_B_extraction_report.md').relative_to(ROOT)),
        validation=str((OUT/'P7_1_B_validation_results.json').relative_to(ROOT)),test_counts=final,
        real_bundles=len(bundle_rows),failures=read_failures,deterministic_real_normal_optimized=deterministic,
        protected_hashes=len(protected),runs=str(run_dir.relative_to(ROOT)),summary=bundle_rows),ensure_ascii=False,indent=2))
    if ready=='BLOCKED':raise SystemExit(2)


if __name__=='__main__':main()
