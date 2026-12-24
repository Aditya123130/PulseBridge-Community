"""Progress, loss, durability and queue pressure (V8.5 A5, M12) on both capture engines.

One snapshot must be coherent at any moment, and every record that does not reach the file must
be in exactly one counter. The faults are real ones: a pipe nobody reads and a full device.
"""
import ctypes
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'tests')]

import capture_native_fixture as fixture  # noqa: E402
from pi import CaptureConfig  # noqa: E402
from pi import _capture_native as native  # noqa: E402
from pi import capture as python_capture  # noqa: E402
from pi.capture import CaptureHandle, _snapshot_from_row  # noqa: E402
from pi.capture_models import PROGRESS_COUNTERS  # noqa: E402
from pi.capture_tools import inspect_capture  # noqa: E402

SID = '12345678-1234-5678-1234-567812345678'


def row(index):
    return dict(index=index, request_id=index, sequence=index, boot_id='boot-1', symbol='IDLE', movement_pct=1.25,
                source='calibrated', latency_us=123.456, request_started_ns=10 + index, received_ns=20 + index,
                classified_ns=30 + index, nonce=7)


class ProgressContract:
    """Mixed into one TestCase per engine."""
    def create(self, path, config, fd=None):
        raise NotImplementedError

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / 'capture'

    def offer(self, handle, index, generation=3):
        return handle._offer_sample(_snapshot_from_row(row(index), 'software_fixture', generation),
                                    'software_fixture', generation)

    def check(self, handle):
        p = handle.progress()
        self.assertEqual(p['offered'], p['admitted'] + p['rejected'])
        self.assertEqual(p['admitted'], p['written'] + p['failed'] + p['discarded'] + p['pending'])
        self.assertEqual(p['written'], p['flushed'] + p['unflushed'])
        self.assertGreaterEqual(p['unflushed'], 0)
        self.assertEqual(p['oldest_pending_ns'] is None, p['pending'] == 0)
        self.assertEqual(p['durable'] is None, p['durable_ns'] is None)
        if p['durable'] is not None:
            self.assertLessEqual(p['durable'], p['flushed'])
        self.assertLessEqual(p['pressure_ns'], p['snapshot_ns'])
        self.assertEqual(p['clock_anomalies'], 0)
        return p

    def blocked(self, **config):
        """A capture into a full pipe, so its writer stops at the first flush."""
        read, write = os.pipe()
        os.set_blocking(write, False)
        try:
            while True:
                os.write(write, b'x' * 4096)
        except BlockingIOError:
            pass
        os.set_blocking(write, True)
        handle = self.create(self.path, CaptureConfig(**config), write)
        self.addCleanup(lambda: handle.stop(timeout=10, cancel=True))
        closed = threading.Event()

        def drain():
            while os.read(read, 65536):
                pass
            closed.set()
        reader = threading.Thread(target=drain, daemon=True)

        def finish():
            if reader.ident is None:
                reader.start()
            reader.join(10)
            os.close(read)
        self.addCleanup(finish)
        return handle, reader

    def test_a_synced_capture_counts_every_record_as_durable(self):
        handle = self.create(self.path, CaptureConfig(fsync=True))
        self.assertIsNone(self.check(handle)['durable'])
        for i in range(200):
            self.assertTrue(self.offer(handle, i))
            self.check(handle)
        status = handle.stop(timeout=30)
        p = self.check(handle)
        self.assertTrue(status.complete and status.synced)
        self.assertEqual((p['written'], p['flushed'], p['durable'], p['unflushed']), (201, 201, 201, 0))
        self.assertFalse(p['writer_alive'])
        # T5 lies between the last admission and this snapshot, on the capture's own time axis.
        records = [r for r in verify_records(self.path) if r['kind'] == 'sample']
        self.assertGreaterEqual(p['durable_ns'], records[-1]['logical_ns'])
        self.assertLessEqual(p['durable_ns'], p['snapshot_ns'])
        self.assertAlmostEqual(p['origin_ns'] + p['snapshot_ns'], time.monotonic_ns(), delta=5e9)

    def test_without_fsync_nothing_is_called_durable(self):
        handle = self.create(self.path, CaptureConfig())
        self.offer(handle, 1)
        self.assertTrue(handle.stop(timeout=30).complete)
        p = self.check(handle)
        self.assertEqual((p['written'], p['flushed'], p['durable'], p['durable_ns']), (2, 2, None, None))

    def test_overload_is_counted_once_and_ends_visibly(self):
        handle, reader = self.blocked(max_pending_records=16, flush_records=1)
        accepted = 0
        while self.offer(handle, accepted):
            accepted += 1
            self.assertLess(accepted, 1000)
        p = self.check(handle)
        self.assertEqual(p['rejected'], 1)
        self.assertEqual(p['high_water_records'], 16)
        self.assertEqual(p['pressure_episodes'], 1)
        self.assertEqual(handle.status().primary_error, 'queue_limit')
        for i in range(5):
            self.assertFalse(self.offer(handle, i))
        self.assertFalse(self.offer(handle, 1, generation=4))
        self.assertFalse(handle._offer_sample(_snapshot_from_row(row(1), 'custom', 4), 'custom', 3))
        p = self.check(handle)
        self.assertEqual((p['refused_closed'], p['refused_generation'], p['rejected']), (5, 2, 1))
        reader.start()
        status = handle.stop(timeout=30)
        p = self.check(handle)
        self.assertFalse(status.complete)
        self.assertEqual(p['pending'], 0)
        self.assertGreater(p['discarded'], 0)
        self.assertEqual(p['written'] + p['discarded'] + p['failed'], accepted + 1)
        self.assertFalse(p['under_pressure'])
        self.assertGreater(p['pressure_ns'], 0)

    def test_a_stalled_writer_shows_its_backlog_and_a_reader_never_waits_for_it(self):
        handle, reader = self.blocked(max_pending_records=64, flush_records=1)
        for i in range(40):
            self.assertTrue(self.offer(handle, i))
        first = self.check(handle)
        while first['written'] == 0:  # The writer stops after its first record, on the flush.
            time.sleep(.001)
            first = self.check(handle)
        self.assertTrue(first['under_pressure'])
        time.sleep(.05)
        started = time.monotonic()
        for _ in range(100):
            last = self.check(handle)
        self.assertLess(time.monotonic() - started, 2)
        self.assertEqual((last['written'], last['pending']), (first['written'], first['pending']))
        self.assertGreaterEqual(last['oldest_pending_ns'], first['oldest_pending_ns'] + 40_000_000)
        self.assertGreaterEqual(last['pressure_ns'], first['pressure_ns'] + 40_000_000)
        reader.start()
        self.assertTrue(handle.stop(timeout=30).complete)
        p = self.check(handle)
        self.assertEqual((p['flushed'], p['discarded'], p['pressure_episodes']), (41, 0, 1))

    def test_a_cancel_counts_what_it_discards(self):
        handle, reader = self.blocked(max_pending_records=64, flush_records=1)
        for i in range(20):
            self.assertTrue(self.offer(handle, i))
        handle._request_stop(cancel=True)
        reader.start()
        status = handle.stop(timeout=30)
        self.assertEqual(status.state, 'cancelled')
        p = self.check(handle)
        self.assertGreater(p['discarded'], 0)
        self.assertEqual(p['written'] + p['discarded'], 21)

    @unittest.skipUnless(os.path.exists('/dev/full'), 'needs /dev/full')
    def test_a_full_disk_leaves_no_record_unaccounted(self):
        handle = self.create(self.path, CaptureConfig(fsync=True), os.open('/dev/full', os.O_WRONLY))
        for i in range(400):
            if not self.offer(handle, i):
                break
        status = handle.stop(timeout=30)
        p = self.check(handle)
        self.assertEqual(status.state, 'failed')
        self.assertIn(status.primary_error, ('write_failed', 'flush_failed'))
        self.assertEqual((p['flushed'], p['pending'], p['durable']), (0, 0, None))
        self.assertEqual(p['unflushed'], p['written'])  # Written to the buffer, never to the file.

    def test_a_sync_failure_is_not_durability(self):
        handle, reader = self.blocked(fsync=True)  # A pipe cannot be synced.
        self.offer(handle, 1)
        reader.start()
        status = handle.stop(timeout=30)
        p = self.check(handle)
        self.assertEqual((status.primary_error, status.synced), ('sync_failed', False))
        self.assertEqual((p['written'], p['flushed'], p['durable']), (2, 2, None))

    def test_snapshots_stay_coherent_while_records_flow(self):
        # A flush per record: many snapshots fall between a flush and the records behind it.
        handle = self.create(self.path, CaptureConfig(max_pending_records=4096, flush_records=1))
        failures, stop = [], threading.Event()

        def watch():
            previous = dict.fromkeys(PROGRESS_COUNTERS, 0)
            try:
                while not stop.is_set():
                    p = self.check(handle)
                    for name in PROGRESS_COUNTERS:
                        if name not in ('pending', 'pending_bytes'):
                            self.assertGreaterEqual(p[name], previous[name], name)
                    previous = p
            except BaseException as error:
                failures.append(error)
        threads = [threading.Thread(target=watch) for _ in range(2)]
        for thread in threads:
            thread.start()
        try:
            for i in range(3000):
                self.assertTrue(self.offer(handle, i))
                if i % 64 == 0:
                    time.sleep(.0005)
        finally:
            stop.set()
            for thread in threads:
                thread.join()
        if failures:
            raise failures[0]
        self.assertTrue(handle.stop(timeout=30).complete)
        self.assertEqual(self.check(handle)['written'], 3001)

    def test_the_stage_minimum_is_measured_or_absent(self):
        handle = self.create(self.path, CaptureConfig())
        for i in range(50):
            self.offer(handle, i)
        self.assertTrue(handle.stop(timeout=30).complete)
        stages = handle.stage_timing()['stages']
        self.assertLess(stages['queue_wait']['mean_ns'], stages['write']['mean_ns'])  # Taken before written.
        for name, stage in stages.items():
            self.assertLessEqual(stage['min_ns'], stage['mean_ns'], name)
            self.assertIsNotNone(stage['p95_upper_ns'], name)
        self.path = self.path.with_name('second')
        silent = self.create(self.path, CaptureConfig(stage_timing=False))
        silent.stop(timeout=30)
        for stage in silent.stage_timing()['stages'].values():
            self.assertIsNone(stage['min_ns'])


