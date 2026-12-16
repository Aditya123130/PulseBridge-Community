"""One behavior suite applied to every capture engine.

PB_ENGINE_LIBS lists native libraries separated by ':'. The existing
CaptureHandle runs the same suite, so it defines the expected behavior.
"""
import errno
import json
import os
from pathlib import Path
import resource
import signal
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT), str(Path(__file__).resolve().parents[1])]

from hypothesis import given, settings, strategies as st  # noqa: E402
import pi.capture as capture  # noqa: E402
from pi.capture import CaptureHandle, _snapshot_from_row  # noqa: E402
from pi.capture_format import CaptureReader, encode_line, ZERO_HASH  # noqa: E402
from pi.capture_models import CaptureConfig  # noqa: E402
import native_engine  # noqa: E402
from python_engine import OptimizedCaptureHandle  # noqa: E402

SID = '12345678-1234-5678-1234-567812345678'
LIBRARIES = [native_engine.Library(p) for p in os.environ.get('PB_ENGINE_LIBS', '').split(':') if p]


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
    """Mixed into one TestCase per engine."""
    wake = {}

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
        handle = self.create(self.path, session_id=SID, generation=3, config=CaptureConfig(**config), **options)
        self.addCleanup(lambda: handle.stop(timeout=10, cancel=True))
        return handle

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
        for attempt in range(10):
            handle = self.make(max_pending_records=65536)
            admitted, stop = [0] * 4, threading.Event()

            def produce(slot):
                i = 0
                while not stop.is_set() and self.offer(handle, row(i)):
                    admitted[slot] += 1
                    i += 1

            def observe():
                while not stop.is_set():
                    self.coherent(handle.status())
            threads = [threading.Thread(target=produce, args=(n,)) for n in range(4)] + [threading.Thread(target=observe)]
            for t in threads:
                t.start()
            time.sleep(.02)
            s = handle.stop(timeout=20, cancel=attempt % 2 == 1)
            stop.set()
            for t in threads:
                t.join(10)
                self.assertFalse(t.is_alive())
            self.coherent(s)
            self.assertEqual(s.admitted, sum(admitted) + 1)
            self.assertEqual(s.complete, attempt % 2 == 0)
            self.check_file(self.path)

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

    # --- real operating-system faults ---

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
        handle = self.make(_fd=write)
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
        read, write = os.pipe()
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
        self.coherent(handle.wait(timeout=10))


class PythonFaults:
    def create(self, path, *, _fd=None, **options):
        if _fd is None:
            return self.engine(path, **self.wake, **options)
        with patch.object(capture, '_open_output', lambda _: os.fdopen(_fd, 'wb')):
            return self.engine(path, **self.wake, **options)


class ExistingPythonTests(PythonFaults, EngineContract, unittest.TestCase):
    engine = CaptureHandle


class OptimizedPythonTests(PythonFaults, EngineContract, unittest.TestCase):
    engine = OptimizedCaptureHandle

    def test_encoding_allocation_failure_keeps_counts_balanced(self):
        handle = self.make()
        with patch.object(handle, '_encode', side_effect=MemoryError):
            self.assertFalse(self.offer(handle, row()))
        s = handle.wait(timeout=10)
        self.coherent(s)
        self.assertEqual((s.rejected, s.primary_error), (1, 'byte_limit'))


class BatchedPythonTests(OptimizedPythonTests):
    wake = {'wake_records': 16}


class NativeContract(EngineContract):
    library = None

    def create(self, path, **options):
        return native_engine.NativeCaptureHandle(self.library, path, **self.wake, **options)

    def test_start_rejects_bad_descriptor_and_returns_ownership(self):
        read, write = os.pipe()
        os.close(write)
        with self.assertRaises(OSError) as caught:
            native_engine.NativeCaptureHandle(self.library, '/unused', session_id=SID, generation=1, _fd=-1)
        self.assertNotEqual(caught.exception.errno, 0)
        os.close(read)

    def test_destroy_refuses_live_writer(self):
        handle = self.make()
        self.assertEqual(self.library.destroy(handle._engine), errno.EBUSY)
        self.assertTrue(handle.stop(timeout=10).complete)

    def test_native_counters(self):
        handle = self.make()
        for i in range(300):
            self.offer(handle, row(i))
        self.assertTrue(handle.stop(timeout=10).complete)
        c = handle.counters()
        self.assertEqual(c['bytes_written'], self.path.stat().st_size)
        self.assertGreater(c['flushes'], 0)
        self.assertGreater(c['os_writes'], 0)


for _library in LIBRARIES:
    _name = 'Native_' + _library.name
    globals()[_name] = type(_name, (NativeContract, unittest.TestCase), {'library': _library})
    globals()[_name + '_batched'] = type(_name + '_batched', (NativeContract, unittest.TestCase),
                                         {'library': _library, 'wake': {'wake_records': 16}})


class SessionTests(unittest.TestCase):
    """Each candidate replaces the engine under the real client and simulator."""

    def test_client_records_through_each_engine(self):
        from pi import Client, ClientConfig
        engines = [CaptureHandle, OptimizedCaptureHandle] + [
            lambda *a, _l=library, **k: native_engine.NativeCaptureHandle(_l, *a, **k) for library in LIBRARIES]
        for number, engine in enumerate(engines):
            with self.subTest(engine=number), tempfile.TemporaryDirectory() as d, \
                    patch.object(capture, 'CaptureHandle', engine):
                client = Client(ClientConfig(backend='simulator', profile='fast', rate=0, warmup_rate=0, boot_wait=0))
                try:
                    client.open()
                    handle = client.start_capture(Path(d) / 'capture')
                    read = [client.read_sample(5).index for _ in range(200)]
                    s = handle.stop(timeout=10)
                finally:
                    client.close()
                self.assertTrue(s.complete, s)
                # Samples buffered before the capture began are outside it; from
                # its first sample to the last one read, nothing may be missing.
                stored = [r['payload']['index'] for line in (Path(d) / 'capture').read_bytes().splitlines()
                          if (r := json.loads(line)['data'])['kind'] == 'sample']
                self.assertEqual(stored, list(range(stored[0], stored[0] + len(stored))))
                self.assertLess(stored[0], read[-1])
                self.assertGreaterEqual(stored[-1], read[-1])
                self.assertEqual(CaptureReader(Path(d) / 'capture').verify().records, s.written)
                self.assertEqual(client.status.state, 'closed')


if __name__ == '__main__':
    unittest.main()
