"""Actual capture writer lifecycle with deterministic filesystem boundaries."""
import importlib
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
import uuid


class BoundaryFile:
    def __init__(self, file, *, fail=None, block=None, entered=None, release=None):
        self.file = file
        self.fail = fail
        self.block = block
        self.entered = entered or threading.Event()
        self.release = release or threading.Event()
        self.closed = False

    def write(self, data):
        if self.block == 'write':
            self.entered.set()
            if not self.release.wait(5):
                raise OSError('fixture release missing')
        if self.fail == 'write':
            raise OSError('disk secret must not escape')
        if self.fail == 'partial':
            self.file.write(data[:3])
            self.fail = 'write'
            return 3
        if self.fail == 'zero':
            return 0
        return self.file.write(data)

    def flush(self):
        if self.fail == 'flush':
            raise OSError('flush secret')
        return self.file.flush()

    def fileno(self):
        return self.file.fileno()

    def close(self):
        if self.block == 'close':
            self.entered.set()
            if not self.release.wait(5):
                raise OSError('fixture release missing')
        self.closed = True
        self.file.close()
        if self.fail == 'close':
            raise OSError('close secret')


class CaptureLifecycleTests(unittest.TestCase):
    def setUp(self):
        try:
            self.module = importlib.import_module('pi.capture')
            self.models = importlib.import_module('pi.capture_models')
        except ImportError as error:
            self.fail(f'Capture infrastructure not implemented: {error}')
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / 'capture.jsonl'
        self.handles = []
        self.addCleanup(self.cleanup_handles)

    def cleanup_handles(self):
        for h in self.handles:
            h.stop(timeout=5, cancel=True)

    def start(self, **config):
        h = self.module.CaptureHandle(self.path, session_id=str(uuid.uuid4()), generation=1,
                                      config=self.models.CaptureConfig(**config))
        self.handles.append(h)
        return h

    def coherent(self, s):
        self.assertEqual(s.offered, s.admitted + s.rejected)
        self.assertEqual(s.admitted, s.written + s.failed + s.discarded + s.pending)

    def test_complete_file_counts_match_strict_reader(self):
        h = self.start(fsync=True)
        result = h.stop(timeout=2)
        self.coherent(result)
        self.assertTrue(result.complete)
        self.assertTrue(result.synced)
        self.assertFalse(result.writer_alive)
        self.assertEqual(result.pending, 0)
        reader = importlib.import_module('pi.capture_format').CaptureReader(self.path)
        summary = reader.verify()
        self.assertTrue(summary.complete)
        self.assertEqual(len(tuple(reader.records())), result.written)
        self.assertEqual(os.stat(self.path).st_mode & 0o777, 0o600)

    def test_existing_destination_and_symlink_are_never_overwritten(self):
        self.path.write_text('preserved')
        with self.assertRaises(FileExistsError):
            self.start()
        self.assertEqual(self.path.read_text(), 'preserved')
        self.path.unlink()
        target = Path(self.directory.name) / 'target'
        target.write_text('preserved')
        self.path.symlink_to(target)
        with self.assertRaises(OSError):
            self.start()
        self.assertEqual(target.read_text(), 'preserved')

    def test_repeated_stop_freezes_accounting(self):
        h = self.start()
        a = h.stop(timeout=2)
        b = h.stop(timeout=2)
        self.assertEqual(a, b)
        self.assertFalse(h._offer(1, 'lifecycle', {'state': 'active'}))
        self.assertEqual(b, h.status())

    def test_foreign_generation_cannot_mutate_capture(self):
        h = self.start()
        a = h.status().offered
        self.assertFalse(h._offer(2, 'lifecycle', {'state': 'active'}))
        self.assertEqual(h.status().offered, a)
        self.assertTrue(h.stop(timeout=2).complete)

    def fault(self, **options):
        opened = self.module._open_output
        files = []
        def wrap(path):
            f = BoundaryFile(opened(path), **options)
            files.append(f)
            return f
        with patch.object(self.module, '_open_output', wrap):
            h = self.start(flush_records=1)
        return h, files[0]

    def test_write_failure_is_sanitized_and_closes_owner(self):
        h, file = self.fault(fail='write')
        s = h.wait(timeout=2)
        self.coherent(s)
        self.assertFalse(s.complete)
        self.assertEqual(s.primary_error, 'write_failed')
        self.assertNotIn('secret', repr(s))
        self.assertTrue(file.closed)

    def test_partial_line_and_zero_progress_are_not_written_records(self):
        for mode in ('partial', 'zero'):
            with self.subTest(mode=mode):
                self.path = Path(self.directory.name) / (mode + '.jsonl')
                h, _ = self.fault(fail=mode)
                s = h.wait(timeout=2)
                self.coherent(s)
                self.assertFalse(s.complete)
                self.assertEqual(s.written, 0)
                self.assertEqual(s.primary_error, 'write_failed')

    def test_flush_failure_does_not_claim_completion(self):
        h, _ = self.fault(fail='flush')
        s = h.wait(timeout=2)
        self.coherent(s)
        self.assertFalse(s.complete)
        self.assertEqual(s.primary_error, 'flush_failed')

    def test_close_failure_is_separate_and_not_complete(self):
        h, _ = self.fault(fail='close')
        s = h.stop(timeout=2)
        self.assertFalse(s.complete)
        self.assertEqual(s.cleanup_error, 'close_failed')
        self.coherent(s)

    def test_fsync_failure_is_not_durable(self):
        with patch.object(self.module.os, 'fsync', side_effect=OSError('sync private')):
            h = self.start(fsync=True)
            s = h.stop(timeout=2)
        self.assertFalse(s.complete)
        self.assertFalse(s.synced)
        self.assertEqual(s.primary_error, 'sync_failed')

    def test_timeout_during_cleanup_is_not_terminal_success(self):
        h, file = self.fault(block='close')
        self.addCleanup(file.release.set)
        h.stop(timeout=.01)
        self.assertTrue(file.entered.wait(2))
        s = h.stop(timeout=.01)
        self.assertTrue(s.writer_alive)
        self.assertFalse(s.complete)
        self.assertEqual(s.shutdown_error, 'cleanup_timeout')
        file.release.set()
        end = h.wait(timeout=2)
        self.coherent(end)
        self.assertFalse(end.writer_alive)
        self.assertIsNotNone(end.shutdown_error)

    def test_queue_limit_and_cancel_include_inflight_pending(self):
        entered, release = threading.Event(), threading.Event()
        opened = self.module._open_output
        with patch.object(self.module, '_open_output', lambda p: BoundaryFile(
                opened(p), block='write', entered=entered, release=release)):
            h = self.start(max_pending_records=2)
        self.addCleanup(release.set)
        self.assertTrue(entered.wait(2))
        self.assertTrue(h._offer(1, 'lifecycle', {'state': 'active'}))
        self.assertFalse(h._offer(1, 'lifecycle', {'state': 'active'}))
        s = h.stop(timeout=.01, cancel=True)
        self.coherent(s)
        self.assertEqual(s.rejected, 1)
        self.assertGreater(s.pending, 0)
        self.assertFalse(s.complete)
        release.set()
        final = h.wait(timeout=2)
        self.coherent(final)
        self.assertEqual(final.pending, 0)
        self.assertFalse(final.complete)

    def test_concurrent_stop_has_one_writer_and_consistent_result(self):
        h = self.start()
        results = []
        threads = [threading.Thread(target=lambda: results.append(h.stop(timeout=2))) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(3)
            self.assertFalse(thread.is_alive())
        self.assertEqual(len(results), 4)
        self.assertTrue(all(not s.writer_alive for s in results))
        self.assertTrue(h.status().complete)

    def test_terminal_cancel_cannot_rewrite_success(self):
        h = self.start()
        a = h.stop(timeout=2)
        self.assertTrue(a.complete)
        self.assertEqual(h.stop(timeout=2, cancel=True), a)

    def test_impossible_file_budget_rejected_before_creation(self):
        with self.assertRaises(ValueError):
            self.start(max_file_bytes=1)
        self.assertFalse(self.path.exists())

    def test_invalid_lifecycle_rejected_without_emitting_malformed_capture(self):
        h = self.start()
        self.assertFalse(h._offer(1, 'lifecycle', {'state': 'unknown'}))
        s = h.stop(timeout=2)
        self.coherent(s)
        self.assertEqual(s.rejected, 1)
        self.assertEqual(s.primary_error, 'invalid_record')

    def test_partial_data_line_fails_exactly_one_admitted_record(self):
        entered,release=threading.Event(),threading.Event()
        opened=self.module._open_output
        class PartialData(BoundaryFile):
            calls=0
            def write(self,data):
                self.calls+=1
                if self.calls==1:return self.file.write(data)
                if self.calls==2:
                    entered.set()
                    if not release.wait(3):raise OSError('fixture release missing')
                    self.file.write(data[:3])
                    return 3
                raise OSError('partial selected record')
        with patch.object(self.module,'_open_output',lambda p:PartialData(opened(p))):
            h=self.start()
        self.addCleanup(release.set)
        self.assertTrue(entered.wait(2))
        self.assertTrue(h._offer(1,'lifecycle',{'state':'active'}))
        release.set()
        s=h.wait(timeout=2)
        self.coherent(s)
        self.assertEqual((s.admitted,s.written,s.failed,s.discarded,s.pending),(2,0,1,1,0))
        self.assertEqual(s.primary_error,'write_failed')
        self.assertFalse(s.complete)

    def test_primary_failure_cleanup_timeout_and_cleanup_error_remain_separate(self):
        opened=self.module._open_output
        class Combined(BoundaryFile):
            def close(self):
                super().close()
                raise OSError('cleanup secret')
        files=[]
        def wrap(p):
            f=Combined(opened(p),fail='write',block='close');files.append(f);return f
        with patch.object(self.module,'_open_output',wrap):h=self.start()
        file=files[0]
        self.addCleanup(file.release.set)
        self.assertTrue(file.entered.wait(2))
        s=h.stop(timeout=.001)
        self.assertEqual(s.primary_error,'write_failed')
        self.assertEqual(s.shutdown_error,'cleanup_timeout')
        file.release.set()
        s=h.wait(timeout=2)
        self.coherent(s)
        self.assertEqual(s.primary_error,'write_failed')
        self.assertEqual(s.shutdown_error,'cleanup_timeout')
        self.assertEqual(s.cleanup_error,'close_failed')
        self.assertFalse(s.complete)


if __name__ == '__main__':
    unittest.main()
