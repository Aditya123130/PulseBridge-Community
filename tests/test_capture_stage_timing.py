"""Capture stage timing (V8.5 M11) on both capture engines, against the real clock.

Each written record is timed from admission to the writer taking it, to its line
being written and to the flush that hands it to the OS. Every number must come
from a measurement: what was not measured is None, never zero.
"""
import ctypes
from pathlib import Path
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'tests')]

import capture_native_fixture as fixture  # noqa: E402
from pi import CaptureConfig  # noqa: E402
from pi import _capture_native as native  # noqa: E402
from pi.capture import CaptureHandle, _snapshot_from_row  # noqa: E402
from pi.capture_models import STAGE_BUCKETS, STAGE_FLUSH_CAPACITY, STAGE_NAMES, summarize_stages  # noqa: E402

SID = '12345678-1234-5678-1234-567812345678'


def row(index):
    return dict(index=index, request_id=index, sequence=index, boot_id='boot-1', symbol='IDLE', movement_pct=1.25,
                source='calibrated', latency_us=123.456, request_started_ns=10 + index, received_ns=20 + index,
                classified_ns=30 + index, nonce=7)


def raw(counts=(), enabled=True, synced=False, sync_ns=0):
    """Raw stage timing with every stage holding the given durations."""
    out = dict(enabled=enabled, clock_resolution_ns=1, dropped=0, synced=synced, sync_ns=sync_ns)
    for name in STAGE_NAMES:
        buckets = [0] * STAGE_BUCKETS
        for ns in counts:
            buckets[ns.bit_length()] += 1
        out[name] = dict(count=len(counts), sum_ns=sum(counts), max_ns=max(counts, default=0), buckets=buckets)
    return out


class SummaryTests(unittest.TestCase):
    def test_nothing_measured_is_none_not_zero(self):
        s = summarize_stages(raw(enabled=False))
        self.assertFalse(s['enabled'])
        self.assertIsNone(s['sync_ns'])
        for stage in s['stages'].values():
            self.assertEqual(stage['count'], 0)
            for key in ('mean_ns', 'max_ns', 'p50_upper_ns', 'p99_upper_ns', 'p999_upper_ns'):
                self.assertIsNone(stage[key], key)

    def test_percentiles_are_bucket_upper_bounds_and_need_enough_samples(self):
        s = summarize_stages(raw([1000] * 98 + [5000, 70000]))['stages']['write']
        self.assertEqual((s['count'], s['max_ns'], s['mean_ns']), (100, 70000, (98000 + 75000) / 100))
        self.assertEqual(s['p50_upper_ns'], 1023)    # 1000 lies in [512, 1024).
        self.assertEqual(s['p99_upper_ns'], 8191)    # The 99th of 100 is 5000, in [4096, 8192).
        self.assertIsNone(s['p999_upper_ns'])        # 100 samples cannot show a p99.9.
        few = summarize_stages(raw([0, 3]))['stages']['flush']
        self.assertEqual((few['p50_upper_ns'], few['p99_upper_ns']), (0, None))

    def test_sync_is_reported_only_when_it_happened(self):
        self.assertIsNone(summarize_stages(raw(sync_ns=0))['sync_ns'])
        self.assertEqual(summarize_stages(raw(synced=True, sync_ns=0))['sync_ns'], 0)
        self.assertEqual(summarize_stages(raw(synced=True, sync_ns=1234))['sync_ns'], 1234)

    def test_configuration(self):
        self.assertIs(CaptureConfig().stage_timing, True)
        for bad in (0, 1, 'yes', None):
            with self.assertRaises(ValueError):
                CaptureConfig(stage_timing=bad)


