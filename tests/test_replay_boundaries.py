from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from pi import ReplayConfig, ReplaySession, ReplaySource, ReplayError, ReaderLimits
import pi.replay_source as source_module
from pi import ReplayTimeout
from replay_fixtures import capture


class ReplayBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(); self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / 'source'

    def session(self, **kwargs):
        session = ReplaySession(ReplaySource(self.path), **kwargs)
        self.addCleanup(session.close)
        return session

    def test_empty_capture_has_no_invented_clock_or_output(self):
        capture(self.path, ())
        s = self.session(); s.prepare(); s.start()
        self.assertIsNone(s.read(2))
        status = s.status()
        self.assertEqual((status.eligible, status.delivered, status.logical_ns, status.origin_ns), (0, 0, None, None))
        self.assertTrue(status.complete)

    def test_equal_timestamps_and_large_gap_preserve_literal_order(self):
        capture(self.path)
        s = self.session(); s.prepare(); s.start()
        actual = []
        while (event := s.read(2)) is not None:
            actual.append((event.record.seq, event.record.payload['symbol'], event.record.logical_ns, event.elapsed_ns))
        self.assertEqual(actual, [(1,'event-1',42,0), (2,'event-2',42,0), (3,'event-3',1000000000000,999999999958)])
        self.assertTrue(s.status().complete)

    def test_advance_horizon_inclusive_and_does_not_invent_event_time(self):
        capture(self.path)
        s = self.session(); s.prepare()
        self.assertFalse(s.advance_to(41, 2))
        self.assertIsNone(s.status().logical_ns)
        self.assertTrue(s.advance_to(42, 2))
        self.assertEqual(s.status().logical_ns, 42)
        self.assertEqual([s.read(2).record.seq, s.read(2).record.seq], [1, 2])
        self.assertFalse(s.advance_to(999999999999, 2))
        self.assertEqual(s.status().logical_ns, 42)
        self.assertTrue(s.advance_to(1000000000000, 2))
        self.assertEqual(s.read(2).elapsed_ns, 999999999958)
        self.assertIsNone(s.read(2))

    def test_complete_means_delivered_not_merely_exhausted(self):
        capture(self.path, (1,2,3))
        s = self.session(); s.prepare()
        self.assertTrue(s.advance_to(3, 2))
        self.assertTrue(s.status().exhausted)
        self.assertFalse(s.status().complete)
        self.assertEqual(s.status().pending, 3)
        for _ in range(3):
            s.read(2)
        self.assertTrue(s.status().complete)

    def test_prepared_snapshot_is_independent_of_original_source_changes(self):
        capture(self.path, (1,2))
        s = self.session(); s.prepare()
        self.path.write_bytes(b'changed after preparation')
        s.start()
        self.assertEqual([s.read(2).record.seq, s.read(2).record.seq], [1,2])
        self.assertIsNone(s.read(2))

    def test_partial_unsupported_order_and_identity_reject_before_output(self):
        cases = [lambda b:b[-1].update(complete=False),
                 lambda b:b[0].update(version=2), lambda b:b[2].update(logical_ns=0),
                 lambda b:b[1].update(generation=3), lambda b:b[1].update(kind='unknown')]
        for bad in cases:
            with self.subTest(bad=bad):
                capture(self.path, bad=bad)
                s = self.session()
                with self.assertRaises(ReplayError): s.prepare()
                self.assertEqual(s.status().delivered, 0)
                self.assertIsNone(s.status().eligible)

    def test_input_record_duration_and_queue_byte_limits(self):
        capture(self.path)
        configs = [ReplayConfig(max_records=2), ReplayConfig(max_logical_ns=3),
                   ReplayConfig(max_pending_bytes=1),
                   ReplayConfig(reader_limits=ReaderLimits(max_file_bytes=1))]
        for config in configs:
            with self.subTest(config=config):
                s = self.session(config=config)
                with self.assertRaises(ReplayError): s.prepare()
                self.assertEqual(s.status().admitted, 0)

    def test_fifo_and_symlink_sources_do_not_block_or_follow(self):
        import os
        fifo = Path(self.folder.name) / 'fifo'; os.mkfifo(fifo)
        target = Path(self.folder.name) / 'link'; target.symlink_to(fifo)
        for path in (fifo, target):
            s = ReplaySession(ReplaySource(path)); self.addCleanup(s.close)
            with self.subTest(path=path), self.assertRaises(ReplayError): s.prepare()

    def test_cancelled_preparation_retains_owner_until_cleanup(self):
        capture(self.path)
        s = self.session()
        entered, release = threading.Event(), threading.Event()
        original = source_module.CaptureReader.verify
        def gated(reader, **kwargs):
            entered.set()
            if not release.wait(2): raise AssertionError('test release timeout')
            return original(reader, **kwargs)
        errors = []
        def prepare():
            try: s.prepare()
            except ReplayError: errors.append('cancelled')
        with patch.object(source_module.CaptureReader, 'verify', gated):
            thread = threading.Thread(target=prepare); thread.start()
            self.addCleanup(thread.join, 2); self.addCleanup(release.set)
            self.assertTrue(entered.wait(2))
            s.cancel()
            status = s.close(0)
            self.assertEqual(status.shutdown_error, 'cleanup_timeout')
            self.assertNotEqual(status.state, 'closed')
            release.set(); thread.join(2)
            self.assertFalse(thread.is_alive())
        self.assertEqual(errors, ['cancelled'])
        self.assertEqual(s.close(2).state, 'closed')

    def test_failure_closes_iterator_and_snapshot_independently(self):
        capture(self.path, (1,))
        s = self.session()
        class BrokenIterator:
            def __next__(self): raise OSError('read failed')
            def close(self): raise OSError('iterator close failed')
        with patch.object(source_module._PreparedSource, 'records', return_value=BrokenIterator()):
            s.prepare()
            path = s._prepared.path
            s.start()
            with self.assertRaises(ReplayError): s.read(2)
            s.close(2)
        self.assertFalse(path.exists(), 'iterator cleanup failure must not skip snapshot removal')
        self.assertFalse(s.status().complete)

    def test_config_types_and_invalid_advance_are_rejected(self):
        with self.assertRaises(TypeError): ReplaySession(self.path)
        with self.assertRaises(TypeError): ReplaySession(ReplaySource(self.path), config={})
        with self.assertRaises(ValueError): ReplayConfig(reader_limits={})
        capture(self.path, (42,))
        s = self.session(); s.prepare()
        for value in (-1, True, 1<<64, 1.5):
            with self.subTest(value=value), self.assertRaises(ValueError): s.advance_to(value)
        s.step(2); s.read(2)
        with self.assertRaises(ValueError): s.advance_to(41)

    def test_preparation_deadline_returns_with_live_owner_and_progress(self):
        capture(self.path)
        s = self.session()
        entered, release = threading.Event(), threading.Event()
        original = source_module.CaptureReader.verify
        def gated(reader, **kwargs):
            entered.set()
            if not release.wait(3): raise AssertionError('test release timeout')
            return original(reader, **kwargs)
        self.addCleanup(release.set)
        with patch.object(source_module.CaptureReader, 'verify', gated):
            with self.assertRaises(ReplayTimeout): s.prepare(timeout=.01)
            self.assertTrue(entered.wait(1))
            self.assertEqual(s.status().state, 'preparing')
            self.assertTrue(s.status().worker_alive)
            self.assertEqual(s.status().validated, 3)
            self.assertGreater(s.status().bytes_copied, 0)
            s.cancel(); release.set(); s.close(2)

    def test_failed_snapshot_cleanup_retains_resource_for_later_close(self):
        capture(self.path, (1,))
        s = self.session()
        original = source_module._PreparedSource.close
        paths = []
        entered, release = threading.Event(), threading.Event()
        def broken(prepared):
            paths.append(prepared.path)
            entered.set()
            if not release.wait(2): raise AssertionError('release timeout')
            raise OSError('cleanup unavailable')
        self.addCleanup(release.set)
        with patch.object(source_module._PreparedSource, 'close', broken):
            s.prepare(); s.start()
            self.assertTrue(entered.wait(2))
            self.assertEqual(s.read(2).record.seq, 1)
            release.set()
            with self.assertRaises(ReplayError): s.read(2)
            status = s.close(.01)
            self.assertNotEqual(status.state, 'closed')
            self.assertEqual(status.cleanup_error, 'snapshot_cleanup_failed')
            self.assertFalse(status.complete)
            self.assertTrue(paths[0].exists())
        self.assertEqual(s.close(2).state, 'closed')
        self.assertFalse(paths[0].exists())

    def test_preparation_error_cleanup_failure_retains_snapshot(self):
        self.path.write_bytes(b'bad input\n')
        s = self.session()
        paths = []
        def broken(prepared):
            paths.append(prepared.path)
            raise OSError('cleanup unavailable')
        with patch.object(source_module._PreparedSource, 'close', broken):
            with self.assertRaises(ReplayError): s.prepare()
            self.assertNotEqual(s.close(.01).state, 'closed')
        self.assertEqual(s.close(2).state, 'closed')
        self.assertFalse(paths[0].exists())


if __name__ == '__main__': unittest.main()
