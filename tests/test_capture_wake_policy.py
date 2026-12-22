"""Writer wake policies (V8.5 M08) on both capture engines, against the real clock.

The policies may change only when the writer runs: every record must still be
written once, in order, with the same file bytes, accounting, flushing and
terminal behaviour as the immediate policy of V8.4.
"""
import ctypes
import json
from pathlib import Path
import random
import sys
import tempfile
import threading
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'tests')]

import capture_native_fixture as fixture  # noqa: E402
from pi import CaptureConfig, CaptureReader  # noqa: E402
from pi import _capture_native as native  # noqa: E402
from pi.capture import CaptureHandle, _snapshot_from_row  # noqa: E402
from pi.capture_format import ZERO_HASH, encode_line  # noqa: E402
from pi.capture_models import ENGINE_WAKE_DEFAULTS, WAKE_POLICIES  # noqa: E402

SID = '12345678-1234-5678-1234-567812345678'
POLICIES = dict(immediate={}, batch=dict(wake_policy='batch'), adaptive=dict(wake_policy='adaptive'))


def row(index):
    return dict(index=index, request_id=index & 0xffffffff, sequence=index & 0xffffffff, boot_id='boot-1',
                symbol='IDLE', movement_pct=1.25, source='calibrated', latency_us=123.456,
                request_started_ns=10 + index, received_ns=20 + index, classified_ns=30 + index, nonce=7)


