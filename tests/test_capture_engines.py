"""One behavior contract applied to the Python and the native capture engine.

The Python engine is the reference: it runs the same tests, so a difference
between the engines cannot hide behind an engine-specific expectation.
"""
from contextlib import redirect_stderr, redirect_stdout
import ctypes
import dataclasses
from decimal import Decimal
import gc
import io
import json
import os
from pathlib import Path
import platform
import random
import re
import resource
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest.mock import patch

from hypothesis import given, settings, strategies as st

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'tests')]

import capture_native_fixture as fixture  # noqa: E402
import pi  # noqa: E402
from pi import CaptureConfig, CaptureError, CaptureReader, Client, ClientConfig  # noqa: E402
from pi import _capture_native as native, capture  # noqa: E402
from pi.capture import CaptureHandle, _snapshot_from_row  # noqa: E402
from pi.capture_models import ENGINE_WAKE_DEFAULTS, WAKE_POLICIES  # noqa: E402
from pi.capture_selection import open_capture  # noqa: E402
from pi.capture_format import ZERO_HASH, encode_line, recover_capture  # noqa: E402
from pi.session import SampleBuffer  # noqa: E402

SID = '12345678-1234-5678-1234-567812345678'


def row(index=0, **changes):
    value = dict(index=index, request_id=index & 0xffffffff, sequence=index & 0xffffffff, boot_id='boot-1',
                 symbol='IDLE', movement_pct=1.25, source='calibrated', latency_us=123.456,
                 request_started_ns=10 + index, received_ns=20 + index, classified_ns=30 + index, nonce=7)
    value.update(changes)
    return value


def expected(value, kind):
    p = {k: value[k] for k in ('index', 'request_id', 'sequence', 'boot_id', 'symbol', 'source',
                               'request_started_ns', 'received_ns', 'classified_ns', 'nonce')}
    return dict(p, source_kind=kind, movement_micro_pct=round(value['movement_pct'] * 1_000_000),
                latency_ns=round(value['latency_us'] * 1000))


