"""Opt-in 1.1 transport for the unchanged 1.0 factual logical report.

Every link/issue is retained as canonical JSONL. Full verification reconstructs the
entire canonical logical JSON byte stream, not a sample or counts-only substitute.
"""
import hashlib
from importlib.resources import files
import json
import os
from pathlib import Path
import re
import shutil
import uuid

from jsonschema import Draft202012Validator

from ..access import check_chain
from ..final_contracts import encode
from ..models import canonical
from ..publishing import _commit, safe_read
from ..rule_models import digest, require
from .interpretation import VERSION as LOGICAL_VERSION, render_interpretation
from .interpretation_io import SCHEMA as LOGICAL_SCHEMA, _neutral_path
from .pilot_cli import prepare_pilot_destination
from .pilot_transport import read_json, sha

VERSION = '1.1.0-factual-sharded'
SHARD_BYTES = 16777216
ROWS_PER_SHARD = 10000
MAX_TOTAL = 536870912
MAX_SMALL_FILE = 268435456
MAX_MANIFEST = 1048576
MAX_SHARDS = 1024
FIXED = {'interpretation_header.json', 'interpretation_audit.json', 'interpretation.md'}
SCHEMA = json.loads(files('rca_b0').joinpath('resources/v2-interpretation-shards.schema.json').read_bytes())
Draft202012Validator.check_schema(SCHEMA)
LINK_VALIDATOR = Draft202012Validator(dict(LOGICAL_SCHEMA, **{'$ref': '#/$defs/link'}))
ISSUE_SCHEMA = LOGICAL_SCHEMA['$defs']['correlation']['properties']['issues']['items']
ISSUE_VALIDATOR = Draft202012Validator(dict(LOGICAL_SCHEMA, **{'$ref': '#/$defs/correlation/properties/issues/items'}))


class _LinkPreview:
    """Read-only renderer adapter: real first200 rows, true full-array length."""
    def __init__(self, rows, total):
        self.rows, self.total = rows, total

    def __len__(self):
        return self.total

    def __getitem__(self, key):
        return self.rows[key]


def _validate(kind, value):
    require(not list(Draft202012Validator(dict(SCHEMA, **{'$ref': '#/$defs/' + kind})).iter_errors(value)), 'SHARDS_SCHEMA')


def split_logical_report(report):
    """Shallow projections only; the original report and all its rows are untouched."""
    graph = report['correlation']
    header = dict(transport_version=VERSION,
        report_fields={k: v for k, v in report.items() if k != 'correlation'},
        correlation_fields=None if graph is None else {k: v for k, v in graph.items() if k not in ('links', 'issues')})
    return header, [] if graph is None else graph['links'], [] if graph is None else graph['issues']


def _skeleton(header):
    c = header['correlation_fields']
    return dict(header['report_fields'], correlation=None if c is None else dict(c, links=[], issues=[]))


def _validate_header(header):
    _validate('header', header)
    require('correlation' not in header['report_fields'], 'SHARDS_HEADER')
    if header['correlation_fields'] is not None:
        require(not {'links', 'issues'} & set(header['correlation_fields']), 'SHARDS_HEADER')
    require(not list(Draft202012Validator(LOGICAL_SCHEMA).iter_errors(_skeleton(header))), 'SHARDS_LOGICAL_HEADER_SCHEMA')


def _json(value):
    return canonical(value).encode('utf-8')


def logical_chunks(header, links, issues):
    """Exactly canonical(report)+'\n', with the two arrays reconstructed incrementally."""
    def array(rows):
        yield b'['
        first = True
        for row in rows:
            if not first:
                yield b','
            first = False
            yield _json(row)
        yield b']'
    yield b'{'
    for i, key in enumerate(sorted(set(header['report_fields']) | {'correlation'})):
        if i:
            yield b','
        yield _json(key) + b':'
        if key != 'correlation':
            yield _json(header['report_fields'][key])
        elif header['correlation_fields'] is None:
            yield b'null'
        else:
            yield b'{'
            c = header['correlation_fields']
            for j, name in enumerate(sorted(set(c) | {'links', 'issues'})):
                if j:
                    yield b','
                yield _json(name) + b':'
                if name in ('links', 'issues'):
                    yield from array(links if name == 'links' else issues)
                else:
                    yield _json(c[name])
            yield b'}'
    yield b'}\n'


