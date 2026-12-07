"""Build an advisory registry from evidence and public neutral descriptors only."""
from collections import Counter, defaultdict
import csv
import hashlib
import json
from pathlib import Path

OUT = Path(__file__).resolve().parent
ROOT = OUT.parents[2]


def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def dump(name, obj):
    with (OUT / name).open('x', encoding='utf-8') as f:
        json.dump(obj, f, ensure_ascii=False, indent=2, allow_nan=False)
        f.write('\n')


# Retain only a technical excerpt of the downloader; omit case-name literals.
index_path = OUT / 'source_index.json'
index = json.loads(index_path.read_text(encoding='utf-8'))
download = next(r for r in index['sources'] if r['id'] == 'local_download')
original = ROOT / download['local_path']
download['full_source_sha256'] = digest(original)
download['excerpt_original_lines'] = [12, 18]
download['snapshot_kind'] = 'technical_excerpt_omitting_case_name_literals'
excerpt = '\n'.join(original.read_text(encoding='utf-8').splitlines()[11:18]) + '\n'
(OUT / download['path']).write_text(excerpt, encoding='utf-8')
download['sha256'] = digest(OUT / download['path'])
download['bytes'] = (OUT / download['path']).stat().st_size
index_path.write_text(json.dumps(index, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
sources = {r['id']: r for r in index['sources']}

evidence = {}


def cite(key, source_id, start, end, claim, scope, derived_path=None):
    path = derived_path or sources[source_id]['path']
    p = OUT / path
    lines = p.read_text(encoding='utf-8').splitlines()
    if not 1 <= start <= end <= len(lines):
        raise ValueError((key, start, end, len(lines)))
    evidence[key] = dict(source_id=source_id, snapshot=path, snapshot_sha256=digest(p),
                         lines=[start, end], excerpt='\n'.join(lines[start - 1:end]),
                         claim=claim, scope=scope,
                         derived_from=sources[source_id]['path'] if derived_path else None)
    return key


cite('E01', 'hf_card', 95, 114, 'time de métricas: Unix seconds; conversión publicada value-for-value lossless.',
     'Documentación directa del dataset; la declaración de fidelidad del publicador no se reejecutó.')
cite('E02', 'rcaeval_readers', 75, 100, 'Lector métricas usa segundos, unión temporal y asignación sin escalado.', 'Código de lectura, no colector.')
cite('E03', 'rcaeval_readers', 103, 122, 'Lectores logs/traces no contienen conversión de unidades.', 'No establece unidades físicas ni demuestra el exportador original.')
cite('E04', 'prometheus_api', 51, 54, 'Timestamps de salida HTTP API en segundos Unix.', 'Salida HTTP API; no toda representación interna de Prometheus.')
cite('E05', 'cadvisor_metrics', 24, 30, 'CPU acumulada en segundos.', 'Instrumento original, mapeo RE2-OB no localizado.')
cite('E06', 'cadvisor_metrics', 59, 68, 'Métricas de memoria cAdvisor en bytes.', 'Instrumento original; variante exacta RE2-OB desconocida.')
cite('E07', 'cadvisor_metrics', 34, 49, 'DiskIO incluye bytes, operaciones y tiempos, no una unidad única.', 'Instrumento original.')
cite('E08', 'cadvisor_metrics', 88, 88, 'container_sockets: número de sockets abiertos.', 'Instrumento original; mapeo abreviado pendiente.')
cite('E09', 'istio_metrics', 20, 30, 'Contador por solicitud; distribución de duración en milliseconds.', 'Instrumento original, no valor exportado RE2-OB.')
cite('E10', 'jaeger_json_model', 64, 72, 'Jaeger JSON startTime y duration en microsegundos.', 'Contrato Jaeger; enlace con exportación CSV pendiente.')
cite('E11', 'jaeger_es_conversion', 49, 55, 'ES almacena startTime/us, startTimeMillis/ms y duration/us.', 'Conversión Jaeger a ES, no exportador RCAEval.')
cite('E12', 'jaeger_time', 23, 44, 'Conversión explícita epoch/us y duración/us desde nanosegundos.', 'Funciones de conversión Jaeger.')
cite('E13', 'rcaeval_preprocessing', 45, 54, 'convert_mem_mb divide _mem por 1e6 y lo llama MB.', 'Expectativa del consumidor: bytes propuestos; MB decimal, no MiB.')
cite('E14', 'rcaeval_preprocessing', 99, 111, 'preprocess convierte memoria si dataset no es None ni causalrca-sock-shop.', 'Transformación downstream condicional; no se ejecutó localmente.')
cite('E15', 'rcaeval_tracerca', 32, 35, 'Consumidor divide duration por 1000.', 'Convención consumidora compatible con us→ms, no prueba de exportación.')
cite('E16', 'rcaeval_tracerca', 51, 54, 'Comentario segundos→microsegundos y suma startTime+duration.', 'Comentario desactivado; no certifica ejecución ni exportador.')
cite('E17', 'local_neutralization', 19, 22, 'clean_table conserva arrays, tipos y nulabilidad; elimina metadata.', 'Código local de neutralización.')
cite('E18', 'local_neutralization', 69, 77, 'Escritura y comparación de fidelidad Arrow con y sin metadata.', 'Código local; no reejecutado ni comparado con originales privados.')
cite('E19', 'local_adapter', 46, 59, 'Normalización temporal en columna derivada _time_ns según descriptor.', 'Adapter local; no escala columnas de medidas.')
cite('E20', 'local_ingestion', 23, 39, 'Factores exactos s/ms/us/ns→ns y validación.', 'Normalización runtime declarada, no inferencia de unidad.')
cite('E21', 'paper', 402, 408, 'Recolección: Prometheus/cAdvisor/Istio; Vector/Loki; Jaeger→ES.',
     'Paper sección 3.3; sin consultas exactas ni unidades de campos exportados.', 'paper_readable.txt')
cite('E22', 'rcaeval_latency_clarification', 1, 16,
     'Autor: p90 RE2-TT es histogram_quantile(...)/1000; unidad segundos.',
     'Solo RE2-TT. No confirma consultas, población o escala RE2-OB.', 'latency_clarification_readable.txt')
cite('E23', 'local_download', 1, 7, 'Descarga mediante urlretrieve y lectura Parquet sin escalado.',
     'Extracto técnico del descargador; no prueba identidad histórica con el repo actual.')
dump('evidence.json', dict(version='1.0.0', evidence=evidence))


def profile(status, proposed, candidates, refs, gap, conversions):
    return dict(status=status, proposed_unit=proposed, candidate_units=candidates, evidence_ids=refs,
                missing_link=gap, conditional_transformations=conversions)


def conversion(formula, condition, target):
    return dict(formula=formula, only_if=condition, target_unit=target, executed=False)


profiles = {
    'metrics_timestamp': profile('confirmed', 's', ['s'], ['E01', 'E02', 'E04'],
        'La documentación actual confirma la unidad del campo; no se cotejaron originales privados ni revisiones históricas.',
        [conversion('x * 1000000000', 'timestamp Unix en segundos documentado y sin overflow', 'ns')]),
    'logs_timestamp': profile('proposed', 's', ['s'], ['E03', 'E21'],
        'Los manifests locales declaran s; no se localizó normalización Vector/Loki/ES→logs.timestamp. No trasladar unidad del timestamp de logs internos de Jaeger.',
        [conversion('x * 1000000000', 'confirmación del exportador de logs de que el entero es Unix seconds', 'ns')]),
    'span_start': profile('proposed', 'us', ['us'], ['E03', 'E10', 'E11', 'E12', 'E16', 'E21'],
        'Manifest declara us y Jaeger lo documenta; falta enlace explícito ES→traces.csv de RE2-OB.',
        [conversion('x * 1000', 'exportación preserva epoch microseconds de Jaeger', 'ns')]),
    'span_start_millis': profile('proposed', 'ms', ['ms'], ['E03', 'E11', 'E12', 'E21'],
        'Falta comprobar que el exportador conserva startTimeMillis de Jaeger ES.',
        [conversion('x * 1000000', 'exportación preserva epoch milliseconds de Jaeger ES', 'ns')]),
    'span_duration': profile('proposed', 'us', ['us'], ['E03', 'E10', 'E11', 'E12', 'E15', 'E16', 'E21'],
        'Convención Jaeger y consumidores consistente con us; exportador no localizado. Mantener duration unknown en bundles actuales.',
        [conversion('x / 1000000', 'duration exportado sin escalado desde Jaeger microseconds', 's'),
         conversion('x / 1000', 'duration exportado sin escalado desde Jaeger microseconds', 'ms')]),
    'trace_display_time': profile('unknown', None, [], ['E03'],
        'Campo time auxiliar de texto: formato, zona horaria y relación con startTime no documentados en las fuentes revisadas.', []),
    'cpu': profile('unknown', None, ['s_cpu', 'cpu_core', '%'], ['E05', 'E21'],
        'Falta PromQL, rate/irate, factor 100, agregación y denominador de CPU/límite/nodo.',
        [conversion('rate(container_cpu_usage_seconds_total[window])', 'contador CPU-segundos y ventana/rate exactos confirmados', 'cpu_core'),
         conversion('100 * cpu_core / allocated_cpu_core', 'denominador y población explícitos; no equivale a multiplicar siempre por 100', '%')]),
    'memory': profile('proposed', 'By', ['By'], ['E06', 'E13', 'E14', 'E21'],
        'Preprocesador espera bytes; falta variante cAdvisor (usage/working_set/rss), agregación y consulta de RE2-OB.',
        [conversion('x / 1000000', 'valor nativo confirmado en bytes y destino MB decimal', 'MB'),
         conversion('x / 1048576', 'valor nativo confirmado en bytes y destino MiB binario', 'MiB')]),
    'latency': profile('proposed', 's', ['s', 'ms'], ['E09', 'E21', 'E22'],
        'Istio nativo es ms; /1000 confirmado solo para p90 RE2-TT. Falta consulta OB p50/p90, filtros y agregación.',
        [conversion('x / 1000', 'se demuestra que OB almacena milliseconds sin división previa', 's'),
         conversion('x', 'se demuestra que la consulta OB ya divide milliseconds entre 1000', 's')]),
    'workload': profile('unknown', None, ['request', 'request/s'], ['E09', 'E21'],
        'Falta distinguir contador, increase o rate; faltan ventana, reporter y agregación.',
        [conversion('rate(istio_requests_total[window])', 'confirmados contador, población y ventana; no aplicar rate de nuevo a una tasa', 'request/s')]),
    'error': profile('unknown', None, ['request', 'request/s', '1', '%'], ['E09', 'E21'],
        'Faltan consulta, filtro HTTP/gRPC, rate, denominador y factor porcentual. No inferir por rango de valores.',
        [conversion('100 * error_fraction', 'se confirma ratio adimensional 0–1 con denominador explícito', '%')]),
    'socket': profile('proposed', '{socket}', ['{socket}'], ['E08', 'E21'],
        'container_sockets cuenta sockets; falta probar mapeo _socket, agregación y normalización del dataset.',
        [conversion('x', 'mapeo directo o suma de container_sockets sin normalización confirmado', '{socket}')]),
    'diskio': profile('unknown', None, ['By', 'By/s', '{operation}', '{operation}/s', 's', '1'], ['E07', 'E21'],
        'DiskIO cAdvisor tiene múltiples magnitudes. Faltan métrica original, rate, lecturas/escrituras y agregación.',
        [conversion('rate(container_fs_reads_bytes_total[window])', 'contador de bytes de lectura y ventana exactos confirmados', 'By/s')]),
    'status_code': profile('unknown', None, [], ['E03'],
        'Código discreto; no es magnitud física. No se establece si HTTP, gRPC u otra codificación.', []),
}


def classify(source, name):
    specific = {('metrics', 'time'): 'metrics_timestamp', ('logs', 'timestamp'): 'logs_timestamp',
                ('traces', 'startTime'): 'span_start', ('traces', 'startTimeMillis'): 'span_start_millis',
                ('traces', 'duration'): 'span_duration', ('traces', 'time'): 'trace_display_time',
                ('traces', 'statusCode'): 'status_code'}
    if (source, name) in specific:
        return specific[source, name]
    if source == 'metrics':
        for suffix, kind in (('_cpu', 'cpu'), ('_mem', 'memory'), ('_socket', 'socket'), ('_diskio', 'diskio'),
                             ('_workload', 'workload'), ('_error', 'error'), ('_latency-50', 'latency'), ('_latency-90', 'latency')):
            if name.endswith(suffix):
                return kind
    raise ValueError(('Unclassified unit-bearing field', source, name))


summary = json.loads((ROOT / 'b0_baseline/reports/P7_1_A_real_publication_summary.json').read_text(encoding='utf-8'))
observed = defaultdict(list)
excluded = set()
manifest_refs = []
for bundle in summary['bundles']:
    path = ROOT / bundle['bundle_path'] / 'run_manifest.json'
    manifest = json.loads(path.read_text(encoding='utf-8'))
    rel = path.relative_to(ROOT).as_posix()
    manifest_refs.append(dict(path=rel, sha256=digest(path)))
    for source in manifest['sources']:
        if source['availability']['status'] != 'available':
            continue
        units = {u['field']: u for u in source['units']}
        for col in source['schema_columns']:
            key = (source['source'], col['name'])
            if col['logical_type'] not in ('int64', 'float64') and key != ('traces', 'time'):
                excluded.add(key)
                continue
            observed[key].append(dict(manifest=rel, source_alias=source['alias'],
                logical_type=col['logical_type'], contract_unit=units.get(col['name'], {}).get('unit', 'unknown'),
                contract_status=units.get(col['name'], {}).get('status', 'missing_declaration')))

fields = []
for (source, name), appearances in sorted(observed.items()):
    family = classify(source, name)
    p = profiles[family]
    fields.append(dict(id=f'{source}.{name}', source=source, field=name, family=family,
        status=p['status'], verified_unit='s' if family == 'metrics_timestamp' else 'unknown',
        proposed_unit=p['proposed_unit'], candidate_units=p['candidate_units'],
        confirmation_scope='dataset_documentation' if family == 'metrics_timestamp' else 'not_confirmed_for_RE2_OB',
        evidence_ids=p['evidence_ids'], missing_link=p['missing_link'],
        conditional_transformations=p['conditional_transformations'],
        transformations_enabled=False, observed_in=appearances))

registry = dict(registry_version='1.0.0', scope='RE2-OB: fields declared by the four public neutral bundles only',
    purpose='Advisory evidence register; not runtime configuration', activated=False,
    status_definitions=dict(confirmed='Unidad documentada directamente para el campo del dataset.',
        proposed='Hipótesis respaldada, sin cadena completa de correspondencia; verified_unit permanece unknown.',
        unknown='Evidencia insuficiente o múltiples magnitudes posibles.'),
    unit_notation=dict(By='byte', MB='1000000 bytes', MiB='1048576 bytes', cpu_core='CPU seconds per wall-clock second',
                       **{'1': 'dimensionless', '%': 'percent', '{socket}': 'count of sockets', '{operation}': 'count of IO operations'}),
    evidence_file='evidence.json', source_index='source_index.json', manifest_references=manifest_refs,
    fields=fields, excluded_nonphysical_string_fields=[dict(source=s, field=n) for s, n in sorted(excluded)],
    boundaries=dict(no_parquet_values_read=True, no_statistical_unit_inference=True,
        no_private_catalog_or_EGT_read=True, no_diagnosis_or_ranking=True,
        upstream_versions_are_deployment_proof=False, original_to_parquet_revalidation=False,
        os_isolation='OS_ISOLATION_NOT_VERIFIED'))
dump('units_registry.v1.json', registry)
with (OUT / 'units_registry.v1.csv').open('x', encoding='utf-8-sig', newline='') as f:
    w = csv.writer(f)
    w.writerow(['source', 'field', 'family', 'status', 'verified_unit', 'proposed_unit', 'candidate_units',
                'contract_units', 'bundles_present', 'evidence', 'missing_link'])
    for r in fields:
        w.writerow([r['source'], r['field'], r['family'], r['status'], r['verified_unit'], r['proposed_unit'],
            '|'.join(r['candidate_units']), '|'.join(sorted({a['contract_unit'] for a in r['observed_in']})),
            len(r['observed_in']), '|'.join(r['evidence_ids']), r['missing_link']])
dump('registry_summary.json', dict(unique_fields=len(fields), bundle_field_occurrences=sum(len(r['observed_in']) for r in fields),
     by_status=dict(Counter(r['status'] for r in fields)), by_family=dict(Counter(r['family'] for r in fields)),
     manifest_count=len(manifest_refs), evidence_count=len(evidence), source_count=len(sources)))
print(json.dumps(json.loads((OUT / 'registry_summary.json').read_text(encoding='utf-8')), indent=2))
