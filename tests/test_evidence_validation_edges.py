"""Independent malformed-evidence and capture boundary checks."""
import copy
import hashlib
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from pi.capture_tools import export_records, inspect_capture
from pi.evidence import build_bundle, verify_bundle
from pi.experiment import execute_experiment
from pi.research_models import ResearchError

FIXTURE = Path(__file__).parent / 'fixtures' / 'capture-v1-golden.jsonl'


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True).encode()


def resign(value):
    """Independent public hash-domain oracle; never imports implementation helpers."""
    for entry in value['entries']:
        content = encode(entry['content'])
        entry['bytes'] = len(content)
        entry['sha256'] = hashlib.sha256(b'PulseBridge-evidence-entry-v1\0' + entry['name'].encode() + b'\0' + content).hexdigest()
    manifest = {key: value[key] for key in ('format', 'schema_version', 'hash_algorithm')}
    manifest['entries'] = [{key: entry[key] for key in ('name', 'bytes', 'sha256')} for entry in value['entries']]
    value['manifest_sha256'] = hashlib.sha256(b'PulseBridge-evidence-manifest-v1\0' + encode(manifest)).hexdigest()
    return encode(value)


class BundleValidationEdges(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = execute_experiment(FIXTURE)
        cls.bundle = json.loads(build_bundle([cls.result]))

    def rejects(self, value, code):
        with self.assertRaises(ResearchError) as caught:
            verify_bundle(encode(value))
        self.assertEqual(caught.exception.code, code)

    def test_authenticated_content_cannot_be_claimed_by_rehashing(self):
        value = copy.deepcopy(self.bundle)
        value['entries'][-1]['content']['executable'] = True
        with self.assertRaises(ResearchError) as caught:
            verify_bundle(resign(value))
        self.assertEqual(caught.exception.code, 'bundle_content_mismatch')

    def test_reproduction_links_must_match_original_result(self):
        for key, replacement in (('result_ids', ['00000000-0000-4000-8000-000000000000']), ('source_sha256', ['0' * 64]), ('capture_embedded', True)):
            value = copy.deepcopy(self.bundle)
            value['entries'][-1]['content'][key] = replacement
            with self.subTest(key=key), self.assertRaises(ResearchError) as caught:
                verify_bundle(resign(value))
            self.assertEqual(caught.exception.code, 'bundle_content_mismatch')

    def test_entry_metadata_types_and_manifest_digest_reject(self):
        for key, replacement, code in (('bytes', True, 'bundle_integrity_failed'), ('sha256', '0' * 64, 'bundle_integrity_failed'), ('name', 42, 'invalid_bundle_name')):
            value = copy.deepcopy(self.bundle)
            value['entries'][0][key] = replacement
            self.rejects(value, code)
        value = copy.deepcopy(self.bundle)
        value['manifest_sha256'] = '0' * 64
        self.rejects(value, 'bundle_manifest_integrity_failed')

    def test_entry_schema_and_collection_shape_reject(self):
        for replacement in ({}, [], None, [None, None], self.bundle['entries'] * 3):
            value = copy.deepcopy(self.bundle)
            value['entries'] = replacement
            with self.subTest(replacement=replacement), self.assertRaises(ResearchError):
                verify_bundle(encode(value))
        value = copy.deepcopy(self.bundle)
        value['entries'][0]['extra'] = None
        self.rejects(value, 'invalid_bundle_entry')

    def test_rehashed_oversized_metadata_rejects_before_trust(self):
        value = copy.deepcopy(self.bundle)
        value['entries'][-1]['content']['padding'] = ['x' * 1000] * 70
        with self.assertRaises(ResearchError) as caught:
            verify_bundle(resign(value))
        self.assertEqual(caught.exception.code, 'entry_byte_limit')

    def test_strict_json_nonfinite_depth_and_duplicate_fields_reject(self):
        for raw in (b'{"a":NaN}', b'{"a":Infinity}', b'[' * 80 + b'0' + b']' * 80, b'{"a":1,"a":2}'):
            with self.subTest(raw=raw[:30]), self.assertRaises(ResearchError):
                verify_bundle(raw)

    def test_two_results_comparison_requires_exact_supported_assertions(self):
        from pi.comparison import compare_results
        expected = compare_results(self.result, self.result)
        raw = build_bundle([self.result, self.result], comparison=expected)
        verified = verify_bundle(raw)
        self.assertEqual(verified['comparison'], expected)
        self.assertEqual(len(verified['results']), 2)
        self.assertFalse(verified['authenticated'])
        changed = copy.deepcopy(expected)
        changed['logical_equal'] = not changed['logical_equal']
        with self.assertRaises(ResearchError) as caught:
            build_bundle([self.result, self.result], comparison=changed)
        self.assertEqual(caught.exception.code, 'comparison_result_mismatch')


class CaptureValidationEdges(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / 'source'
        self.source.write_bytes(FIXTURE.read_bytes())
        self.target = self.root / 'output'
        self.original = self.source.read_bytes()

    def test_missing_permission_and_symlink_sources_do_not_publish(self):
        for source in (self.root / 'missing', self.root):
            with self.subTest(source=source), self.assertRaises(ResearchError):
                export_records(source, self.target)
            self.assertFalse(self.target.exists())
        link = self.root / 'link'
        link.symlink_to(self.source)
        with self.assertRaises(ResearchError):
            export_records(link, self.target)
        self.assertEqual(self.source.read_bytes(), self.original)
        with patch('pi.capture_tools._directory', side_effect=PermissionError('denied')):
            with self.assertRaises(ResearchError) as caught:
                export_records(self.source, self.target)
        self.assertEqual(caught.exception.code, 'capture_io_failed')
        self.assertFalse(self.target.exists())

    def test_sparse_oversized_capture_is_rejected_before_copy(self):
        with self.source.open('r+b') as stream:
            stream.truncate(32 * 1024 * 1024 + 1)
        with self.assertRaises(ResearchError) as caught:
            export_records(self.source, self.target)
        self.assertEqual(caught.exception.code, 'capture_input_limit')
        self.assertFalse(self.target.exists())

    def test_source_replaced_while_snapshotting_rejects_and_preserves_replacement(self):
        real_fstat = os.fstat
        calls = 0
        def replace_after_first_stat(fd):
            nonlocal calls
            result = real_fstat(fd)
            calls += 1
            if calls == 1:
                self.source.unlink()
                self.source.write_bytes(b'replacement must survive')
            return result
        with patch('pi.capture_tools.os.fstat', side_effect=replace_after_first_stat):
            with self.assertRaises(ResearchError) as caught:
                export_records(self.source, self.target)
        self.assertEqual(caught.exception.code, 'capture_changed')
        self.assertEqual(self.source.read_bytes(), b'replacement must survive')
        self.assertFalse(self.target.exists())

    def test_cancelled_snapshot_and_invalid_selection_do_not_publish(self):
        event = threading.Event()
        event.set()
        with self.assertRaises(ResearchError) as caught:
            export_records(self.source, self.target, cancel_event=event)
        self.assertEqual(caught.exception.code, 'cancelled')
        for options in ({'first': 1 << 64}, {'last': True}, {'last': 1 << 64}, {'max_records': True}, {'max_records': 10001}, {'kinds': []}, {'kinds': ['sample', 'sample']}, {'kinds': 'sample'}, {'kinds': [1]}):
            with self.subTest(options=options), self.assertRaises(ResearchError) as caught:
                export_records(self.source, self.target, **options)
            self.assertEqual(caught.exception.code, 'invalid_selection')
        self.assertFalse(self.target.exists())
        self.assertEqual(self.source.read_bytes(), self.original)

    def test_corrupt_capture_does_not_return_verified_inspection(self):
        self.source.write_bytes(self.original.replace(b'2345000', b'2345001'))
        with self.assertRaises(ResearchError) as caught:
            inspect_capture(self.source)
        self.assertEqual(caught.exception.code, 'capture_invalid')
        self.assertFalse(self.target.exists())

    def write_records(self):
        bodies = [json.loads(line)['data'] for line in self.original.splitlines()]
        sample = bodies[1]
        lifecycle = {key: sample[key] for key in ('capture_id', 'generation', 'session_id')}
        lifecycle.update(kind='lifecycle', seq=2, logical_ns=43, payload={'state': 'active'})
        footer = bodies[2]
        footer.update(offered=2, admitted=2, written=2)
        previous = '0' * 64
        lines = []
        for body in (bodies[0], sample, lifecycle, footer):
            previous = hashlib.sha256(previous.encode() + b'\n' + encode(body)).hexdigest()
            lines.append(encode({'data': body, 'sha256': previous}) + b'\n')
        self.source.write_bytes(b''.join(lines))

    def test_actual_multi_record_selection_and_budget_never_publish_prefix(self):
        self.write_records()
        value = inspect_capture(self.source)
        self.assertEqual(value['lifecycle'], {'active': 1})
        self.assertEqual(value['types'], {'sample': 1, 'lifecycle': 1})
        self.assertEqual(value['duration_ns'], 1)
        with self.assertRaises(ResearchError) as caught:
            export_records(self.source, self.target, max_records=1)
        self.assertEqual(caught.exception.code, 'export_record_limit')
        self.assertFalse(self.target.exists())
        export_records(self.source, self.target, first=2, last=2, kinds=['lifecycle'])
        exported = json.loads(self.target.read_bytes())
        self.assertEqual([record['seq'] for record in exported['records']], [2])
        self.assertEqual(exported['records'][0]['payload'], {'state': 'active'})

    def test_unsupported_capture_version_and_missing_footer_do_not_export(self):
        for raw in (self.original.replace(b'"version":1', b'"version":2'), b'\n'.join(self.original.splitlines()[:-1]) + b'\n'):
            self.source.write_bytes(raw)
            with self.subTest(raw=raw[:20]), self.assertRaises(ResearchError):
                export_records(self.source, self.target)
            self.assertFalse(self.target.exists())

    def test_snapshot_directory_close_error_retires_descriptor_without_retry(self):
        import errno
        import pi.capture_tools as module
        real_directory = module._directory
        real_close = os.close
        directories = set()
        failed = []
        failed_identity = []
        retries = []
        def directory(path):
            fd = real_directory(path)
            directories.add(fd)
            return fd
        def close(fd):
            if failed and fd == failed[0]:
                try:
                    info = os.fstat(fd)
                except OSError:
                    retries.append(fd)
                else:
                    # TemporaryDirectory cleanup may legitimately reuse the number.
                    if (info.st_dev, info.st_ino) == failed_identity[0]:
                        retries.append(fd)
            if not failed and fd in directories:
                failed.append(fd)
                info = os.fstat(fd)
                failed_identity.append((info.st_dev, info.st_ino))
                real_close(fd)
                raise OSError(errno.EIO, 'directory close failed after release')
            real_close(fd)
        with patch('pi.capture_tools._directory', side_effect=directory), patch('pi.capture_tools.os.close', side_effect=close):
            with self.assertRaises(ResearchError) as caught:
                export_records(self.source, self.target)
            self.assertEqual(caught.exception.code, 'snapshot_cleanup_pending')
            owner = caught.exception.owner
            self.assertIsNotNone(owner)
            self.assertIsNone(owner.directory)
            self.assertIsNone(owner.raw_fd)
            self.assertTrue(owner.close())
            self.assertTrue(owner.close())
        self.assertEqual(len(failed), 1)
        self.assertEqual(retries, [])
        with self.assertRaises(OSError):
            os.fstat(failed[0])
        self.assertFalse(owner.path.parent.exists())
        self.assertFalse(self.target.exists())
        self.assertEqual(self.source.read_bytes(), self.original)

    def test_snapshot_fdopen_failure_closes_raw_descriptor_and_temporary(self):
        import pi.capture_tools as module
        real_owner = module._SnapshotOwner
        owners = []
        def owner():
            result = real_owner()
            owners.append(result)
            return result
        with patch('pi.capture_tools._SnapshotOwner', side_effect=owner), patch('pi.capture_tools.os.fdopen', side_effect=OSError('fdopen failed')):
            with self.assertRaises(ResearchError) as caught:
                export_records(self.source, self.target)
        self.assertEqual(caught.exception.code, 'capture_io_failed')
        self.assertIsNone(owners[0].raw_fd)
        self.assertIsNone(owners[0].directory)
        self.assertFalse(owners[0].path.parent.exists())
        self.assertFalse(self.target.exists())