def logical_digest(header, links, issues, checkpoint=lambda: None):
    h, size = hashlib.sha256(), 0
    for i, chunk in enumerate(logical_chunks(header, links, issues)):
        if i % 1024 == 0:
            checkpoint()
        h.update(chunk)
        size += len(chunk)
    return dict(bytes=size, sha256=h.hexdigest())


def _write_small(root, name, raw):
    require(len(raw) <= MAX_SMALL_FILE, 'SHARDS_FILE_LIMIT')
    with (root / name).open('xb') as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())
    return dict(bytes=len(raw), sha256=sha(raw))


def _write_array(root, kind, rows, maximum, row_limit, file_records, checkpoint):
    entries = []
    stream = None
    count, offset, size = 0, 0, 0
    h = None
    name = None
    def close():
        nonlocal stream, offset
        stream.flush()
        os.fsync(stream.fileno())
        stream.close()
        stream = None
        entries.append(dict(file=name, start=offset, count=count))
        file_records[name] = dict(bytes=size, sha256=h.hexdigest())
        offset += count
        require(sum(v['bytes'] for v in file_records.values()) <= MAX_TOTAL, 'SHARDS_TOTAL_LIMIT')
    try:
        for i, row in enumerate(rows):
            if i % 1024 == 0:
                checkpoint()
            raw = encode(row)
            require(len(raw) <= maximum, 'SHARDS_RECORD_LIMIT')
            if stream is not None and (size + len(raw) > maximum or count == row_limit):
                close()
            if stream is None:
                require(len(entries) < MAX_SHARDS, 'SHARDS_COUNT_LIMIT')
                name = kind + '-' + str(len(entries)).zfill(6) + '.jsonl'
                stream = (root / name).open('xb')
                count, size, h = 0, 0, hashlib.sha256()
            stream.write(raw)
            h.update(raw)
            size += len(raw)
            count += 1
        if stream is not None:
            close()
    finally:
        if stream is not None:
            stream.close()
    return dict(count=offset, shards=entries)


def _manifest_shape(manifest):
    _validate('manifest', manifest)
    require(manifest['limits']['shard_bytes'] <= SHARD_BYTES and
            manifest['limits']['rows_per_shard'] <= ROWS_PER_SHARD, 'SHARDS_LIMITS')
    require(manifest['arrays']['links']['count'] <= 1000000, 'SHARDS_LOGICAL_ARRAY_LIMIT')
    names = set(FIXED)
    for kind in ('links', 'issues'):
        arr = manifest['arrays'][kind]
        require(len(arr['shards']) <= MAX_SHARDS, 'SHARDS_COUNT_LIMIT')
        start = 0
        for i, entry in enumerate(arr['shards']):
            name = kind + '-' + str(i).zfill(6) + '.jsonl'
            require(entry['file'] == name and entry['start'] == start and
                    entry['count'] <= manifest['limits']['rows_per_shard'], 'SHARDS_SEQUENCE')
            names.add(name)
            start += entry['count']
        require(start == arr['count'], 'SHARDS_COVERAGE')
    require(names == set(manifest['files']), 'SHARDS_FILE_SET')
    for name, record in manifest['files'].items():
        limit = manifest['limits']['shard_bytes'] if name.endswith('.jsonl') else MAX_SMALL_FILE
        require(record['bytes'] <= limit, 'SHARDS_FILE_LIMIT')
    require(sum(v['bytes'] for v in manifest['files'].values()) <= MAX_TOTAL, 'SHARDS_TOTAL_LIMIT')


def _read(root, name, record):
    raw = safe_read(root / name, record['bytes'], record['sha256'])
    require(len(raw) == record['bytes'], 'SHARDS_SIZE')
    return raw


