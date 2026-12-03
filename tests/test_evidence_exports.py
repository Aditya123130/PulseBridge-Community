"""Export safety and independent literal capture behavior."""
import hashlib
import json
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

FIXTURE = Path(__file__).parent / 'fixtures' / 'capture-v1-golden.jsonl'


class ExportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def api(self):
        try:
            from pi.exports import write_export
        except ImportError:
            self.fail('bounded export capability missing')
        return write_export

    def test_written_bytes_receipt_and_existing_source_preserved(self):
        export = self.api()
        target = self.root / 'output.json'
        receipt = export(target, b'abc')
        self.assertEqual(target.read_bytes(), b'abc')
        self.assertEqual(receipt, dict(bytes=3, sha256=hashlib.sha256(b'abc').hexdigest(), complete=True, synced=False, durable_requested=False))
        with self.assertRaises(ValueError):
            export(target, b'changed', sources=(target,))
        self.assertEqual(target.read_bytes(), b'abc')

    def test_symlink_and_parent_symlink_reject(self):
        export = self.api()
        (self.root / 'real').mkdir()
        (self.root / 'alias').symlink_to(self.root / 'real', target_is_directory=True)
        with self.assertRaises(ValueError):
            export(self.root / 'alias' / 'new', b'x')
        link = self.root / 'link'
        link.symlink_to(self.root / 'missing')
        with self.assertRaises(ValueError):
            export(link, b'x')
        self.assertFalse((self.root / 'missing').exists())

    def test_concurrent_same_destination_exactly_one_success(self):
        export = self.api()
        target = self.root / 'race'
        def write(value):
            try:
                export(target, value)
                return True
            except ValueError:
                return False
        with ThreadPoolExecutor(2) as workers:
            self.assertEqual(sorted(workers.map(write, (b'one', b'two'))), [False, True])
        self.assertIn(target.read_bytes(), (b'one', b'two'))

    def test_cancel_and_invalid_arguments_create_nothing(self):
        export = self.api()
        event = threading.Event()
        event.set()
        for kwargs, content in (({'cancel_event': event}, b'x'), ({'durable': 1}, b'x'), ({}, 'text'), ({}, b'x' * (8 * 1024 * 1024 + 1))):
            with self.assertRaises(ValueError):
                export(self.root / 'absent', content, **kwargs)
            self.assertFalse((self.root / 'absent').exists())

    def test_write_and_fsync_failures_remove_partial(self):
        export = self.api()
        for operation in ('write', 'fsync'):
            with patch('pi.exports.os.' + operation, side_effect=OSError('ENOSPC')):
                with self.assertRaises(ValueError):
                    export(self.root / 'partial', b'payload', durable=True)
            self.assertFalse((self.root / 'partial').exists())

    def test_cleanup_failure_retains_owner_for_retry(self):
        export = self.api()
        with patch('pi.exports.os.write', side_effect=OSError('disk')), patch('pi.exports.os.unlink', side_effect=OSError('busy')):
            with self.assertRaises(ValueError) as caught:
                export(self.root / 'partial', b'payload')
        owner = caught.exception.owner
        self.assertIsNotNone(owner)
        owner.close()
        self.assertFalse((self.root / 'partial').exists())

    def test_short_write_and_midwrite_cancellation_remove_partial(self):
        export = self.api()
        with patch('pi.exports.os.write', return_value=0):
            with self.assertRaises(ValueError):
                export(self.root / 'short', b'abc')
        self.assertFalse((self.root / 'short').exists())
        event = threading.Event()
        import os
        real_write = os.write
        def cancel_after_write(fd, block):
            written = real_write(fd, block)
            event.set()
            return written
        with patch('pi.exports.os.write', side_effect=cancel_after_write):
            with self.assertRaises(ValueError):
                export(self.root / 'cancelled', b'x' * 100000, cancel_event=event)
        self.assertFalse((self.root / 'cancelled').exists())

    def test_invalid_sources_bound_does_not_create_output(self):
        export = self.api()
        with self.assertRaises(ValueError):
            export(self.root / 'absent', b'abc', sources=[self.root / 'x'] * 17)
        self.assertFalse((self.root / 'absent').exists())

    def test_durable_export_syncs_and_empty_content_allowed(self):
        receipt = self.api()(self.root / 'empty', b'', durable=True)
        self.assertTrue(receipt['synced'])
        self.assertTrue(receipt['complete'])
        self.assertEqual(receipt['bytes'], 0)


class CaptureToolsTests(unittest.TestCase):
    def test_golden_inspection_has_actual_sample_range_and_loss(self):
        from pi.capture_tools import inspect_capture
        result = inspect_capture(FIXTURE)
        self.assertEqual(result['types'], {'sample': 1})
        self.assertEqual(result['first_logical_ns'], 42)
        self.assertEqual(result['last_logical_ns'], 42)
        self.assertEqual(result['duration_ns'], 0)
        self.assertEqual(result['last_sequence'], 1)
        self.assertEqual(result['declared_loss'], 0)
        self.assertTrue(result['complete'])

    def test_selected_export_and_empty_selection_preserve_original(self):
        from pi.capture_tools import export_records
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / 'selected.json'
            original = FIXTURE.read_bytes()
            receipt = export_records(FIXTURE, target)
            value = json.loads(target.read_bytes())
            self.assertTrue(receipt['complete'])
            self.assertEqual(value['records'][0]['payload']['movement_micro_pct'], -1250000)
            self.assertEqual(value['source']['sha256'], '4291b3147ba873f55c098a6591b901e984ec5ff71ebeac6a08a98d851ac21ba5')
            self.assertEqual(FIXTURE.read_bytes(), original)
            target.unlink()
            export_records(FIXTURE, target, first=2)
            self.assertEqual(json.loads(target.read_bytes())['records'], [])

    def test_corrupted_unselected_tail_cannot_publish(self):
        from pi.capture_tools import export_records
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'bad'
            source.write_bytes(FIXTURE.read_bytes() + b'garbage\n')
            target = Path(directory) / 'export'
            with self.assertRaises(ValueError):
                export_records(source, target, first=99)
            self.assertFalse(target.exists())

    def test_invalid_selection_and_record_budget_reject(self):
        from pi.capture_tools import export_records
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / 'export'
            for kwargs in ({'first': 0}, {'last': 0}, {'max_records': 0}, {'kinds': ['unknown']}, {'first': True}):
                with self.assertRaises(ValueError):
                    export_records(FIXTURE, target, **kwargs)
            self.assertFalse(target.exists())
class CaptureInspectionIncompleteTests(unittest.TestCase):
    def test_missing_footer_preserves_explicit_partial_observations(self):
        from pi.capture_tools import inspect_capture
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'partial'
            source.write_bytes(b''.join(FIXTURE.read_bytes().splitlines(keepends=True)[:-1]))
            value = inspect_capture(source)
            self.assertFalse(value['complete'])
            self.assertFalse(value['integrity_verified'])
            self.assertIsNone(value['declared_loss'])
            self.assertEqual(value['types'], {'sample': 1})

    def test_capture_record_limit_does_not_publish_prefix(self):
        from pi.capture_tools import export_records
        # A valid one-record source with an explicit nonexistent kind selects zero.
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / 'none'
            export_records(FIXTURE, target, kinds=['lifecycle'])
            value = json.loads(target.read_bytes())
            self.assertEqual(value['selection']['selected'], 0)
            self.assertTrue(value['source']['integrity_verified'])