def verify_records(path):
    assert inspect_capture(path)['complete']
    return [json.loads(line)['data'] for line in Path(path).read_bytes().splitlines()]


class PythonProgressTests(ProgressContract, unittest.TestCase):
    def create(self, path, config, fd=None):
        if fd is None:
            return CaptureHandle(path, session_id=SID, generation=3, config=config)
        with mock.patch.object(python_capture, '_open_output', lambda _: os.fdopen(fd, 'wb', 8192)):
            return CaptureHandle(path, session_id=SID, generation=3, config=config)

    def test_a_negative_stage_is_counted_and_never_recorded(self):
        handle = self.create(self.path, CaptureConfig())
        with handle._condition:
            before = handle._stages['write'][0]
            handle._observe_locked('write', -1)
            self.assertEqual((handle._stages['write'][0], handle._clock_anomalies), (before, 1))
        handle.stop(timeout=30)


class NativeProgressTests(ProgressContract, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.library = fixture.library()

    def create(self, path, config, fd=None):
        return native.NativeCaptureHandle(self.library, path, session_id=SID, generation=3, config=config, _fd=fd)

    def test_the_c_layout_matches_the_header(self):
        header = (ROOT / 'native/pb_capture.h').read_text()
        body = header[header.index('uint32_t version;   /* PB_PROGRESS_VERSION'):header.index('} pb_progress;')]
        body = re.sub(r'/\*.*?\*/', '', body, flags=re.S)
        names = [n.strip() for _, group in re.findall(r'(uint\d+_t)\s+([^;]+);', body) for n in group.split(',')]
        self.assertEqual(names, [name for name, _ in native._Progress._fields_])

    def test_the_c_interface_checks_its_arguments(self):
        handle = self.create(self.path, CaptureConfig())
        p = native._Progress()
        self.assertNotEqual(self.library.progress(handle._engine, ctypes.byref(p), ctypes.sizeof(p) - 8), 0)
        self.assertNotEqual(self.library.progress(None, ctypes.byref(p), ctypes.sizeof(p)), 0)
        handle.stop(timeout=30)


if __name__ == '__main__':
    unittest.main()