class EngineContract:
    """Mixed into one TestCase per engine and writer wake policy."""
    # Wake policy for every handle that make() builds: empty keeps the engine's default
    # (batch of 16; Python 10 ms, native 2 ms; owner decision of 2026-12-24).
    WAKE: dict = {}

    def create(self, path, **options):
        raise NotImplementedError

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.count = 0

    def make(self, _fd=None, **config):
        self.count += 1
        self.path = Path(self.directory.name) / str(self.count)
        options = {} if _fd is None else {'_fd': _fd}
        if self.WAKE and 'wake_policy' not in config:
            # A held record waits at most one budget, which may not exceed the flush interval.
            interval = config.get('flush_interval_s', CaptureConfig().flush_interval_s)
            config = {**self.WAKE, 'wake_budget_s': min(self.WAKE['wake_budget_s'], interval), **config}
        handle = self.create(self.path, session_id=SID, generation=3, config=CaptureConfig(**config), **options)
        self.addCleanup(lambda: handle.stop(timeout=10, cancel=True))
        return handle

    def test_the_configured_wake_policy_is_in_force(self):
        handle = self.make()
        counters = handle.wake_counters()
        self.assertEqual(counters['policy'], self.WAKE.get('wake_policy', ENGINE_WAKE_DEFAULTS[handle.engine][0]))
        if self.WAKE:
            # immediate and adaptive start at one record per wake; batch takes the configured size.
            self.assertEqual(counters['target_batch'], 1 if self.WAKE['wake_policy'] != 'batch'
                             else self.WAKE['wake_batch_records'])

    def offer(self, handle, value, kind='software_fixture'):
        snapshot = _snapshot_from_row(value, kind, 3)
        return handle._offer_sample(snapshot if snapshot is not None else value, kind, 3)

    def coherent(self, s):
        self.assertEqual(s.offered, s.admitted + s.rejected)
        self.assertEqual(s.admitted, s.written + s.failed + s.discarded + s.pending)

    def check_file(self, path, values=None, kind='software_fixture'):
        """Byte-exact check against the format's own reference encoder."""
        previous, records = ZERO_HASH, []
        for line in path.read_bytes().splitlines(keepends=True):
            body = json.loads(line)['data']
            reference, previous = encode_line(body, previous)
            self.assertEqual(line, reference)
            records.append(body)
        if values is not None:
            samples = [r for r in records if r['kind'] == 'sample']
            self.assertEqual([r['payload'] for r in samples], [expected(v, kind) for v in values])
            self.assertEqual([r['seq'] for r in samples], list(range(2, len(values) + 2)))
        return records

    def test_complete_capture_is_canonical_and_verifies(self):
        handle = self.make(fsync=True)
        values = [row(i) for i in range(500)]
        for value in values:
            self.assertTrue(self.offer(handle, value))
        s = handle.stop(timeout=10)
        self.coherent(s)
        self.assertEqual((s.state, s.complete, s.synced, s.writer_alive), ('complete', True, True, False))
        self.assertEqual((s.written, s.pending, s.pending_bytes), (501, 0, 0))
        records = self.check_file(self.path, values)
        self.assertEqual([r['kind'] for r in (records[0], records[1], records[-1])], ['header', 'lifecycle', 'footer'])
        summary = CaptureReader(self.path).verify()
        self.assertEqual((summary.records, summary.complete), (501, True))
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)

    def test_extreme_values_and_text(self):
        handle = self.make()
        big = (1 << 64) - 1
        texts = ['', '"\\/\b\f\n\r\t\x00\x1f\x7f', 'é߿ࠀ퟿￿', '\U00010000\U0010ffff😀', 'x' * 4096]
        values = [row(big, boot_id=t, symbol=t, source=t[::-1], request_started_ns=big, received_ns=big,
                      classified_ns=big, request_id=(1 << 32) - 1, sequence=(1 << 32) - 1, nonce=(1 << 32) - 1,
                      movement_pct=-1e9) for t in texts]
        for value in values:
            self.assertTrue(self.offer(handle, value, 'physical_usb'))
        self.assertTrue(handle.stop(timeout=10).complete)
        self.check_file(self.path, values, 'physical_usb')
        self.assertTrue(CaptureReader(self.path).verify().complete)

    def test_random_records_round_trip(self):
        text = st.text(st.characters(exclude_categories=['Cs']), max_size=40)
        u32, u64 = st.integers(0, (1 << 32) - 1), st.integers(0, (1 << 64) - 1)

        @settings(max_examples=60, deadline=None, derandomize=True)
        @given(st.lists(st.tuples(text, text, text, u32, u32, u32, st.lists(u64, min_size=3, max_size=3),
                                  st.floats(-1e6, 1e6), st.floats(0, 1e9)), max_size=12),
               st.sampled_from(['physical_usb', 'software_fixture', 'custom']))
        def check(items, kind):
            values = []
            for i, (boot, symbol, source, a, b, c, times, movement, latency) in enumerate(items):
                started, received, classified = sorted(times)
                values.append(row(i, boot_id=boot, symbol=symbol, source=source, request_id=a, sequence=b, nonce=c,
                                  request_started_ns=started, received_ns=received, classified_ns=classified,
                                  movement_pct=movement, latency_us=latency))
            handle = self.make()
            for value in values:
                self.assertTrue(self.offer(handle, value, kind))
            self.assertTrue(handle.stop(timeout=10).complete)
            self.check_file(self.path, values, kind)
        check()

    def test_invalid_records_fail_capture_visibly(self):
        for changes in (dict(nonce=1 << 32), dict(index=-1), dict(index=1 << 64), dict(received_ns=1),
                        dict(boot_id='x' * 4097), dict(symbol='\ud800'), dict(latency_us=float('nan')),
                        dict(source=None)):
            with self.subTest(changes=changes):
                handle = self.make()
                self.assertTrue(self.offer(handle, row()))
                self.assertFalse(self.offer(handle, row(**{'index': 1, **changes})))
                self.assertFalse(self.offer(handle, row(2)))
                s = handle.wait(timeout=10)
                self.coherent(s)
                self.assertEqual((s.offered, s.rejected, s.primary_error, s.complete), (3, 1, 'invalid_record', False))
                self.assertFalse(self.check_file(self.path)[-1]['complete'])

    def test_stale_generation_and_closed_offers_stay_outside_population(self):
        handle = self.make()
        self.assertFalse(handle._offer_sample(_snapshot_from_row(row(), 'custom', 2), 'custom', 2))
        s = handle.stop(timeout=10)
        self.assertFalse(self.offer(handle, row()))
        self.assertEqual((s.offered, s.complete), (1, True))
        self.assertEqual(handle.status(), s)
        self.assertEqual(handle.stop(timeout=0, cancel=True).complete, True)

    def test_limits(self):
        for config, code in ((dict(max_pending_bytes=1), 'byte_limit'), (dict(max_record_bytes=256), 'record_limit'),
                             (dict(max_duration_s=.001), 'duration_limit')):
            with self.subTest(code=code):
                s = self.make(**config).wait(timeout=10)
                self.coherent(s)
                self.assertEqual((s.primary_error, s.pending, s.complete), (code, 0, False))

    def test_file_budget_is_never_exceeded(self):
        handle = self.make(max_file_bytes=32768 + 65536)
        i = 0
        while self.offer(handle, row(i)):
            i += 1
            # Records still queued when the limit fails the capture are discarded, which would
            # keep an overrun out of the file. Each record reaches the writer first.
            deadline = time.monotonic() + 5
            while handle.status().written < i and time.monotonic() < deadline:
                time.sleep(.0005)
        s = handle.wait(timeout=10)
        self.coherent(s)
        self.assertEqual(s.primary_error, 'file_limit')
        self.assertLessEqual(self.path.stat().st_size, 32768 + 65536)
        self.check_file(self.path)

    def test_idle_duration_limit_is_prompt(self):
        handle = self.make(max_duration_s=.2)
        started = time.monotonic()
        self.assertEqual(handle.wait(timeout=10).primary_error, 'duration_limit')
        self.assertLess(time.monotonic() - started, 2)

    def test_sparse_records_reach_the_file_without_stop(self):
        handle = self.make(flush_interval_s=.05)
        self.assertTrue(self.offer(handle, row()))
        deadline = time.monotonic() + 5
        while self.path.read_bytes().count(b'\n') < 3 and time.monotonic() < deadline:
            time.sleep(.005)
        self.assertEqual(self.path.read_bytes().count(b'\n'), 3)
        self.assertEqual(handle.status().state, 'recording')

    def test_flush_deadline_covers_queue_time(self):
        handle = self.make(flush_interval_s=.2)
        time.sleep(.3)
        delays = []
        for i in range(5):
            started, before = time.monotonic(), self.path.stat().st_size
            self.assertTrue(self.offer(handle, row(i)))
            while self.path.stat().st_size == before and time.monotonic() - started < 5:
                time.sleep(.002)
            delays.append(time.monotonic() - started)
        # Generous to scheduling, yet below the 0.3 s of hold plus a full interval.
        self.assertLess(sorted(delays)[2], .27)

    def test_a_batch_taken_after_the_flush_deadline_is_flushed_whole(self):
        """V8.5 A4-F8: the flush must not stop at the first record and restart the interval."""
        interval, records = 1.0, 8
        handle = self.make(**dict(dict(flush_interval_s=interval), wake_policy='batch', wake_batch_records=records,
                                  wake_budget_s=interval))
        lines = lambda: self.path.read_bytes().count(b'\n')  # noqa: E731
        deadline = time.monotonic() + 10
        while lines() < 2 and time.monotonic() < deadline:
            time.sleep(.01)
        time.sleep(interval * 1.1)  # The next record's flush is already due.
        for i in range(records):
            self.assertTrue(self.offer(handle, row(i)))
        started = time.monotonic()
        while lines() < records + 2 and time.monotonic() - started < 5:
            time.sleep(.005)
        self.assertLess(time.monotonic() - started, interval / 2)
        self.assertTrue(handle.stop(timeout=10).complete)

    def test_every_small_queue_limit_makes_progress(self):
        for limit in (1, 2, 3, 4, 8):
            with self.subTest(limit=limit):
                handle = self.make(max_pending_records=limit, flush_interval_s=.02)
                for i in range(20):
                    deadline = time.monotonic() + 5
                    while handle.status().pending and time.monotonic() < deadline:
                        time.sleep(.001)
                    self.assertTrue(self.offer(handle, row(i)), handle.status())
                s = handle.stop(timeout=10)
                self.assertTrue(s.complete)
                self.assertLessEqual(s.high_water_records, limit)

    def test_cancel_accounts_for_every_record(self):
        for _ in range(20):
            handle = self.make()
            admitted = sum(self.offer(handle, row(i)) for i in range(200))
            s = handle.stop(timeout=10, cancel=True)
            self.coherent(s)
            self.assertEqual((admitted, s.admitted, s.pending, s.complete), (200, 201, 0, False))
            records = self.check_file(self.path)
            self.assertEqual(records[-1]['cancelled'], True)
            self.assertEqual(len(records) - 2, s.written)

    def test_concurrent_producers_status_and_stop(self):
        # Four producers offer at most 12,000 records of about 530 bytes, below the 8 MiB limit even
        # if the writer never runs before stop() does. Without the bound, a starved writer and a late
        # stop() end the capture with byte_limit, as specified (V85-D21; next test).
        for attempt in range(10):
            handle = self.make(max_pending_records=65536)
            admitted, stop = [0] * 4, threading.Event()

            def produce(slot):
                i = 0
                while i < 3000 and not stop.is_set() and self.offer(handle, row(i)):
                    admitted[slot] += 1
                    i += 1

            def observe():
                while not stop.is_set():
                    self.coherent(handle.status())
            threads = [threading.Thread(target=produce, args=(n,)) for n in range(4)] + [threading.Thread(target=observe)]
            for t in threads:
                t.start()
            time.sleep(.02)
            s = handle.stop(timeout=90, cancel=attempt % 2 == 1)
            stop.set()
            for t in threads:
                t.join(10)
                self.assertFalse(t.is_alive())
            self.coherent(s)
            self.assertEqual(s.admitted, sum(admitted) + 1)
            self.assertEqual(s.complete, attempt % 2 == 0, s)  # The status names the cause.
            self.check_file(self.path)

    def test_concurrent_producers_past_the_byte_limit_end_the_capture(self):
        # A full pipe holds the writer until every producer has stopped, so the limit is reached
        # on any machine. Without it a writer that keeps up never lets the queue fill
        # (hosted runs 51048466106 and 52097015303).
        read, write, junk = self.full_pipe()
        handle = self.make(_fd=write, max_pending_records=65536, max_pending_bytes=4096)
        admitted, rejected, deadline = [0] * 4, [0] * 4, time.monotonic() + 20

        def produce(slot):
            while time.monotonic() < deadline:
                if not self.offer(handle, row(admitted[slot])):
                    rejected[slot] += 1
                    return
                admitted[slot] += 1
        threads = [threading.Thread(target=produce, args=(i,)) for i in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(30)
            self.assertFalse(t.is_alive())
        held = handle.status()
        self.assertEqual((held.primary_error, rejected), ('byte_limit', [1] * 4), held)
        with open(read, 'rb') as file:
            data = file.read(junk)
            s = handle.wait(timeout=10)
            data += file.read()
        self.path.write_bytes(data[junk:])
        self.coherent(s)
        self.assertEqual((s.primary_error, s.complete, s.pending), ('byte_limit', False, 0), s)
        self.assertEqual(s.admitted, sum(admitted) + 1)
        self.assertEqual((s.failed, s.written + s.discarded), (0, s.admitted), s)
        self.assertGreaterEqual(s.rejected, 1)
        self.assertLessEqual(s.high_water_bytes, 4096)
        self.assertEqual(len([r for r in self.check_file(self.path) if r['kind'] != 'footer']) - 1, s.written)

    def test_concurrent_waiters_all_return(self):
        handle = self.make()
        results = []
        threads = [threading.Thread(target=lambda: results.append(handle.wait(timeout=10))) for _ in range(8)]
        for t in threads:
            t.start()
        handle.stop(timeout=10)
        for t in threads:
            t.join(10)
        self.assertEqual(len(results), 8)
        self.assertTrue(all(r.complete for r in results))

    def test_existing_destination_is_preserved(self):
        target = Path(self.directory.name) / '1'
        target.write_text('preserved')
        with self.assertRaises(FileExistsError):
            self.make()
        self.assertEqual(target.read_text(), 'preserved')

    def test_no_thread_or_descriptor_is_left(self):
        def threads():
            return len(os.listdir('/proc/self/task'))
        self.make().stop(timeout=10)
        time.sleep(.05)
        before, files = threads(), len(os.listdir('/proc/self/fd'))
        for i in range(50):
            handle = self.make()
            self.offer(handle, row(i))
            self.assertFalse(handle.stop(timeout=10, cancel=bool(i % 2)).writer_alive)
        deadline = time.monotonic() + 2
        while threads() > before and time.monotonic() < deadline:
            time.sleep(.001)  # A joined thread can briefly stay in the kernel's count.
        self.assertEqual(threads(), before)
        self.assertEqual(len(os.listdir('/proc/self/fd')), files)

    def test_unflushed_data_reaches_the_file_in_8_kib_steps(self):
        handle = self.make(flush_records=1000, flush_interval_s=60)
        for i in range(100):
            self.offer(handle, row(i))
        deadline = time.monotonic() + 10
        while handle.status().written < 100 and time.monotonic() < deadline:
            time.sleep(.001)
        visible = self.path.stat().st_size
        handle.stop(timeout=10)
        self.assertGreater(visible, 0)
        self.assertLess(self.path.stat().st_size - visible, 2 * 8192)

    # --- real operating-system faults ---

    def test_a_directory_without_permission_starts_nothing(self):
        if os.geteuid() == 0:
            self.skipTest('root ignores the permissions of a directory')
        closed = Path(self.directory.name) / 'closed'
        closed.mkdir()
        closed.chmod(0o500)
        before = len(os.listdir('/proc/self/fd'))
        try:
            with self.assertRaises(PermissionError):
                self.create(closed / 'capture', session_id=SID, generation=3, config=CaptureConfig())
        finally:
            closed.chmod(0o700)
        self.assertEqual((list(closed.iterdir()), len(os.listdir('/proc/self/fd'))), ([], before))

    def test_full_device(self):
        handle = self.make(_fd=os.open('/dev/full', os.O_WRONLY))
        for i in range(200):
            self.offer(handle, row(i))
        s = handle.stop(timeout=10)
        self.coherent(s)
        self.assertFalse(s.complete)
        self.assertIn(s.primary_error, ('write_failed', 'flush_failed'))
        self.assertEqual((s.cleanup_error, s.pending, s.writer_alive), ('close_failed', 0, False))

    def test_broken_pipe_and_slow_reader(self):
        previous = signal.signal(signal.SIGPIPE, signal.SIG_IGN)
        self.addCleanup(signal.signal, signal.SIGPIPE, previous)
        read, write = os.pipe()
        # Only a full buffer reaches the pipe. A timed flush could meet the closed pipe
        # first on a slow machine, which is also correct but reported as flush_failed.
        handle = self.make(_fd=write, flush_records=65536, flush_interval_s=60)
        for i in range(1000):
            self.offer(handle, row(i))
        s = handle.stop(timeout=.05)  # Nobody reads, so the writer is blocked in write().
        self.assertTrue(s.writer_alive)
        self.assertEqual((s.state, s.shutdown_error), ('stopping', 'drain_timeout'))
        os.close(read)
        s = handle.wait(timeout=10)
        self.coherent(s)
        self.assertFalse(s.writer_alive)
        self.assertEqual((s.primary_error, s.shutdown_error), ('write_failed', 'drain_timeout'))

    def test_partial_file_then_size_limit(self):
        previous = signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
        self.addCleanup(signal.signal, signal.SIGXFSZ, previous)
        limits = resource.getrlimit(resource.RLIMIT_FSIZE)
        self.addCleanup(resource.setrlimit, resource.RLIMIT_FSIZE, limits)
        handle = self.make()
        resource.setrlimit(resource.RLIMIT_FSIZE, (20000, limits[1]))
        for i in range(300):
            self.offer(handle, row(i))
        s = handle.stop(timeout=10)
        resource.setrlimit(resource.RLIMIT_FSIZE, limits)
        self.coherent(s)
        self.assertFalse(s.complete)
        self.assertIn(s.primary_error, ('write_failed', 'flush_failed'))
        self.assertEqual(self.path.stat().st_size, 20000)
        whole = self.path.read_bytes().rpartition(b'\n')[0] + b'\n'
        self.path.write_bytes(whole)
        self.check_file(self.path)  # Every full line before the fault is intact.

    def test_sync_failure_on_pipe(self):
        read, write = os.pipe()
        self.addCleanup(os.close, read)
        s = self.make(_fd=write, fsync=True).stop(timeout=10)
        self.assertEqual((s.primary_error, s.synced, s.complete), ('sync_failed', False, False))

    def test_stalled_writer_hits_queue_limit_without_blocking_acquisition(self):
        # A full pipe: without it the limit can come from speed alone, and the
        # broken pipe below would find nothing left to write.
        read, write, _ = self.full_pipe()
        handle = self.make(_fd=write, max_pending_records=4)
        started = time.monotonic()
        for i in range(100000):
            if not self.offer(handle, row(i)):
                break
            if i > 200 and handle.status().pending < 4:
                time.sleep(.0005)
        self.assertEqual(handle.status().primary_error, 'queue_limit')
        self.assertLessEqual(handle.status().high_water_records, 4)
        self.assertLess(time.monotonic() - started, 20)
        os.close(read)
        s = handle.wait(timeout=10)
        self.coherent(s)
        self.assertEqual(s.primary_error, 'queue_limit')  # The broken pipe came second.

    def test_exact_lifecycle_boundaries(self):
        """Nothing before start or after stop is recorded, and every count says so."""
        handle = self.make()
        values = [row(i) for i in range(3)]
        for value in values:
            self.assertTrue(self.offer(handle, value))
        s = handle.stop(timeout=10)
        self.assertFalse(self.offer(handle, row(3)))
        self.assertEqual(handle.stop(timeout=0, cancel=True), s)  # A finished result never changes.
        records = self.check_file(self.path, values)
        self.assertEqual([r['kind'] for r in records], ['header', 'lifecycle', 'sample', 'sample', 'sample', 'footer'])
        footer = records[-1]
        for name in ('offered', 'admitted', 'written'):
            self.assertEqual((name, footer[name], getattr(s, name)), (name, 4, 4))
        for name in ('rejected', 'failed', 'discarded', 'pending'):
            self.assertEqual((name, footer[name]), (name, 0))
        logical = [r['logical_ns'] for r in records[1:-1]]
        self.assertEqual(logical, sorted(logical))

    def test_session_boundaries_are_exact(self):
        """Every sample published while capturing is stored once, and no other.

        The log is written under the buffer lock that also publishes and attaches, so
        the expected population is exact, unlike a check of first-to-last continuity.
        """
        for attempt in range(8):
            with self.subTest(attempt=attempt):
                buffer, log, done = SampleBuffer(8, 3), [], threading.Event()
                handle = self.make(max_pending_records=65536)
                offer = handle._offer_sample

                def logged(value, kind, generation):
                    log[-1][1] = offer(value, kind, generation)
                handle._offer_sample = logged
                state = types.SimpleNamespace(add=lambda value, _: log.append([value['index'], None]))

                def publish():
                    for i in range(1 << 32):
                        if done.is_set():
                            return
                        buffer.publish(state, row(i), None, 'software_fixture')

                def wait(extra):
                    target, deadline = len(log) + extra, time.monotonic() + 20
                    while len(log) < target and time.monotonic() < deadline:
                        time.sleep(0)
                thread = threading.Thread(target=publish)
                thread.start()
                try:
                    wait(50)
                    with buffer._condition:  # As Client.start_capture does.
                        first = len(log)
                        buffer._capture = handle
                    wait(201)  # One more than checked below, because the last entry may still be in progress.
                    before = len(log) - 1
                    s = handle.stop(timeout=20)
                    with buffer._condition:
                        after = len(log)
                    wait(50)
                finally:
                    done.set()
                    thread.join(20)
                self.assertFalse(thread.is_alive())
                self.assertTrue(s.complete, s)
                outcomes = [outcome for _, outcome in log]
                last = first + outcomes.count(True)
                self.assertEqual(outcomes, [None] * first + [True] * (last - first) + [False] * (len(log) - last))
                self.assertTrue(first + 200 <= before <= last <= after < len(log), (first, before, last, after))
                self.assertEqual((s.offered, s.admitted, s.written), (last - first + 1,) * 3)
                self.check_file(self.path, [row(i) for i in range(first, last)])

    def full_pipe(self):
        """A pipe with no room left, so the writer's first write blocks until someone reads."""
        read, write = os.pipe()
        os.set_blocking(write, False)
        junk = 0
        with self.assertRaises(BlockingIOError):
            while True:
                junk += os.write(write, b'x' * 4096)
        os.set_blocking(write, True)
        return read, write, junk

    def test_cancel_after_the_footer_keeps_a_complete_capture(self):
        read, write, junk = self.full_pipe()
        # Less than one buffer, so the first write is the flush after the footer, and it blocks.
        handle = self.make(_fd=write, flush_records=65536, flush_interval_s=60)
        self.assertTrue(self.offer(handle, row()))
        handle._request_stop(False)
        self.writer_blocked_in_write()  # Only the footer's flush writes, so the footer is decided.
        handle._request_stop(True)
        self.assertEqual(handle.status().state, 'stopping')
        with open(read, 'rb') as file:
            data = file.read(junk)
            s = handle.stop(timeout=10)
            data += file.read()
        footer = json.loads(data[junk:].splitlines()[-1])['data']
        self.assertEqual((footer['complete'], footer['cancelled'], footer['discarded']), (True, False, 0))
        self.assertEqual((s.state, s.complete, s.written), ('complete', True, 2))

    def writer_blocked_in_write(self):
        """Returns once the writer thread is inside write(), so a test reaches the state it names.

        Every capture here buffers less than 8 KiB before the write it waits for, so that
        write is the first one, and the test fails rather than pass without reaching it.
        """
        number = {'x86_64': 1, 'amd64': 1, 'aarch64': 64, 'arm64': 64}.get(platform.machine().lower())
        path = Path(f'/proc/self/task/{self.writer_task()}/syscall')
        if number is None:
            self.skipTest('the write system call number is unknown on this machine')
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            try:
                fields = path.read_text().split()
            except PermissionError:
                self.skipTest('this kernel does not show a thread\'s current system call')
            if fields and fields[0] == str(number):
                return
            time.sleep(.001)
        self.fail('the writer never blocked in write()')

    def drain(self, read, junk, handle):
        """Reads the pipe while the writer finishes, then returns the capture's own records."""
        with open(read, 'rb') as file:
            data = file.read(junk)
            s = handle.wait(timeout=10)
            data += file.read()
        return s, [json.loads(line)['data'] for line in data[junk:].splitlines()]

    def test_late_cancel_after_a_timed_out_stop_changes_nothing(self):
        """D-11: once the footer is decided, a cancel discards nothing and relabels nothing."""
        read, write, junk = self.full_pipe()
        handle = self.make(_fd=write, flush_records=65536, flush_interval_s=60)
        self.assertTrue(self.offer(handle, row()))
        handle._request_stop(False)
        self.writer_blocked_in_write()  # Only the footer's flush writes, so the footer is decided.
        first = handle.stop(timeout=.01)
        self.assertEqual((first.state, first.shutdown_error), ('stopping', 'cleanup_timeout'))
        self.assertEqual(handle.stop(timeout=.01, cancel=True).state, 'stopping')
        s, records = self.drain(read, junk, handle)
        footer = records[-1]
        self.assertEqual((footer['complete'], footer['cancelled'], footer['discarded']), (True, False, 0))
        self.assertEqual((s.state, s.complete, s.written, s.discarded, s.primary_error, s.shutdown_error),
                         ('incomplete', False, 2, 0, None, 'cleanup_timeout'))
        handle._request_stop(True)  # After the writer ended: also nothing.
        self.assertEqual([handle.status() for _ in range(3)], [s] * 3)

    def test_cancel_after_a_timed_out_stop_still_discards(self):
        """A timed-out stop decides nothing: a cancel before the footer still takes effect."""
        read, write, junk = self.full_pipe()
        handle = self.make(_fd=write, flush_records=1)
        self.writer_blocked_in_write()  # Flushing the lifecycle record, long before the footer.
        for i in range(5):
            self.assertTrue(self.offer(handle, row(i)))
        first = handle.stop(timeout=.01)
        self.assertEqual((first.state, first.shutdown_error, first.pending), ('stopping', 'drain_timeout', 5))
        handle.stop(timeout=.01, cancel=True)
        s, records = self.drain(read, junk, handle)
        self.coherent(s)
        self.assertEqual((records[-1]['cancelled'], records[-1]['complete'], records[-1]['discarded']), (True, False, 5))
        self.assertEqual((s.state, s.complete, s.written, s.discarded, s.pending), ('cancelled', False, 1, 5, 0))
        self.assertEqual([r['kind'] for r in records], ['header', 'lifecycle', 'footer'])

    def test_cancel_with_nothing_left_to_discard_is_still_a_cancel(self):
        """A cancel before the footer is decided counts even when every record was already written."""
        read, write, junk = self.full_pipe()
        handle = self.make(_fd=write, flush_records=1)
        self.writer_blocked_in_write()  # Flushing the only record; the queue is empty.
        handle._request_stop(True)
        s, records = self.drain(read, junk, handle)
        self.assertEqual((records[-1]['cancelled'], records[-1]['complete'], records[-1]['discarded']), (True, False, 0))
        self.assertEqual((s.state, s.complete, s.written, s.discarded), ('cancelled', False, 1, 0))

    def test_failure_after_the_footer_is_still_reported(self):
        """Ignoring a late cancel never hides a later error: the capture still fails."""
        previous = signal.signal(signal.SIGPIPE, signal.SIG_IGN)
        self.addCleanup(signal.signal, signal.SIGPIPE, previous)
        read, write, _ = self.full_pipe()
        handle = self.make(_fd=write, flush_records=65536, flush_interval_s=60)
        self.assertTrue(self.offer(handle, row()))
        handle._request_stop(False)
        self.writer_blocked_in_write()
        handle._request_stop(True)
        os.close(read)  # The blocked flush of the footer now fails.
        s = handle.wait(timeout=10)
        self.coherent(s)
        self.assertEqual((s.state, s.complete, s.discarded, s.primary_error), ('failed', False, 0, 'flush_failed'))

    def test_random_lifecycles(self):
        """Random operations against the documented state machine; a seed reproduces each one."""
        allowed = {'recording': {'recording', 'stopping', 'complete', 'cancelled', 'failed', 'incomplete'},
                   'stopping': {'stopping', 'complete', 'cancelled', 'failed', 'incomplete'}}
        for seed in range(60):
            with self.subTest(seed=seed):
                choose = random.Random(seed)
                handle = self.make(max_pending_records=choose.choice((1, 2, 64, 1024)),
                                   flush_records=choose.choice((1, 7, 64)), flush_interval_s=choose.choice((.001, .05)),
                                   fsync=choose.random() < .2)
                state, accepted, closed, cancelled, late, values = 'recording', 1, False, False, False, []
                for _ in range(choose.randrange(1, 120)):
                    action = choose.choices(('offer', 'invalid', 'stale', 'status', 'poll', 'wait', 'stop', 'cancel'),
                                            (80, .5, 2, 5, 3, .5, .7, .4))[0]
                    if action == 'offer':
                        value = row(len(values), symbol=choose.choice(('IDLE', 'é"\\', '')))
                        if self.offer(handle, value):
                            self.assertFalse(closed)
                            accepted += 1
                            values.append(value)
                        closed = handle.status().state != 'recording'
                    elif action == 'invalid':
                        self.assertFalse(self.offer(handle, row(nonce=-1)))
                        closed = True
                    elif action == 'stale':
                        before = handle.status().offered
                        self.assertFalse(handle._offer_sample(row(), 'custom', 4))
                        self.assertEqual(handle.status().offered, before)
                    elif action == 'poll':
                        handle._poll(choose.choice((0, .0005)))
                    elif action == 'wait':
                        late = handle.wait(timeout=0).shutdown_error is not None
                    elif action in ('stop', 'cancel'):
                        cancel = action == 'cancel'
                        cancelled = cancelled or (cancel and handle.status().writer_alive)
                        handle._request_stop(cancel)
                        closed = True
                    s = handle.status()
                    self.coherent(s)
                    self.assertIn(s.state, allowed.get(state, {state}))  # Final states never change.
                    self.assertEqual(s.admitted, accepted)
                    state = s.state
                s = handle.stop(timeout=20)
                self.coherent(s)
                self.assertFalse(s.writer_alive)
                self.assertEqual(s.pending, 0)
                self.assertEqual(handle.stop(timeout=0, cancel=True), s)
                records = self.check_file(self.path)
                samples = [r['payload'] for r in records if r['kind'] == 'sample']
                self.assertEqual(samples, [expected(v, 'software_fixture') for v in values[:len(samples)]])
                self.assertEqual(len(records) - 2, s.written)
                self.assertEqual(s.complete, s.state == 'complete')
                if s.primary_error is None and not cancelled:
                    self.assertEqual(len(samples), len(values))
                    self.assertEqual(s.complete, not late)

    def test_killed_process_leaves_a_recoverable_prefix(self):
        code = """if True:
            import sys
            sys.path[:0] = sys.argv[1:3]
            import test_capture_engines as module
            from pi import CaptureConfig
            case = getattr(module, sys.argv[3])
            if hasattr(case, 'setUpClass'):
                case.setUpClass()
            handle = case('run').create(sys.argv[4], session_id=module.SID, generation=3,
                                        config=CaptureConfig(max_pending_records=65536, flush_interval_s=.001))
            for i in range(1 << 40):
                if not handle._offer_sample(module.row(i), 'custom', 3):
                    raise SystemExit(str(handle.status()))
                while handle.status().pending > 100:
                    pass
        """
        path = Path(self.directory.name) / 'killed'
        with subprocess.Popen([sys.executable, '-c', code, str(ROOT), str(ROOT / 'tests'), type(self).__name__,
                               str(path)]) as process:
            try:
                deadline = time.monotonic() + 60
                while (not path.exists() or path.stat().st_size < 200_000) and time.monotonic() < deadline:
                    self.assertIsNone(process.poll())
                    time.sleep(.005)
            finally:
                process.kill()
        self.assertEqual(process.returncode, -signal.SIGKILL)
        with self.assertRaises(CaptureError):
            CaptureReader(path).verify()  # Never mistaken for a finished capture.
        target = path.with_name('recovered')
        recovered = recover_capture(path, target)
        self.assertGreater(recovered.last_sequence, 200)
        records = [json.loads(line)['data'] for line in target.read_bytes().splitlines()]
        self.assertEqual([r['payload']['index'] for r in records if r['kind'] == 'sample'],
                         list(range(recovered.last_sequence - 1)))

    def test_rows_without_a_snapshot_follow_the_same_checks(self):
        for changes, accepted in ((dict(movement_pct=Decimal('1.25')), True), (dict(latency_us=True), True),
                                  (dict(nonce=True), False), (dict(symbol=b'IDLE'), False),
                                  (dict(movement_pct='x'), False), (dict(movement_pct=float('inf')), False)):
            with self.subTest(changes=changes):
                handle = self.make()
                value = row(**changes)
                self.assertIsNone(_snapshot_from_row(value, 'custom', 3))
                self.assertEqual(handle._offer_sample(value, 'custom', 3), accepted)
                self.assertEqual(handle.stop(timeout=10).primary_error, None if accepted else 'invalid_record')
                self.check_file(self.path, [value] if accepted else None, 'custom')
        self.assertFalse(self.make()._offer_sample(row(), 'unknown', 3))
        self.assertFalse(self.make()._offer_sample({}, 'custom', 3))

    def test_header_larger_than_a_record_fails_visibly(self):
        s = self.make(max_record_bytes=256).wait(timeout=10)
        self.assertEqual((s.state, s.complete), ('failed', False))

    def test_arguments_are_checked_before_a_file_exists(self):
        path = Path(self.directory.name) / 'never'
        good = dict(session_id=SID, generation=1, config=None)
        for changes, error in ((dict(config={}), TypeError), (dict(config=CaptureConfig(max_file_bytes=1)), ValueError),
                               (dict(generation=0), ValueError), (dict(generation=True), ValueError),
                               (dict(generation=1 << 64), ValueError), (dict(session_id=SID[:-1]), ValueError),
                               (dict(session_id='{' + SID + '}'), ValueError)):
            with self.subTest(changes=changes), self.assertRaises(error):
                self.create(path, **{**good, **changes})
        self.assertFalse(path.exists())

    def test_wait_and_stop_arguments(self):
        handle = self.make()
        for timeout in (-1, float('nan'), True, '1'):
            with self.assertRaises(ValueError):
                handle.wait(timeout=timeout)
        with self.assertRaises(ValueError):
            handle.stop(cancel=1)
        self.assertTrue(handle._poll(0).writer_alive)
        self.assertIsNone(handle.status().shutdown_error)
        handle._request_stop()
        self.assertTrue(handle.wait().complete)

    def test_flush_interval_runs_from_the_previous_flush(self):
        """A record after a pause is saved at once, not an interval later."""
        handle = self.make(flush_interval_s=1, flush_records=65536)
        time.sleep(2.2)  # The start record is flushed after 1 s; then nothing for 1.2 s.
        started, before = time.monotonic(), self.path.stat().st_size
        self.assertTrue(self.offer(handle, row()))
        while self.path.stat().st_size == before and time.monotonic() - started < 5:
            time.sleep(.005)
        self.assertLess(time.monotonic() - started, .7)

    def test_truncation_and_corruption_are_detected(self):
        handle = self.make()
        for i in range(20):
            self.offer(handle, row(i))
        handle.stop(timeout=10)
        data = self.path.read_bytes()
        self.assertEqual(recover_capture(self.path).last_sequence, 21)
        for name, changed, last in (('flip', data.replace(b'"nonce":7', b'"nonce":8', 1), 1),
                                    ('cut', b''.join(data.splitlines(True)[:-2]) + data.splitlines(True)[-2][:-40], 20),
                                    ('footer', data[:-40], 21)):
            with self.subTest(name=name):
                target = self.path.with_name(name)
                target.write_bytes(changed)
                with self.assertRaises(CaptureError):
                    CaptureReader(target).verify()
                self.assertEqual(recover_capture(target).last_sequence, last)


class PythonEngineTests(EngineContract, unittest.TestCase):
    def create(self, path, *, _fd=None, **options):
        if _fd is None:
            self.latest = CaptureHandle(path, **options)
        else:
            with patch.object(capture, '_open_output', lambda _: os.fdopen(_fd, 'wb', capture._BUFFER_BYTES)):
                self.latest = CaptureHandle(path, **options)
        return self.latest

    def writer_task(self):
        return self.latest._thread.native_id

    def test_a_flush_deadline_at_any_position_of_a_batch_flushes_the_batch(self):
        """V8.5 A4-F8 with a controlled clock: it passes the deadline while one chosen record is written."""
        records, interval = 6, 30
        for position in range(records):
            with self.subTest(position=position):
                skew = [0]
                clock = types.SimpleNamespace(monotonic=lambda: time.monotonic() + skew[0],
                                              monotonic_ns=lambda: time.monotonic_ns() + skew[0] * 10**9,
                                              get_clock_info=time.get_clock_info)
                path = Path(self.directory.name) / f'deadline-{position}'
                with patch.object(capture, 'time', clock):
                    handle = self.create(path, session_id=SID, generation=3, config=CaptureConfig(
                        flush_interval_s=interval, wake_policy='batch', wake_batch_records=records,
                        wake_budget_s=interval).for_engine('python'))
                    line, seen = handle._line, []

                    def late(body):
                        if body['kind'] == 'sample':
                            if len(seen) == position:
                                skew[0] += interval + 1
                            seen.append(body['seq'])
                        return line(body)
                    handle._line = late
                    for i in range(records):
                        self.assertTrue(self.offer(handle, row(i)))
                    deadline = time.monotonic() + 5
                    while path.read_bytes().count(b'\n') < records + 2 and time.monotonic() < deadline:
                        time.sleep(.005)
                    visible = path.read_bytes().count(b'\n')
                    self.assertTrue(handle.stop(timeout=10).complete)
                self.assertEqual(visible, records + 2)
                self.assertEqual(seen, list(range(2, records + 2)))


    def test_a_finished_writer_is_not_timed_out(self):
        """A deadline that ends while the finished writer is still returning is no timeout."""
        handle = self.make()
        handle._request_stop(False)
        handle._thread.join(10)

        class Returning:
            """The writer's thread just after its last step: alive until joined without a deadline."""
            alive = True

            def is_alive(self):
                return self.alive

            def join(self, timeout=None):
                self.alive = self.alive and timeout is not None
        handle._thread = Returning()
        s = handle.wait(timeout=0)
        self.assertEqual((s.state, s.complete, s.shutdown_error), ('complete', True, None))


class NativeEngineTests(EngineContract, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.library = fixture.library()

    def create(self, path, **options):
        self.writers_before = self.writers()
        return native.NativeCaptureHandle(self.library, path, **options)

    @staticmethod
    def writers():
        found = set()
        for task in Path('/proc/self/task').iterdir():
            try:
                if (task / 'comm').read_text().strip() == 'pb-capture':
                    found.add(task.name)
            except OSError:
                pass  # The thread ended meanwhile.
        return found

    def writer_task(self):
        """The writer of the latest capture: the one engine thread that did not exist before it."""
        deadline = time.monotonic() + 10
        while not (new := self.writers() - self.writers_before) and time.monotonic() < deadline:
            time.sleep(.001)  # The writer names itself once it runs.
        self.assertEqual(len(new), 1, new)
        return new.pop()

    def test_direct_stale_generation_is_refused(self):
        handle = self.make()
        self.assertEqual(self.library.offer(handle._engine, 4, None), 0)
        self.assertEqual(handle.stop(timeout=10).offered, 1)

    def test_start_failure_leaves_no_file_or_descriptor(self):
        before = len(os.listdir('/proc/self/fd'))
        with patch.object(self.library, 'start', lambda *_: 11), self.assertRaises(OSError) as caught:
            self.make()
        self.assertEqual(caught.exception.errno, 11)
        self.assertFalse(self.path.exists())
        self.assertEqual(len(os.listdir('/proc/self/fd')), before)
        with self.assertRaises(OSError):
            self.make(_fd=os.open('/dev/null', os.O_RDONLY))  # Not writable.
        self.assertEqual(len(os.listdir('/proc/self/fd')), before)

    def test_interrupt_after_native_start_stops_the_engine(self):
        """Ctrl-C between the native start and Python's return must not close the
        engine's descriptor or leave its writer running."""
        start = self.library.start

        def interrupted(*arguments):
            self.assertEqual(start(*arguments), 0)
            raise KeyboardInterrupt
        before = len(os.listdir('/proc/self/fd'))
        with patch.object(self.library, 'start', interrupted), patch('os.close', wraps=os.close) as close, \
                self.assertRaises(KeyboardInterrupt):
            self.make()
        close.assert_not_called()
        self.assertFalse(self.path.exists())
        self.assertEqual(len(os.listdir('/proc/self/fd')), before)
        self.assertTrue(writer_task_gone(), thread_names())

    def test_destroy_refuses_a_running_writer(self):
        handle = self.make()
        self.assertEqual(self.library.destroy(handle._engine), 16)
        self.assertTrue(handle.stop(timeout=10).complete)

    def test_dropped_handle_finishes_and_releases_everything(self):
        files, path = len(os.listdir('/proc/self/fd')), Path(self.directory.name) / 'dropped'
        handle = native.NativeCaptureHandle(self.library, path, session_id=SID, generation=3)
        self.assertTrue(self.offer(handle, row()))
        del handle
        gc.collect()
        self.assertEqual(len(os.listdir('/proc/self/fd')), files)
        self.assertTrue(writer_task_gone(), thread_names())
        self.assertTrue(CaptureReader(path).verify().complete)

    def test_forked_child_leaves_the_engine_alone(self):
        code = """if True:
            import os, sys
            from pathlib import Path
            sys.path[:0] = sys.argv[1:3]
            from pi import _capture_native as native
            from test_capture_engines import SID, row
            handle = native.NativeCaptureHandle(native.load(sys.argv[3]), sys.argv[4], session_id=SID, generation=3)
            child = os.fork()
            if child == 0:
                handle.__del__()
                os._exit(0)
            assert os.waitpid(child, 0)[1] == 0
            assert handle._offer_sample(row(), 'custom', 3)
            assert handle.stop(timeout=10).complete
        """
        path = Path(self.directory.name) / 'forked'
        result = subprocess.run([sys.executable, '-W', 'ignore', '-c', code, str(ROOT), str(ROOT / 'tests'),
                                 str(fixture.library_path()), str(path)], capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(CaptureReader(path).verify().records, 2)

    def test_allocation_failure_ends_the_capture_not_acquisition(self):
        handle = self.make()
        original = handle._offer_values

        def failing(values, generation):
            if values is not None:
                raise MemoryError
            return original(values, generation)
        with patch.object(handle, '_offer_values', failing):
            self.assertFalse(self.offer(handle, row()))
        s = handle.wait(timeout=10)
        self.coherent(s)
        self.assertEqual((s.primary_error, s.rejected), ('invalid_record', 1))

    def test_counters_and_first_system_error(self):
        handle = self.make()
        for i in range(300):
            self.offer(handle, row(i))
        self.assertTrue(handle.stop(timeout=10).complete)
        counters = handle.native_counters()
        self.assertEqual((counters['bytes_written'], counters['os_error']), (self.path.stat().st_size, 0))
        self.assertGreater(counters['flushes'], 0)
        handle = self.make(_fd=os.open('/dev/full', os.O_WRONLY))
        handle.stop(timeout=10)
        self.assertEqual(handle.native_counters()['os_error'], 28)

    def test_both_engines_write_the_same_bytes(self):
        """Only the capture identity and the admission times may differ."""
        values = [row(i, symbol='é"\\\n' * (i % 5), movement_pct=-i / 7) for i in range(50)]
        handles = [native.NativeCaptureHandle(self.library, Path(self.directory.name) / 'native', session_id=SID,
                                              generation=3),
                   CaptureHandle(Path(self.directory.name) / 'python', session_id=SID, generation=3)]
        files = []
        for handle in handles:
            for value in values:
                self.assertTrue(self.offer(handle, value))
            self.assertTrue(handle.stop(timeout=10).complete)
            self.check_file(handle.path, values)
            previous, lines = ZERO_HASH, []
            for line in handle.path.read_bytes().splitlines():
                body = json.loads(line)['data']
                body['capture_id'] = SID
                if 'logical_ns' in body:
                    body['logical_ns'] = 0
                line, previous = encode_line(body, previous)
                lines.append(line)
            files.append(lines)
        self.assertEqual(*files)


BATCH = dict(wake_policy='batch', wake_batch_records=16, wake_budget_s=.002)
BATCH_64 = dict(wake_policy='batch', wake_batch_records=64, wake_budget_s=.01)
IMMEDIATE = dict(wake_policy='immediate', wake_batch_records=16, wake_budget_s=.002)
ADAPTIVE = dict(wake_policy='adaptive', wake_batch_records=64, wake_budget_s=.002)
COLOCATED = dict(wake_policy='colocated', wake_batch_records=16, wake_budget_s=.002)


class PythonImmediateEngineTests(PythonEngineTests):
    """The Python engine's V8.4 behaviour, now opt-in."""
    WAKE = IMMEDIATE


class PythonBatchEngineTests(PythonEngineTests):
    """The whole engine contract again with records held for a batch (V8.5 M08)."""
    WAKE = BATCH


class PythonBatch64EngineTests(PythonEngineTests):
    """The Python default before the owner decision of 2026-12-24, still supported."""
    WAKE = BATCH_64


class PythonAdaptiveEngineTests(PythonEngineTests):
    WAKE = ADAPTIVE


class NativeImmediateEngineTests(NativeEngineTests):
    """The native default before the owner decision of 2026-12-24, still supported."""
    WAKE = IMMEDIATE


class NativeBatchEngineTests(NativeEngineTests):
    WAKE = BATCH


class NativeBatch64EngineTests(NativeEngineTests):
    WAKE = BATCH_64


class NativeAdaptiveEngineTests(NativeEngineTests):
    WAKE = ADAPTIVE


class NativeColocatedEngineTests(NativeEngineTests):
    """The whole engine contract under the opt-in co-located policy, selected through CaptureConfig (V8.5 A4)."""
    WAKE = COLOCATED


class InterfaceTests(unittest.TestCase):
    def test_header_is_plain_c_and_every_field_matches(self):
        """Equal struct sizes alone would not notice two swapped fields."""
        compiler = os.environ.get('CC', 'gcc')
        if not shutil.which(compiler):
            self.skipTest('Checking the C header needs a C compiler')
        structures = (('pb_config', native._Config), ('pb_sample', native._Sample), ('pb_status', native._Status),
                      ('pb_wake_config', native._WakeConfig), ('pb_wake_stats', native._WakeStats))
        source = '#include <stdio.h>\n#include "pb_capture.h"\nint main(void) {\n' + ''.join(
            f'printf("{name} {field} %zu %zu\\n", offsetof({name}, {field}), sizeof((({name} *)0)->{field}));\n'
            for name, structure in structures for field, _ in structure._fields_) + 'return 0;\n}\n'
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run([compiler, '-std=c11', '-Wall', '-Wextra', '-Wpedantic', '-Werror', f'-I{ROOT / "native"}',
                            '-x', 'c', '-', '-o', f'{tmp}/layout'], input=source, text=True, check=True)
            actual = subprocess.run([f'{tmp}/layout'], capture_output=True, text=True, check=True).stdout
        wanted = ''.join(f'{name} {field} {getattr(structure, field).offset} {getattr(structure, field).size}\n'
                         for name, structure in structures for field, _ in structure._fields_)
        self.assertEqual(actual, wanted)

    def test_error_codes_match_the_header(self):
        header = (ROOT / 'native/pb_capture.h').read_text()
        codes = dict(re.findall(r'PB_([A-Z_]+) = (\d+)', header))
        for number, name in enumerate(native._ERRORS):
            self.assertEqual(codes['OK' if name is None else name.upper()], str(number))
        for name, number in native._SOURCES.items():
            self.assertEqual(codes['SOURCE_' + name.upper()], str(number))
        for number, name in enumerate(WAKE_POLICIES):
            # V8.5 A4: CaptureConfig's 'colocated' is PB_WAKE_IMMEDIATE_COLOCATED.
            self.assertEqual(codes.pop('WAKE_' + ('IMMEDIATE_COLOCATED' if name == 'colocated' else name.upper())),
                             str(number))
        # V8.5 A5: the flags of pb_progress, which the adapter names too.
        self.assertEqual(codes.pop('PROGRESS_TIMING'), '1')  # The adapter has stage_timing()['enabled'].
        for flag in ('OLDEST', 'DURABLE', 'PRESSURE', 'WRITER_ALIVE'):
            self.assertEqual(codes.pop('PROGRESS_' + flag), str(getattr(native, '_' + flag)))
        self.assertEqual(len(codes), len(native._ERRORS) + len(native._SOURCES))


class DifferentialTests(unittest.TestCase):
    """Random captures through both engines. PB_TEST_DIFFERENTIAL=first:count selects seeds."""
    def capture(self, engine, path, seed):
        choose = random.Random(seed)
        config = CaptureConfig(max_pending_records=choose.choice((4096, 65536)), flush_records=choose.choice((1, 3, 64)),
                               flush_interval_s=choose.choice((.0005, .05, 5)), fsync=choose.random() < .1,
                               max_record_bytes=choose.choice((2048, 65536)))
        wake = random.Random(seed ^ 0x85).choice((None, ('batch', 4), ('batch', 64), ('adaptive', 64)))
        if wake:
            config = dataclasses.replace(config, wake_policy=wake[0], wake_batch_records=wake[1],
                                         wake_budget_s=min(.002, config.flush_interval_s))
        handle = engine(path, session_id=SID, generation=1 << choose.randrange(64), config=config)
        outcomes = []
        alphabet = 'aZ09 "\\/\b\f\n\r\t\0\x1f\x7f\x80é\u2028\ud7ff\ue000\uffff\U0001f600\U0010ffff\ud800'
        for i in range(choose.randrange(1, 150)):
            if choose.random() < .02:
                time.sleep(choose.random() * .002)
            text = [''.join(choose.choices(alphabet[:-1], k=choose.choice((0, 1, 5, 60)))) for _ in range(3)]
            times = sorted(choose.randrange(1 << choose.choice((8, 40, 64))) for _ in range(3))
            value = row(choose.randrange(1 << 64), request_id=choose.randrange(1 << 32),
                        sequence=choose.randrange(1 << 32), nonce=choose.randrange(1 << 32), boot_id=text[0],
                        symbol=text[1], source=text[2], movement_pct=choose.uniform(-9e11, 9e11),
                        latency_us=choose.uniform(0, 1e15), request_started_ns=times[0], received_ns=times[1],
                        classified_ns=times[2])
            if choose.random() < .004:  # At most one of these ends the capture.
                value.update(choose.choice((dict(nonce=1 << 32), dict(symbol=alphabet[-1]), dict(source='x' * 4097),
                                            dict(index=-1), dict(latency_us=-1.0), dict(received_ns=1 << 64),
                                            dict(symbol='x' * 2000), dict(movement_pct=float('nan')))))
            kind = choose.choice(('physical_usb', 'software_fixture', 'custom'))
            snapshot = _snapshot_from_row(value, kind, handle.generation)
            outcomes.append(handle._offer_sample(value if snapshot is None else snapshot, kind, handle.generation))
        s = handle.stop(timeout=20, cancel=choose.random() < .1)
        lines = []
        for line in path.read_bytes().splitlines():
            body = json.loads(line)['data']
            body.pop('capture_id')
            body.pop('logical_ns', None)
            lines.append(body)
        result = dict(outcomes=outcomes, primary=s.primary_error, shutdown=s.shutdown_error, cleanup=s.cleanup_error,
                      state=s.state, offered=s.offered, admitted=s.admitted, rejected=s.rejected, synced=s.synced,
                      accounted=s.written + s.discarded, recovered=recover_capture(path).reason)
        if s.complete:
            result.update(lines=lines, verified=CaptureReader(path).verify().complete)
        else:  # How far a failing or cancelled writer got is timing; the order is not.
            result.update(prefix=[line.get('payload') for line in lines[1:-1]])
        return result

    def test_engines_agree_on_random_captures(self):
        library = fixture.library()
        first, count = map(int, os.environ.get('PB_TEST_DIFFERENTIAL', '0:60').split(':'))
        states = set()
        for seed in range(first, first + count):
            with self.subTest(seed=seed), tempfile.TemporaryDirectory() as tmp:
                python = self.capture(CaptureHandle, Path(tmp, 'python'), seed)
                other = self.capture(lambda *a, **k: native.NativeCaptureHandle(library, *a, **k),
                                     Path(tmp, 'native'), seed)
                prefixes = [python.pop('prefix', []), other.pop('prefix', [])]
                shorter = min(map(len, prefixes))
                self.assertEqual(prefixes[0][:shorter], prefixes[1][:shorter])
                self.assertEqual(python, other)
                states.add(python['state'])
        if count >= 60:
            self.assertLessEqual({'complete', 'failed', 'cancelled'}, states)


def writer_task_gone(limit=2.0):
    """pthread_join returns once the kernel clears the thread id, a moment before
    the task leaves /proc/self/task. A writer still running never leaves it."""
    deadline = time.monotonic() + limit
    while 'pb-capture' in thread_names():
        if time.monotonic() > deadline:
            return False
        time.sleep(.005)
    return True


def thread_names():
    names = []
    for task in Path('/proc/self/task').iterdir():
        try:
            names.append((task / 'comm').read_text().strip())
        except OSError:
            pass  # It ended while being listed.
    return names


class SelectionTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        native.installed.cache_clear()
        self.addCleanup(native.installed.cache_clear)

    def packaged(self, path):
        native.installed.cache_clear()
        return patch.object(native, 'LIBRARY', Path(path))

    def open(self, name, engine='auto'):
        handle = open_capture(self.directory / name, session_id=SID, generation=1, engine=engine)
        self.addCleanup(lambda: handle.stop(timeout=10, cancel=True))
        return handle

    def test_native_is_preferred_when_usable(self):
        with self.packaged(fixture.library_path()):
            self.assertEqual(pi.capture_engines(), dict(python=True, native=True, auto='native',
                                                        native_unavailable=None, native_interface=2))
            for engine, chosen in (('auto', 'native'), ('native', 'native'), ('python', 'python')):
                handle = self.open(engine, engine)
                self.assertIsInstance(handle, CaptureHandle)
                self.assertEqual((handle.engine, handle.engine_fallback), (chosen, None))

    def test_every_unusable_library_falls_back_with_its_reason(self):
        broken = self.directory / 'broken.so'
        broken.write_bytes(fixture.library_path().read_bytes()[:5000])
        for path, reason in ((self.directory / 'missing.so', 'not_installed'), (broken, 'load_failed')):
            with self.subTest(reason=reason), self.packaged(path):
                handle = self.open(reason)
                self.assertEqual((handle.engine, handle.engine_fallback), ('python', reason))
                self.assertEqual(pi.capture_engines()['native_unavailable'], reason)
                with self.assertRaisesRegex(CaptureError, reason):  # One name per subtest (T-16).
                    self.open('explicit-' + reason, 'native')
                self.assertFalse((self.directory / ('explicit-' + reason)).exists())

    def test_incompatible_libraries_are_refused(self):
        other = self.directory / 'other.so'
        compiler = fixture.builder().compiler()
        subprocess.run([*compiler, '-shared', '-fPIC', '-x', 'c++', '-', '-o', str(other)], input='int unrelated;',
                       text=True, check=True)

        class Grown(ctypes.Structure):
            _fields_ = [('base', native._Status), ('more', ctypes.c_uint64)]
        library = fixture.library_path()
        for path, name, value, reason in ((other, 'ABI_VERSION', 2, 'incompatible'),
                                          (library, 'ABI_VERSION', 3, 'incompatible'),
                                          (library, '_Status', Grown, 'incompatible')):
            with self.subTest(path=path, name=name), self.packaged(path), patch.object(native, name, value):
                self.assertEqual(pi.capture_engines()['native_unavailable'], reason)
        with self.packaged(library), patch.object(native.sys, 'platform', 'win32'):
            self.assertEqual(pi.capture_engines()['native_unavailable'], 'unsupported_platform')

    def test_colocated_is_never_replaced_by_the_python_engine(self):
        """Without the native engine a co-located request fails visibly and creates no file."""
        config = CaptureConfig(wake_policy='colocated')
        with self.packaged(self.directory / 'missing.so'):
            for engine in ('auto', 'python'):
                with self.subTest(engine=engine), self.assertRaisesRegex(ValueError, 'native capture engine'):
                    open_capture(self.directory / engine, session_id=SID, generation=1, config=config, engine=engine)
                self.assertFalse((self.directory / engine).exists())
        with self.packaged(fixture.library_path()):
            handle = open_capture(self.directory / 'native', session_id=SID, generation=1, config=config)
            self.addCleanup(lambda: handle.stop(timeout=10, cancel=True))
            self.assertEqual((handle.engine, handle.wake_counters()['policy']), ('native', 'colocated'))

    def test_native_start_failure_is_reported_not_replaced(self):
        with self.packaged(fixture.library_path()):
            with patch.object(native.installed()[0], 'start', lambda *_: 11), self.assertRaises(OSError):
                self.open('failed')
        self.assertFalse((self.directory / 'failed').exists())

    def test_unknown_engine_is_refused(self):
        for engine in ('rust', None, 1, ['auto']):
            with self.assertRaises(ValueError):
                self.open('unknown', engine)
        self.assertFalse((self.directory / 'unknown').exists())

    def test_client_records_through_each_engine(self):
        with self.packaged(fixture.library_path()):
            for engine in ('python', 'native'):
                with self.subTest(engine=engine):
                    self.check_client(engine)

    def check_client(self, engine):
        path = self.directory / engine
        client = Client(ClientConfig(backend='simulator', profile='fast', rate=0, warmup_rate=0, boot_wait=0))
        try:
            client.open()
            client.read_sample(5)
            buffer, published = client._buffer, []
            publish = buffer.publish

            def logged(state, value, *rest, **named):
                with buffer._condition:  # start_capture attaches under this lock.
                    publish(state, value, *rest, **named)  # Assigns the index.
                    published.append((value['index'], buffer._capture is not None))
            buffer.publish = logged
            for _ in range(20):
                client.read_sample(5)
            handle = client.start_capture(path, engine=engine)
            self.assertEqual(handle.engine, engine)
            read = [client.read_sample(5).index for _ in range(200)]
            s = handle.stop(timeout=10)
            after = client.read_sample(5).index
            again = client.start_capture(path.with_suffix('.2'), engine=engine)
        finally:
            client.close()
        self.assertTrue(s.complete, s)
        self.assertFalse(again.status().writer_alive)  # close() cancelled it.
        stored = [r['payload']['index'] for line in path.read_bytes().splitlines()
                  if (r := json.loads(line)['data'])['kind'] == 'sample']
        attached = [index for index, capturing in published if capturing]
        self.assertFalse(published[0][1])
        self.assertEqual(stored, attached[:len(stored)])  # From the very first one, with none missing.
        self.assertGreater(len(attached), len(stored))  # And none after stop.
        self.assertGreaterEqual(stored[-1], read[-1])
        self.assertGreater(after, read[-1])  # Stopping a capture leaves acquisition running.
        self.assertEqual(CaptureReader(path).verify().records, s.written)

    def blocked_output(self):
        """An output that blocks the native writer until drain() copies it to a file."""
        read, write = os.pipe()
        os.set_blocking(write, False)
        filler = 0
        try:
            while True:
                filler += os.write(write, bytes(4096))
        except BlockingIOError:
            os.set_blocking(write, True)

        def drain(target):
            with os.fdopen(read, 'rb') as source, target.open('wb') as file:
                source.read(filler)
                file.write(source.read())
        return os.fdopen(write, 'wb'), drain

    def test_cli_waits_for_a_slow_native_writer(self):
        from pi.research_cli import main
        file, drain = self.blocked_output()
        target, out, error = self.directory / 'drained', io.StringIO(), io.StringIO()
        ended = threading.Event()

        def drain_once_reported():  # The output stays blocked until the CLI says so, on a slow machine too.
            deadline = time.monotonic() + 60
            while 'pending' not in error.getvalue() and not ended.is_set() and time.monotonic() < deadline:
                time.sleep(.02)
            ended.wait(1)  # A CLI that gives up soon after its message would leave an incomplete file.
            drain(target)
        slow = threading.Thread(target=drain_once_reported)
        with self.packaged(fixture.library_path()), patch.object(native, '_open_output', lambda _: file), \
                redirect_stdout(out), redirect_stderr(error):
            slow.start()
            try:
                code = main('capture', ['record', '--backend', 'simulator', '--profile', 'fast', '--boot-wait', '0',
                                        '--samples', '2', '--output', str(self.directory / 'x'), '--engine', 'native'])
            finally:
                ended.set()
                file.close()  # The adapter closes it; if the CLI failed first, the drain still ends.
        slow.join()
        data = json.loads(out.getvalue())['data']
        self.assertEqual((code, data['complete'], data['shutdown_error']), (0, True, None))
        self.assertIn('pending', error.getvalue())
        self.assertTrue(CaptureReader(target).verify().complete)

    def test_client_keeps_a_blocked_native_writer_until_it_ends(self):
        from pi.errors import InvalidStateError, ShutdownError
        file, drain = self.blocked_output()
        entered, release, errors = threading.Event(), threading.Event(), []

        def output(_):
            entered.set()
            self.assertTrue(release.wait(3))
            return file

        def start():
            try:
                client.start_capture(self.directory / 'x', engine='native')
            except Exception as error:
                errors.append(error)
        client = Client(ClientConfig(backend='simulator', profile='fast', boot_wait=0))
        client.open()
        with self.packaged(fixture.library_path()), patch.object(native, '_open_output', output):
            thread = threading.Thread(target=start)
            thread.start()
            try:
                self.assertTrue(entered.wait(2))
                with self.assertRaises(ShutdownError):
                    client.close(timeout=.01)
                release.set()
                thread.join(8)
                self.assertFalse(thread.is_alive())
                self.assertTrue(errors)
                self.assertIn('pb-capture', thread_names(), errors)
                with self.assertRaises(ShutdownError):
                    client.close(timeout=.01)
                with self.assertRaises(InvalidStateError):
                    client.open()
            finally:
                release.set()
                drained = threading.Thread(target=drain, args=(self.directory / 'drained',))
                drained.start()
                thread.join(8)
                client.close()
                drained.join(8)
        self.assertTrue(writer_task_gone(), thread_names())

    def test_replay_is_the_same_for_both_engines(self):
        from pi import ReplaySession, ReplaySource
        replays = []
        with self.packaged(fixture.library_path()):
            for engine in ('python', 'native'):
                handle = self.open(engine, engine)
                for i in range(40):
                    value = row(i)
                    self.assertTrue(handle._offer_sample(_snapshot_from_row(value, 'custom', 1), 'custom', 1))
                self.assertTrue(handle.stop(timeout=10).complete)
                runs = []
                for _ in range(2):
                    with ReplaySession(ReplaySource(handle.path)) as session:
                        events = []
                        session.start()
                        while (event := session.read(5)) is not None:
                            if event.record.kind == 'sample':
                                events.append(event.record.payload)
                    runs.append(events)
                self.assertEqual(*runs)
                replays.append(runs[0])
        self.assertEqual(len(replays[0]), 40)
        self.assertEqual(*replays)

    def test_cli_engine_option(self):
        from pi.research_cli import main

        def run(*arguments):
            out = io.StringIO()
            with redirect_stdout(out):
                code = main('capture', list(arguments))
            return code, json.loads(out.getvalue())
        record = ('record', '--backend', 'simulator', '--profile', 'fast', '--boot-wait', '0',
                  '--samples', '3', '--output')
        with self.packaged(self.directory / 'missing.so'):
            code, result = run('engines')
            self.assertEqual((code, result['data']['auto'], result['data']['native_unavailable']),
                             (0, 'python', 'not_installed'))
            code, result = run(*record, str(self.directory / 'a'), '--engine', 'native')
            self.assertEqual((code, result['error']['code']), (3, 'capture_engine_unavailable'))
            self.assertFalse((self.directory / 'a').exists())
            self.assertEqual(run(*record, str(self.directory / 'b'))[0], 0)
        with self.packaged(fixture.library_path()):
            self.assertEqual(run(*record, str(self.directory / 'c'), '--engine', 'native')[0], 0)
        self.assertNotEqual(run('verify', '--input', str(self.directory / 'c'), '--engine', 'native')[0], 0)


class NativeFaultTests(unittest.TestCase):
    def test_fault_injection_program(self):
        """The C++ check fails allocations and system calls at every point it can."""
        fixture.builder()
        with tempfile.TemporaryDirectory() as tmp:
            result = fixture.run_check(fixture.build_check(Path(tmp) / 'check'), Path(tmp) / 'files')
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            complete = sorted(Path(tmp, 'files').glob('complete-*'))
            self.assertGreater(len(complete), 40)
            for path in complete:
                self.assertTrue(CaptureReader(path).verify().complete, path)


class InterpreterExitTests(unittest.TestCase):
    def test_exit_with_a_running_native_capture(self):
        """Leaving Python without stop() neither hangs nor crashes, and keeps admitted records."""
        code = """if True:
            import sys
            sys.path[:0] = sys.argv[1:3]
            from pi import CaptureConfig, _capture_native as native
            from test_capture_engines import SID, row
            config = CaptureConfig(**eval(sys.argv[5]))
            handle = native.NativeCaptureHandle(native.load(sys.argv[3]), sys.argv[4], session_id=SID, generation=3,
                                                config=config)
            for i in range(400):
                assert handle._offer_sample(row(i), 'custom', 3)
            %s
        """
        # The held policy keeps every record queued for 30 s: exit must write them without waiting.
        held = dict(wake_policy='batch', wake_batch_records=1000, wake_budget_s=30, flush_interval_s=30)
        library = str(fixture.library_path())  # May compile it, which is not part of the time measured below.
        endings = (('', 0), ('raise SystemExit(7)', 7), ('1 / 0', 1), ('handle.cycle = handle', 0))
        for number, ((ending, status), config) in enumerate([(e, {}) for e in endings] + [(e, held) for e in endings]):
            with self.subTest(ending=ending, config=config), tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / str(number)
                started = time.monotonic()
                result = subprocess.run([sys.executable, '-c', code % ending, str(ROOT), str(ROOT / 'tests'),
                                         library, str(path), repr(config)],
                                        capture_output=True, text=True, timeout=60)
                self.assertEqual(result.returncode, status, result.stderr)
                self.assertLess(time.monotonic() - started, 15)
                self.assertEqual(recover_capture(path).last_sequence, 401)


if __name__ == '__main__':
    unittest.main()