class ConfigTests(unittest.TestCase):
    def test_defaults_are_per_engine(self):
        # Owner decision O2 (option B): the Python engine batches by default; the native
        # engine keeps the V8.4 behaviour. Unset fields resolve when a handle is created.
        config = CaptureConfig()
        self.assertEqual((config.wake_policy, config.wake_batch_records, config.wake_budget_s), (None, None, None))
        fields = lambda c: (c.wake_policy, c.wake_batch_records, c.wake_budget_s)  # noqa: E731
        self.assertEqual(fields(config.for_engine('native')), ('immediate', 16, .002))
        self.assertEqual(fields(config.for_engine('python')), ('batch', 64, .010))
        self.assertEqual(WAKE_POLICIES, ('immediate', 'batch', 'adaptive', 'colocated'))

    def test_colocated_is_an_explicit_native_only_policy(self):
        """V8.5 A4 (owner-approved): opt-in, value 3, never a default, refused by the Python engine."""
        self.assertEqual(WAKE_POLICIES.index('colocated'), 3)
        self.assertNotIn('colocated', [policy for policy, _, _ in ENGINE_WAKE_DEFAULTS.values()])
        config = CaptureConfig(wake_policy='colocated')
        self.assertEqual(config.for_engine('native').resolved_wake(), ('colocated', 16, .002))
        with self.assertRaisesRegex(ValueError, 'requires the native capture engine'):
            config.for_engine('python')
        # Like immediate, it takes every record at once, so a budget is unused and not checked.
        CaptureConfig(wake_policy='colocated', wake_budget_s=.1, flush_interval_s=.05)
        for bad in ('Colocated', 'immediate_colocated', 3):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                CaptureConfig(wake_policy=bad)
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(ValueError):
                CaptureHandle(Path(directory) / 'x', session_id=SID, generation=3, config=config)
            self.assertFalse((Path(directory) / 'x').exists())

    def test_an_unset_budget_never_exceeds_the_flush_interval(self):
        config = CaptureConfig(flush_interval_s=.001)
        self.assertEqual(config.for_engine('python').wake_budget_s, .001)
        self.assertEqual(config.for_engine('native').wake_budget_s, .001)

    def test_explicit_fields_are_kept_by_every_engine(self):
        config = CaptureConfig(wake_policy='adaptive', wake_batch_records=8, wake_budget_s=.003)
        for engine in ('python', 'native'):
            resolved = config.for_engine(engine)
            self.assertEqual((resolved.wake_policy, resolved.wake_batch_records, resolved.wake_budget_s),
                             ('adaptive', 8, .003))
        self.assertEqual(CaptureConfig(wake_policy='immediate').for_engine('python').wake_policy, 'immediate')

    def test_unresolved_wake_fields_are_refused(self):
        with self.assertRaisesRegex(ValueError, 'for_engine'):
            CaptureConfig().resolved_wake()
        self.assertEqual(CaptureConfig().for_engine('python').resolved_wake(), ENGINE_WAKE_DEFAULTS['python'])
        self.assertEqual(CaptureConfig().for_engine('native').resolved_wake(), ENGINE_WAKE_DEFAULTS['native'])

    def test_a_budget_the_python_default_would_use_is_refused_on_resolution(self):
        config = CaptureConfig(wake_budget_s=.1, flush_interval_s=.05)
        self.assertEqual(config.for_engine('native').wake_policy, 'immediate')
        with self.assertRaises(ValueError):
            config.for_engine('python')

    def test_invalid_values_are_refused(self):
        for bad in (dict(wake_policy='fast'), dict(wake_policy=1), dict(wake_batch_records=0),
                    dict(wake_batch_records=65537), dict(wake_batch_records=True), dict(wake_budget_s=0),
                    dict(wake_budget_s=float('nan')), dict(wake_budget_s=61),
                    dict(wake_policy='batch', wake_budget_s=.1, flush_interval_s=.05)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                CaptureConfig(**bad)

    def test_a_budget_above_the_flush_interval_is_allowed_only_when_unused(self):
        CaptureConfig(wake_budget_s=.1, flush_interval_s=.05)

    def test_benchmark_wake_options(self):
        import argparse
        import importlib.util
        for tool in ('hostpath_bench', 'capture_benchmark'):
            spec = importlib.util.spec_from_file_location(tool, ROOT / 'tools' / f'{tool}.py')
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            parse = getattr(module, 'parse_wake', None) or module.wake_config
            with self.subTest(tool=tool):
                good = parse('adaptive:64:2000')
                fields = good if isinstance(good, dict) else dict(
                    wake_policy=good.wake_policy, wake_batch_records=good.wake_batch_records,
                    wake_budget_s=good.wake_budget_s)
                self.assertEqual(fields, dict(wake_policy='adaptive', wake_batch_records=64, wake_budget_s=.002))
                for bad in ('fast', 'batch:0', 'batch:16:100000', 'batch:1:2:3'):
                    with self.assertRaises(argparse.ArgumentTypeError):
                        parse(bad)


# The lifecycle record queued at creation may be held for the whole budget, so a test
# that uses a 5 s budget waits for it with 5 s of scheduling margin on top (V85-D19:
# a 5 s wait raced the 5 s hold and lost on loaded hosted runners).
HELD_LIFECYCLE_WAIT_S = 10


class WakeContract:
    """Mixed into one TestCase per engine."""
    def create(self, path, config):
        raise NotImplementedError

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.count = 0

    def make(self, **config):
        self.count += 1
        self.path = Path(self.directory.name) / str(self.count)
        handle = self.create(self.path, CaptureConfig(**config))
        self.addCleanup(lambda: handle.stop(timeout=10, cancel=True))
        return handle

    def offer(self, handle, index):
        return handle._offer_sample(_snapshot_from_row(row(index), 'software_fixture', 3), 'software_fixture', 3)

    def coherent(self, s):
        self.assertEqual(s.offered, s.admitted + s.rejected)
        self.assertEqual(s.admitted, s.written + s.failed + s.discarded + s.pending)

    def sample_indexes(self, path):
        previous, indexes = ZERO_HASH, []
        for line in path.read_bytes().splitlines(keepends=True):
            body = json.loads(line)['data']
            reference, previous = encode_line(body, previous)
            self.assertEqual(line, reference)
            if body['kind'] == 'sample':
                indexes.append(body['payload']['index'])
        return indexes

    def wait_written(self, handle, written, timeout):
        deadline = time.monotonic() + timeout
        while handle.status().written < written and time.monotonic() < deadline:
            time.sleep(.0005)
        return handle.status().written

    # A full queue ends a capture (queue_limit). The Python writer shares the GIL
    # with an unpaced producer, so tests that offer without pacing use the
    # largest queue; overload itself is tested in test_capture_resource_faults.
    LARGE = dict(max_pending_records=65536, max_pending_bytes=1 << 28)

    def test_every_policy_writes_the_same_file(self):
        """Byte-identical after the per-capture identity and admission times are normalised."""
        files = []
        for name, options in POLICIES.items():
            handle = self.make(**options, **self.LARGE)
            for index in range(3000):
                self.assertTrue(self.offer(handle, index))
                if index % 500 == 0:
                    time.sleep(.003)  # Partial batches, timeouts and rate changes.
            s = handle.stop(timeout=10)
            self.coherent(s)
            self.assertEqual((s.complete, s.written, s.pending), (True, 3001, 0), name)
            self.assertEqual(self.sample_indexes(self.path), list(range(3000)), name)
            lines, previous = [], ZERO_HASH
            for line in self.path.read_bytes().splitlines():
                body = json.loads(line)['data']
                body['capture_id'] = SID
                body.pop('logical_ns', None)
                body.pop('time', None)
                lines.append(json.dumps(body, sort_keys=True))
            files.append(lines)
        self.assertEqual(files[0], files[1])
        self.assertEqual(files[0], files[2])

    def test_batch_wakes_the_writer_per_batch_not_per_record(self):
        handle = self.make(wake_policy='batch', wake_batch_records=64, wake_budget_s=.02, **self.LARGE)
        for index in range(4096):
            self.offer(handle, index)
        self.assertEqual(handle.stop(timeout=10).written, 4097)
        counters = handle.wake_counters()
        self.assertEqual(counters['policy'], 'batch')
        self.assertEqual(counters['batched_records'], 4097)
        self.assertLessEqual(counters['notifies'], counters['wakes_notified'] + counters['wakes_timed'] + 1)
        # A per-record policy would need a wake per record; a batch of 64 needs
        # about 64 times fewer. Allow for budget expiries and the first record.
        self.assertLess(counters['wakes_notified'] + counters['wakes_timed'], 4097 // 4)

    def test_immediate_takes_records_singly_when_the_writer_keeps_up(self):
        handle = self.make(wake_policy='immediate')
        for index in range(50):
            self.offer(handle, index)
            self.wait_written(handle, index + 2, 5)
        handle.stop(timeout=10)
        counters = handle.wake_counters()
        self.assertEqual((counters['held_waits'], counters['target_batch']), (0, 1))

    def test_a_partial_batch_is_written_within_the_budget(self):
        """A single record at low rate must not wait for a batch that never fills."""
        handle = self.make(wake_policy='batch', wake_batch_records=1000, wake_budget_s=.01, flush_interval_s=.05)
        self.assertEqual(self.wait_written(handle, 1, 5), 1)  # The lifecycle record.
        for index in range(5):
            started = time.monotonic()
            self.offer(handle, index)
            self.assertEqual(self.wait_written(handle, index + 2, 5), index + 2)
            # Budget plus generous scheduling slack; this is not a real-time bound.
            self.assertLess(time.monotonic() - started, 1.0)
            time.sleep(.02)
        handle.stop(timeout=10)
        counters = handle.wake_counters()
        self.assertGreater(counters['wakes_timed'], 0)
        self.assertGreaterEqual(counters['held_waits'], 5)

    def test_queue_wait_respects_the_budget_without_load(self):
        handle = self.make(wake_policy='batch', wake_batch_records=1000, wake_budget_s=.005)
        for index in range(20):
            self.offer(handle, index)
            time.sleep(.012)
        handle.stop(timeout=10)
        # Scheduling delay is unbounded in principle; 200 ms flags a missing deadline.
        self.assertLess(handle.wake_counters()['max_queue_wait_ns'], 200_000_000)

    def test_stop_writes_a_partial_batch_at_once(self):
        """The budget (5 s) is twice the allowed stop time, so a stop that waits for it fails."""
        handle = self.make(wake_policy='batch', wake_batch_records=1000, wake_budget_s=5, flush_interval_s=5)
        self.assertEqual(self.wait_written(handle, 1, HELD_LIFECYCLE_WAIT_S), 1)
        for index in range(3):
            self.offer(handle, index)
        started = time.monotonic()
        s = handle.stop(timeout=10)
        self.assertLess(time.monotonic() - started, 2.5)
        self.assertEqual((s.complete, s.written), (True, 4))
        self.assertEqual(self.sample_indexes(self.path), [0, 1, 2])

    def test_cancel_during_a_partial_batch_accounts_for_every_record(self):
        for policy in ('batch', 'adaptive'):
            with self.subTest(policy=policy):
                handle = self.make(wake_policy=policy, wake_batch_records=1000, wake_budget_s=.05,
                                   flush_interval_s=.05)
                for index in range(10):
                    self.offer(handle, index)
                s = handle.stop(timeout=10, cancel=True)
                self.coherent(s)
                self.assertFalse(s.writer_alive)
                self.assertEqual(s.pending, 0)
                written = self.sample_indexes(self.path) if self.path.exists() else []
                self.assertEqual(written, list(range(len(written))))

    def test_repeated_stop_and_cancel_are_harmless(self):
        handle = self.make(wake_policy='batch', wake_batch_records=64)
        for index in range(10):
            self.offer(handle, index)
        first = handle.stop(timeout=10)
        for _ in range(3):
            self.assertEqual(handle.stop(timeout=10).written, first.written)
            self.assertEqual(handle.stop(timeout=10, cancel=True).written, first.written)
        self.assertTrue(CaptureReader(self.path).verify().complete)

    def test_pressure_wakes_before_the_batch_fills(self):
        """Half the record limit wakes the writer long before the 5 s budget would."""
        handle = self.make(wake_policy='batch', wake_batch_records=1000, wake_budget_s=5, flush_interval_s=5,
                           max_pending_records=32)
        self.assertEqual(self.wait_written(handle, 1, HELD_LIFECYCLE_WAIT_S), 1)
        for index in range(16):
            self.assertTrue(self.offer(handle, index))
        self.assertEqual(self.wait_written(handle, 17, 2.5), 17)
        s = handle.stop(timeout=10)
        self.coherent(s)
        self.assertEqual((s.complete, s.written), (True, 17))
        self.assertEqual(self.sample_indexes(self.path), list(range(16)))

    def test_pressure_by_bytes(self):
        handle = self.make(wake_policy='batch', wake_batch_records=1000, wake_budget_s=5, flush_interval_s=5,
                           max_pending_bytes=8192)
        self.assertEqual(self.wait_written(handle, 1, HELD_LIFECYCLE_WAIT_S), 1)
        admitted = 0
        while handle.status().pending_bytes * 2 < 8192:
            self.assertTrue(self.offer(handle, admitted))
            admitted += 1
        self.assertEqual(self.wait_written(handle, admitted + 1, 2.5), admitted + 1)
        self.assertTrue(handle.stop(timeout=10).complete)

    def test_adaptive_grows_at_high_rate_and_collapses_when_idle(self):
        handle = self.make(wake_policy='adaptive', wake_batch_records=64, wake_budget_s=.01, **self.LARGE)
        offered = 0
        # Offer at full rate only until the target first grows, so the collapse below
        # comes within 32 admissions of a change: there only the immediate-collapse
        # rule, not the hysteresis rule, can bring the target back to 1.
        while handle.wake_counters()['target_changes'] == 0 and offered < 20000:
            self.offer(handle, offered)
            offered += 1
        self.assertGreater(handle.wake_counters()['target_batch'], 1)
        time.sleep(.05)
        self.offer(handle, offered)  # A gap of 50 ms is more than one record per budget.
        offered += 1
        self.assertEqual(handle.wake_counters()['target_batch'], 1)
        s = handle.stop(timeout=10)
        self.assertEqual(s.written, offered + 1)
        self.assertEqual(handle.wake_counters()['target_changes'], 2)

    def test_bursts_and_pauses_lose_no_wakeup(self):
        """Random bursts and pauses near the budget: a lost wakeup would leave records pending."""
        choose = random.Random(85)
        for policy in ('batch', 'adaptive'):
            with self.subTest(policy=policy):
                handle = self.make(wake_policy=policy, wake_batch_records=choose.choice((2, 16, 64)),
                                   wake_budget_s=.002, flush_interval_s=.004, **self.LARGE)
                index = 0
                for _ in range(200):
                    for _ in range(choose.choice((1, 1, 2, 15, 16, 17, 63, 64, 65))):
                        self.offer(handle, index)
                        index += 1
                    time.sleep(choose.choice((0, 0, .0005, .002, .0021, .004)))
                # Without stop, everything must reach the writer by itself.
                self.assertEqual(self.wait_written(handle, index + 1, 10), index + 1)
                s = handle.stop(timeout=10)
                self.assertEqual((s.complete, s.written, s.rejected, s.discarded), (True, index + 1, 0, 0))
                self.assertEqual(self.sample_indexes(self.path), list(range(index)))

    def test_concurrent_stop_while_producing(self):
        handle = self.make(wake_policy='batch', wake_batch_records=64, wake_budget_s=.002, **self.LARGE)
        stopped = threading.Event()

        def produce():
            index = 0
            while not stopped.is_set() and index < 30000:
                self.offer(handle, index)
                index += 1

        producer = threading.Thread(target=produce)
        producer.start()
        time.sleep(.05)
        s = handle.stop(timeout=10)
        stopped.set()
        producer.join(10)
        self.coherent(s)
        self.assertTrue(s.complete)
        indexes = self.sample_indexes(self.path)
        self.assertEqual(indexes, list(range(len(indexes))))
        self.assertEqual(len(indexes) + 1, s.written)


class PythonWakeTests(WakeContract, unittest.TestCase):
    def create(self, path, config):
        return CaptureHandle(path, session_id=SID, generation=3, config=config)


class NativeWakeTests(WakeContract, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.library = fixture.library()

    def create(self, path, config):
        return native.NativeCaptureHandle(self.library, path, session_id=SID, generation=3, config=config)

    def test_the_c_interface_refuses_invalid_policies(self):
        handle = self.make(flush_interval_s=.05)
        engine, library = handle._engine, handle._library
        good = native._WakeConfig(1, 16, 1_000_000)
        size = ctypes.sizeof(good)
        self.assertEqual(library.set_wake(engine, ctypes.byref(good), size), 0)
        colocated = native._WakeConfig(3, 1, 1)  # V8.5 A4: PB_WAKE_IMMEDIATE_COLOCATED.
        self.assertEqual(library.set_wake(engine, ctypes.byref(colocated), size), 0)
        self.assertEqual(library.set_wake(engine, ctypes.byref(good), size), 0)
        for bad in (native._WakeConfig(4, 16, 1), native._WakeConfig(1, 0, 1), native._WakeConfig(1, 65537, 1),
                    native._WakeConfig(1, 16, 0), native._WakeConfig(1, 16, 50_000_001)):
            self.assertEqual(library.set_wake(engine, ctypes.byref(bad), size), 22)
        self.assertEqual(library.set_wake(engine, ctypes.byref(good), size - 1), 22)
        self.assertEqual(library.set_wake(None, ctypes.byref(good), size), 22)
        stats = native._WakeStats()
        self.assertEqual(library.wake_stats(engine, ctypes.byref(stats), ctypes.sizeof(stats) + 8), 22)
        self.assertEqual(library.wake_stats(engine, ctypes.byref(stats), ctypes.sizeof(stats)), 0)
        self.assertEqual(stats.target_batch, 16)

    def test_changing_policy_while_records_wait(self):
        handle = self.make(wake_policy='batch', wake_batch_records=1000, wake_budget_s=.05, flush_interval_s=.05)
        for index in range(5):
            self.offer(handle, index)
        immediate = native._WakeConfig(0, 1, 1)
        self.assertEqual(handle._library.set_wake(handle._engine, ctypes.byref(immediate),
                                                  ctypes.sizeof(immediate)), 0)
        self.assertEqual(self.wait_written(handle, 6, 5), 6)
        self.assertEqual(handle.stop(timeout=10).written, 6)

    def test_a_new_policy_never_holds_records_admitted_before_it(self):
        """V85-D06: the header, queued by pb_engine_start, was held for the new 5 s budget."""
        handle = self.make(wake_policy='batch', wake_batch_records=1000, wake_budget_s=5, flush_interval_s=5)
        self.assertEqual(self.wait_written(handle, 1, HELD_LIFECYCLE_WAIT_S), 1)
        self.assertTrue(self.offer(handle, 0))
        deadline = time.monotonic() + 5  # Wait until the writer is holding the record.
        while handle.wake_counters()['held_waits'] < 1 and time.monotonic() < deadline:
            time.sleep(.0005)
        self.assertGreaterEqual(handle.wake_counters()['held_waits'], 1)
        same = native._WakeConfig(1, 1000, 5_000_000_000)
        started = time.monotonic()
        self.assertEqual(handle._library.set_wake(handle._engine, ctypes.byref(same), ctypes.sizeof(same)), 0)
        self.assertEqual(self.wait_written(handle, 2, 2.5), 2)
        self.assertLess(time.monotonic() - started, 2.5)
        self.assertEqual(handle.stop(timeout=10).written, 2)


if __name__ == '__main__':
    unittest.main()