class StageContract:
    """Mixed into one TestCase per engine."""
    def create(self, path, config):
        raise NotImplementedError

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.count = 0

    def make(self, **config):
        self.count += 1
        handle = self.create(Path(self.directory.name) / str(self.count), CaptureConfig(**config))
        self.addCleanup(lambda: handle.stop(timeout=10, cancel=True))
        return handle

    def offer(self, handle, index):
        return handle._offer_sample(_snapshot_from_row(row(index), 'software_fixture', 3), 'software_fixture', 3)

    def capture(self, records, pause=0, **config):
        handle = self.make(**config)
        for i in range(records):
            self.assertTrue(self.offer(handle, i))
            if pause:
                time.sleep(pause)
        status = handle.stop(timeout=30)
        self.assertTrue(status.complete, status)
        return status, handle.stage_timing()

    def test_every_written_record_is_timed_once_per_stage(self):
        status, t = self.capture(500, max_pending_records=4096)
        self.assertTrue(t['enabled'])
        self.assertEqual(t['dropped'], 0)
        self.assertGreater(t['clock_resolution_ns'], 0)
        self.assertIsNone(t['sync_ns'])  # No fsync: durability was not measured.
        for name in STAGE_NAMES:
            stage = t['stages'][name]
            self.assertEqual(stage['count'], status.written, name)
            self.assertEqual(sum(stage['buckets']), stage['count'], name)
            self.assertIsNotNone(stage['p99_upper_ns'], name)
            self.assertLessEqual(stage['p50_upper_ns'], stage['p99_upper_ns'])
            self.assertLessEqual(stage['p99_upper_ns'], 2 * stage['max_ns'] + 1)  # Bound of max's bucket.
        # A record is taken before it is written, and written before it is flushed.
        q, w, f = (t['stages'][name] for name in STAGE_NAMES)
        self.assertLessEqual(q['mean_ns'], w['mean_ns'])
        self.assertLessEqual(w['mean_ns'], f['mean_ns'])
        self.assertLessEqual(q['max_ns'], w['max_ns'])
        self.assertLessEqual(w['max_ns'], f['max_ns'])

    def test_a_held_record_shows_its_wait(self):
        # Batching holds a lone record for the 40 ms budget; the stage must show it. The first
        # sample may join the lifecycle record's batch, which a policy change takes at once.
        status, t = self.capture(2, pause=.1, wake_policy='batch', wake_batch_records=1000, wake_budget_s=.04,
                                 flush_interval_s=.05)
        self.assertGreaterEqual(t['stages']['queue_wait']['max_ns'], 30_000_000)
        self.assertLess(t['stages']['queue_wait']['max_ns'], 5_000_000_000)

    def test_flush_waits_for_the_flush_interval(self):
        # One record per 30 ms with a 200 ms flush interval: most records wait for a timed flush.
        status, t = self.capture(8, pause=.03, flush_interval_s=.2, flush_records=1000)
        flush, write = t['stages']['flush'], t['stages']['write']
        self.assertEqual(flush['count'], status.written)
        self.assertGreater(flush['max_ns'], 50_000_000)
        self.assertLess(write['max_ns'], flush['max_ns'])

    def test_without_timing_nothing_is_reported(self):
        status, t = self.capture(50, stage_timing=False)
        self.assertFalse(t['enabled'])
        for stage in t['stages'].values():
            self.assertEqual(stage['count'], 0)
            self.assertIsNone(stage['max_ns'])
            self.assertIsNone(stage['p50_upper_ns'])

    def test_sync_is_timed_when_requested(self):
        status, t = self.capture(10, fsync=True)
        self.assertTrue(status.synced)
        self.assertIsNotNone(t['sync_ns'])
        self.assertGreaterEqual(t['sync_ns'], 0)

    def test_records_beyond_the_flush_capacity_are_counted_as_dropped(self):
        # One flush for everything: records past the capacity have no kept flush time.
        records = STAGE_FLUSH_CAPACITY + 200
        status, t = self.capture(records, max_pending_records=65536, max_pending_bytes=1 << 28,
                                 flush_records=65536, flush_interval_s=60)
        self.assertEqual(t['stages']['write']['count'], status.written)
        self.assertEqual(t['stages']['flush']['count'] + t['dropped'], status.written)
        self.assertGreaterEqual(t['dropped'], status.written - STAGE_FLUSH_CAPACITY)


class PythonStageTests(StageContract, unittest.TestCase):
    def create(self, path, config):
        return CaptureHandle(path, session_id=SID, generation=3, config=config)


class NativeStageTests(StageContract, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.library = fixture.library()

    def create(self, path, config):
        return native.NativeCaptureHandle(self.library, path, session_id=SID, generation=3, config=config)

    def test_the_c_interface_checks_its_arguments(self):
        handle = self.make()
        engine, library = handle._engine, handle._library
        stats = native._StageStats()
        self.assertEqual(library.stage_stats(engine, ctypes.byref(stats), ctypes.sizeof(stats)), 0)
        self.assertEqual(library.stage_stats(engine, ctypes.byref(stats), ctypes.sizeof(stats) - 8), 22)
        self.assertEqual(library.stage_stats(None, ctypes.byref(stats), ctypes.sizeof(stats)), 22)
        self.assertEqual(library.set_timing(None, 1), 22)
        self.assertEqual(ctypes.sizeof(stats), 8 * (5 + 3 * (3 + STAGE_BUCKETS)))

    def test_turning_timing_off_discards_what_was_measured(self):
        handle = self.make()
        for i in range(20):
            self.offer(handle, i)
        deadline = time.monotonic() + 5
        while handle.stage_timing()['stages']['write']['count'] == 0 and time.monotonic() < deadline:
            time.sleep(.001)
        self.assertGreater(handle.stage_timing()['stages']['write']['count'], 0)
        self.assertEqual(handle._library.set_timing(handle._engine, 0), 0)
        for i in range(20, 40):
            self.offer(handle, i)
        handle.stop(timeout=10)
        t = handle.stage_timing()
        self.assertFalse(t['enabled'])
        self.assertEqual([t['stages'][name]['count'] for name in STAGE_NAMES], [0, 0, 0])


class EngineAgreementTests(unittest.TestCase):
    def test_both_engines_time_the_same_records(self):
        library = fixture.library()
        counts = {}
        with tempfile.TemporaryDirectory() as folder:
            for name, create in (('python', lambda p, c: CaptureHandle(p, session_id=SID, generation=3, config=c)),
                                 ('native', lambda p, c: native.NativeCaptureHandle(library, p, session_id=SID,
                                                                                    generation=3, config=c))):
                handle = create(Path(folder) / name, CaptureConfig(max_pending_records=4096, fsync=True))
                for i in range(300):
                    handle._offer_sample(_snapshot_from_row(row(i), 'software_fixture', 3), 'software_fixture', 3)
                status = handle.stop(timeout=30)
                t = handle.stage_timing()
                counts[name] = (status.written, [t['stages'][s]['count'] for s in STAGE_NAMES], t['dropped'],
                                t['sync_ns'] is not None, sorted(t))
        self.assertEqual(counts['python'], counts['native'])


if __name__ == '__main__':
    unittest.main()