def _rows(root, kind, manifest, checkpoint):
    last_link, last_issue = None, None
    total = 0
    for entry in manifest['arrays'][kind]['shards']:
        checkpoint()
        raw = _read(root, entry['file'], manifest['files'][entry['file']])
        require(raw.endswith(b'\n'), 'SHARDS_TRUNCATED_RECORD')
        count = 0
        for line in raw.splitlines(keepends=True):
            if count % 1024 == 0:
                checkpoint()
            row = read_json(line, SHARD_BYTES)
            require(encode(row) == line, 'SHARDS_NONCANONICAL_RECORD')
            validator = LINK_VALIDATOR if kind == 'links' else ISSUE_VALIDATOR
            require(not list(validator.iter_errors(row)), 'SHARDS_LOGICAL_ROW_SCHEMA')
            if kind == 'links':
                key = row['link_id']
                require(key == 'id-link-' + digest({k: v for k, v in row.items() if k != 'link_id'}), 'SHARDS_LINK_ID')
                require(last_link is None or key > last_link, 'SHARDS_DUPLICATE_OR_REORDERED_LINK')
                last_link = key
            else:
                key = (row['row_indices'], row['reason'])
                require(last_issue is None or key >= last_issue, 'SHARDS_REORDERED_ISSUE')
                last_issue = key
            count += 1
            total += 1
            yield row
        require(count == entry['count'], 'SHARDS_ROW_COUNT')
    require(total == manifest['arrays'][kind]['count'], 'SHARDS_ROW_COUNT')


def verify_fragmented(output, *, expected_completion_sha256=None, reconstruct=False, checkpoint=lambda: None,
                      _staging=False):
    root = _neutral_path(output)
    require(_staging or re.fullmatch(r'[A-Za-z0-9_-]{1,80}', root.name), 'SHARDS_NOT_PUBLISHED')
    raw = safe_read(root / 'completion_manifest.json', MAX_MANIFEST)
    pin = sha(raw)
    require(expected_completion_sha256 is None or pin == expected_completion_sha256, 'SHARDS_COMPLETION_PIN')
    require(safe_read(root / 'COMPLETED', 65) == (pin + '\n').encode(), 'SHARDS_COMPLETION')
    manifest = read_json(raw, MAX_MANIFEST)
    _manifest_shape(manifest)  # Validate every name/offset before any shard path is opened.
    total_bytes = sum(v['bytes'] for v in manifest['files'].values()) + len(raw) + 65
    require(total_bytes <= MAX_TOTAL, 'SHARDS_TOTAL_LIMIT')
    header = read_json(_read(root, 'interpretation_header.json', manifest['files']['interpretation_header.json']))
    _validate_header(header)
    audit = read_json(_read(root, 'interpretation_audit.json', manifest['files']['interpretation_audit.json']))
    _validate('audit', audit)
    require(audit['logical_report'] == manifest['logical_report'] and
            audit['baseline_completion_sha256'] == header['report_fields']['baseline_completion_sha256'], 'SHARDS_AUDIT_BINDING')
    links, issues = _rows(root, 'links', manifest, checkpoint), _rows(root, 'issues', manifest, checkpoint)
    if reconstruct:
        links, issues = list(links), list(issues)
    actual = logical_digest(header, links, issues, checkpoint)
    require(actual == manifest['logical_report'], 'SHARDS_COMPLETE_LOGICAL_RECONSTRUCTION')
    c = header['correlation_fields']
    if c is None:
        require(all(manifest['arrays'][k]['count'] == 0 for k in ('links', 'issues')), 'SHARDS_NULL_CORRELATION')
    else:
        require(c['coverage']['resolved_id_links'] == manifest['arrays']['links']['count'], 'SHARDS_COVERAGE')
    # Frozen Markdown only displays the first200 links, explicitly. The logical JSON retains all.
    preview = list(_preview_links(root, manifest, checkpoint)) if c is not None else []
    narrative_report = _skeleton(header)
    if c is not None:
        narrative_report['correlation']['links'] = _LinkPreview(preview, manifest['arrays']['links']['count'])
    narrative = _read(root, 'interpretation.md', manifest['files']['interpretation.md']).decode('utf-8')
    require(narrative == render_interpretation(narrative_report), 'SHARDS_MARKDOWN_RECONSTRUCTION')
    report = None
    if reconstruct:
        report = _skeleton(header)
        if c is not None:
            report['correlation'].update(links=links, issues=issues)
    return dict(status='SHARDED_PUBLICATION_VERIFIED', transport_version=VERSION, logical_version=LOGICAL_VERSION,
        completion_manifest_sha256=pin, logical_report=actual, fully_reconstructed=True,
        link_count=manifest['arrays']['links']['count'], issue_count=manifest['arrays']['issues']['count'],
        shards=sum(len(v['shards']) for v in manifest['arrays'].values()), physical_bytes=total_bytes,
        report=report, header=header, audit=audit)


