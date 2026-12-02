"""Canonical bounded evidence bundles: integrity checking, never authentication."""
import hashlib
from itertools import islice

from .exports import _cancel, write_export
from .research_models import (ExperimentResult, MAX_RESULT_BYTES, ResearchError,
                              canonical_json, parse_json)

MAX_BUNDLE_BYTES = 8 * 1024 * 1024
ENTRY_NAMES = ('results/left.json', 'results/right.json', 'comparison.json', 'reproduction.json')
ROOT_KEYS = {'format', 'schema_version', 'hash_algorithm', 'entries', 'manifest_sha256'}


def _digest(name, content):
    raw = canonical_json(content)
    return hashlib.sha256(b'PulseBridge-evidence-entry-v1\0' + name.encode('ascii') + b'\0' + raw).hexdigest()


def _manifest(bundle):
    value = {key: bundle[key] for key in ('format', 'schema_version', 'hash_algorithm')}
    value['entries'] = [{key: entry[key] for key in ('name', 'bytes', 'sha256')} for entry in bundle['entries']]
    return hashlib.sha256(b'PulseBridge-evidence-manifest-v1\0' + canonical_json(value)).hexdigest()


def _entry(name, content):
    return dict(name=name, bytes=len(canonical_json(content)), sha256=_digest(name, content), content=content)


def build_bundle(results, *, comparison=None):
    values = list(islice(iter(results), 3))
    if not 1 <= len(values) <= 2 or any(type(value) is not ExperimentResult for value in values):
        raise ResearchError('invalid_bundle_results')
    entries = []
    for index, value in enumerate(values):
        content = value.to_dict()
        ExperimentResult.from_dict(content)
        if len(canonical_json(content)) > MAX_RESULT_BYTES:
            raise ResearchError('result_byte_limit')
        entries.append(_entry(ENTRY_NAMES[index], content))
    if comparison is not None:
        if len(values) != 2:
            raise ResearchError('comparison_requires_two_results')
        # Recompute the supported comparison, preventing unrelated assertions.
        from .comparison import compare_results
        expected = compare_results(values[0], values[1])
        if canonical_json(comparison) != canonical_json(expected):
            raise ResearchError('comparison_result_mismatch')
        entries.append(_entry('comparison.json', comparison))
    entries.append(_entry('reproduction.json', dict(schema_version=1,
        result_ids=[value.result_id for value in values],
        source_sha256=[value.to_dict()['source']['sha256'] for value in values],
        capture_embedded=False, executable=False,
        limitations=['Original source captures must be independently supplied and verified.'])))
    bundle = dict(format='pulsebridge.evidence', schema_version=1, hash_algorithm='sha256', entries=entries)
    bundle['manifest_sha256'] = _manifest(bundle)
    return canonical_json(bundle, max_bytes=MAX_BUNDLE_BYTES)


def verify_bundle(data):
    value = parse_json(data, max_bytes=MAX_BUNDLE_BYTES)
    if (type(value) is not dict or set(value) != ROOT_KEYS or
            value['format'] != 'pulsebridge.evidence' or type(value['schema_version']) is not int or
            value['schema_version'] != 1 or value['hash_algorithm'] != 'sha256'):
        raise ResearchError('invalid_bundle_schema')
    entries = value['entries']
    if type(entries) is not list or not 2 <= len(entries) <= 4:
        raise ResearchError('invalid_bundle_entries')
    names = []
    contents = {}
    for entry in entries:
        if type(entry) is not dict or set(entry) != {'name', 'bytes', 'sha256', 'content'}:
            raise ResearchError('invalid_bundle_entry')
        name = entry['name']
        if type(name) is not str or name not in ENTRY_NAMES or name in names:
            raise ResearchError('invalid_bundle_name')
        names.append(name)
        raw = canonical_json(entry['content'])
        if (type(entry['bytes']) is not int or entry['bytes'] != len(raw) or
                entry['sha256'] != _digest(name, entry['content'])):
            raise ResearchError('bundle_integrity_failed')
        if name.startswith('results/') and len(raw) > MAX_RESULT_BYTES:
            raise ResearchError('result_byte_limit')
        if not name.startswith('results/') and len(raw) > 65536:
            raise ResearchError('entry_byte_limit')
        contents[name] = entry['content']
    if names != [name for name in ENTRY_NAMES if name in names] or names[0] != ENTRY_NAMES[0] or names[-1] != 'reproduction.json':
        raise ResearchError('invalid_bundle_order')
    if value['manifest_sha256'] != _manifest(value):
        raise ResearchError('bundle_manifest_integrity_failed')
    results = [ExperimentResult.from_dict(contents[name]) for name in ENTRY_NAMES[:2] if name in contents]
    comparison = contents.get('comparison.json')
    # Building the exact supported schema also checks reproduction fields and links.
    rebuilt = build_bundle(results, comparison=comparison)
    if canonical_json(value) != rebuilt:
        raise ResearchError('bundle_content_mismatch')
    return dict(integrity_verified=True, authenticated=False, trust='asserted',
                results=[result.to_dict() for result in results], comparison=comparison,
                reproduction=contents['reproduction.json'], manifest_sha256=value['manifest_sha256'])


def export_bundle(destination, results, *, comparison=None, cancel_event=None, durable=False):
    _cancel(cancel_event)
    content = build_bundle(results, comparison=comparison)
    return write_export(destination, content, cancel_event=cancel_event, durable=durable)