def _preview_links(root, manifest, checkpoint):
    # Hash and schema of the entire shard were already checked in full logical reconstruction.
    count = 0
    for row in _rows(root, 'links', manifest, checkpoint):
        if count == 200:
            return
        count += 1
        yield row


def publish_fragmented(report, audit_fields, output, *, protected_roots=(), checkpoint=lambda: None,
                       shard_bytes=SHARD_BYTES, rows_per_shard=ROWS_PER_SHARD, _staging_root=None):
    require(type(shard_bytes) is int and 0 < shard_bytes <= SHARD_BYTES and type(rows_per_shard) is int and
            0 < rows_per_shard <= ROWS_PER_SHARD, 'SHARDS_LIMITS')
    root = prepare_pilot_destination(_neutral_path(output), protected_roots)
    staging = root.parent / ('.sharded-' + uuid.uuid4().hex) if _staging_root is None else Path(_staging_root).absolute()
    require(staging.parent == root.parent and re.fullmatch(r'\.sharded-[a-f0-9]{32}', staging.name) and
            not staging.exists(), 'SHARDS_STAGING')
    header, links, issues = split_logical_report(report)
    _validate_header(header)
    logical = logical_digest(header, iter(links), iter(issues), checkpoint)
    audit = dict(audit_fields, transport_version=VERSION, logical_version=LOGICAL_VERSION, logical_report=logical)
    _validate('audit', audit)
    created = False
    try:
        staging.mkdir()
        created = True
        records = {}
        records['interpretation_header.json'] = _write_small(staging, 'interpretation_header.json', encode(header))
        records['interpretation_audit.json'] = _write_small(staging, 'interpretation_audit.json', encode(audit))
        records['interpretation.md'] = _write_small(staging, 'interpretation.md', render_interpretation(report).encode('utf-8'))
        arrays = {kind: _write_array(staging, kind, rows, shard_bytes, rows_per_shard, records, checkpoint)
                  for kind, rows in (('links', links), ('issues', issues))}
        manifest = dict(transport_version=VERSION, logical_version=LOGICAL_VERSION, files=records, arrays=arrays,
            logical_report=logical, limits=dict(shard_bytes=shard_bytes, rows_per_shard=rows_per_shard))
        _manifest_shape(manifest)
        raw = encode(manifest)
        require(len(raw) <= MAX_MANIFEST and sum(v['bytes'] for v in records.values()) + len(raw) + 65 <= MAX_TOTAL, 'SHARDS_TOTAL_LIMIT')
        for name, value in (('completion_manifest.json', raw), ('COMPLETED', (sha(raw) + '\n').encode())):
            with (staging / name).open('xb') as stream:
                stream.write(value)
                stream.flush()
                os.fsync(stream.fileno())
        checked = verify_fragmented(staging, expected_completion_sha256=sha(raw), checkpoint=checkpoint, _staging=True)
        require(checked['logical_report'] == logical, 'SHARDS_COMPLETE_LOGICAL_RECONSTRUCTION')
        checkpoint()
        check_chain(root.parent)
        _commit(staging, root)
    except BaseException:
        if created:
            shutil.rmtree(staging, ignore_errors=True)
        raise
    return {k: v for k, v in checked.items() if k not in ('report', 'header', 'audit')}
