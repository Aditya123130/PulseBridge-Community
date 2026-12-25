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
from pi.capture import CaptureHandle, _AdaptiveTarget, _snapshot_from_row  # noqa: E402
from pi.capture_format import ZERO_HASH, encode_line  # noqa: E402
from pi.capture_models import ENGINE_WAKE_DEFAULTS, WAKE_POLICIES  # noqa: E402

SID = '12345678-1234-5678-1234-567812345678'
POLICIES = dict(immediate=dict(wake_policy='immediate'), batch=dict(wake_policy='batch'), adaptive=dict(wake_policy='adaptive'))


def row(index):
    return dict(index=index, request_id=index & 0xffffffff, sequence=index & 0xffffffff, boot_id='boot-1',
                symbol='IDLE', movement_pct=1.25, source='calibrated', latency_us=123.456,
                request_started_ns=10 + index, received_ns=20 + index, classified_ns=30 + index, nonce=7)


class ConfigTests(unittest.TestCase):
    def test_both_engines_take_batches_of_16_by_default(self):
        # Owner decision of 2026-12-24. Unset fields resolve when a handle is created.
        config = CaptureConfig()
        self.assertEqual((config.wake_policy, config.wake_batch_records, config.wake_budget_s), (None, None, None))
        fields = lambda c: (c.wake_policy, c.wake_batch_records, c.wake_budget_s)  # noqa: E731
        self.assertEqual(fields(config.for_engine('native')), ('batch', 16, .002))
        self.assertEqual(fields(config.for_engine('python')), ('batch', 16, .010))
        self.assertEqual(WAKE_POLICIES, ('immediate', 'batch', 'adaptive', 'colocated'))

    def test_the_default_change_leaves_explicit_policies_alone(self):
        """What a configuration names is kept; only the size of an unsized Python batch follows the default."""
        for options, python, native_ in (
                (dict(wake_policy='immediate'), ('immediate', 16, .010), ('immediate', 16, .002)),
                (dict(wake_policy='batch'), ('batch', 16, .010), ('batch', 16, .002)),
                (dict(wake_policy='adaptive'), ('adaptive', 64, .010), ('adaptive', 16, .002)),
                (dict(wake_policy='batch', wake_batch_records=64, wake_budget_s=.01),
                 ('batch', 64, .01), ('batch', 64, .01))):
            with self.subTest(**options):
                config = CaptureConfig(**options)
                self.assertEqual(config.for_engine('python').resolved_wake(), python)
                self.assertEqual(config.for_engine('native').resolved_wake(), native_)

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

    def test_a_budget_the_default_would_use_is_refused_on_resolution(self):
        config = CaptureConfig(wake_budget_s=.1, flush_interval_s=.05)
        for engine in ('python', 'native'):
            with self.subTest(engine=engine), self.assertRaises(ValueError):
                config.for_engine(engine)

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


class AdaptiveControllerTests(unittest.TestCase):
    """V8.5 A4 corrective (A4-F1): the adaptive controller alone, on fixed admission times.

    Criteria declared before the candidate was evaluated: at most 4 target changes per
    10,000 admissions after 512 at a stationary rate; a settled target within [q/2, 2q]
    for q = budget / 2 / mean gap; an idle gap drops the target to 1 at once; a burst
    cycle costs at most 2 changes; each other change at most doubles or halves.
    """
    MASK = (1 << 64) - 1
    # Mirrored by adaptive_controller in tests/native/capture_engine_check.cpp.
    TRACE = ((333_333, 3000, 0), (20_000, 3000, 50_000_000), (20_000, 2000, 0), (80_000, 3000, 0),
             (2_000_000, 200, 0), (5_000, 1500, 400_000_000), (900_000, 500, 0))

    def gaps(self, mean, count, seed):
        x = seed
        for _ in range(count):
            x = (x * 6364136223846793005 + 1442695040888963407) & self.MASK
            yield mean * (700 + (x >> 33) % 600) // 1000

    def run_phases(self, phases, budget=2_000_000, maximum=64, seed=0x85):
        a, now, target, targets, changes = _AdaptiveTarget(budget, maximum), 0, 1, [], []
        for mean, count, idle in phases:
            for gap in self.gaps(mean, count, seed + len(targets)):
                now += gap
                after = a.observe(now, target)
                if after != target:
                    changes.append((len(targets), target, after))
                target = after
                targets.append(target)
            now += idle
        return a, targets, changes

    def test_the_native_engine_gives_the_same_trace(self):
        a, now, target, changes, total, index, x = _AdaptiveTarget(2_000_000, 64), 0, 1, 0, 0, 0, 0x85
        for mean, count, idle in self.TRACE:
            for _ in range(count):
                x = (x * 6364136223846793005 + 1442695040888963407) & self.MASK
                now += mean * (700 + (x >> 33) % 600) // 1000
                after = a.observe(now, target)
                changes += after != target
                target = after
                index += 1
                total = (total + target * index) & self.MASK
            now += idle
        self.assertEqual((changes, target, a.ewma, total), (24, 2, 895_582, 2_536_190_357))

    def test_a_stationary_rate_settles(self):
        for budget, maximum in ((2_000_000, 64), (2_000_000, 8), (10_000_000, 64)):
            for rate in (750, 1500, 2500, 3000, 3750, 5000, 7500, 15000, 60000, 200000):
                mean = 1_000_000_000 // rate
                q = budget / 2 / mean
                with self.subTest(budget=budget, maximum=maximum, rate=rate):
                    _, targets, changes = self.run_phases([(mean, 20000, 0)], budget, maximum)
                    self.assertLessEqual(sum(1 for i, _, _ in changes if i >= 512), 7)
                    low, high = max(1, min(maximum, q / 2)), max(1, min(maximum, 2 * q))
                    self.assertTrue(low <= targets[-1] <= high or (q < 1.5 and targets[-1] <= 2), targets[-1])

    def test_the_a4_oscillation_case_no_longer_oscillates(self):
        # A4-F1: 272 changes in 9,000 admissions at 3,000/s with a 2 ms budget.
        _, _, changes = self.run_phases([(333_333, 9000, 0)])
        self.assertLessEqual(len(changes), 3)

    def test_steps_reach_the_new_rate_with_few_changes(self):
        for before, after in ((3000, 12000), (12000, 3000), (20000, 80000), (80000, 20000)):
            with self.subTest(before=before, after=after):
                _, targets, changes = self.run_phases([(10**9 // before, 6000, 0), (10**9 // after, 6000, 0)])
                q = 1_000_000 / (10**9 // after)
                low, high = max(1, min(64, q / 2)), min(64, 2 * q)
                reached = next(i for i in range(6000, 12000) if low <= targets[i] <= high)
                self.assertLessEqual(reached - 6000, 512)
                self.assertLessEqual(sum(1 for i, _, _ in changes if i >= 6000), 4)

    def test_an_idle_gap_collapses_at_once_and_a_burst_cycle_costs_two_changes(self):
        _, targets, changes = self.run_phases([(5_000, 1000, 50_000_000)] * 8)
        for cycle in range(1, 8):
            self.assertEqual(targets[cycle * 1000], 1)
            self.assertLessEqual(sum(1 for i, _, _ in changes if cycle * 1000 <= i < (cycle + 1) * 1000), 2)
        self.assertGreater(max(targets[7500:]), 32)

    def test_a_sustained_low_rate_is_not_restored(self):
        # Every gap is idle: the first collapses, the rest are a low rate and enter the EWMA.
        _, targets, _ = self.run_phases([(5_000, 2000, 0), (40_000_000, 100, 0)])
        self.assertEqual(set(targets[2000:]), {1})

    def test_each_change_is_bounded_except_collapse_and_restore(self):
        _, _, changes = self.run_phases([(2_000_000, 3000, 0), (5_000, 3000, 0)])
        self.assertTrue(changes)
        for _, before, after in changes:
            self.assertTrue(before / 2 <= after <= before * 2 or after == 1, (before, after))

    def test_the_dwell_applies_to_growth_and_reduction(self):
        _, _, changes = self.run_phases([(5_000, 3000, 0), (300_000, 3000, 0), (5_000, 3000, 0)])
        indexes = [i for i, _, _ in changes]
        self.assertTrue(all(b - a >= 32 for a, b in zip(indexes, indexes[1:])), indexes)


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

    def test_a_capture_runs_the_policy_it_was_given_and_no_other(self):
        """The approved default without a policy; every explicit one from start to stop."""
        cases = {'default': ({}, 'batch', 16), 'immediate': (dict(wake_policy='immediate'), 'immediate', 1),
                 'batch:16': (dict(wake_policy='batch', wake_batch_records=16), 'batch', 16),
                 'batch:64': (dict(wake_policy='batch', wake_batch_records=64, wake_budget_s=.01), 'batch', 64)}
        if self.NATIVE:
            cases['colocated'] = (dict(wake_policy='colocated'), 'colocated', 1)
        for name, (options, policy, target) in cases.items():
            with self.subTest(name):
                handle = self.make(**options)
                in_force = []
                for index in range(200):
                    self.assertTrue(self.offer(handle, index))
                    if index % 50 == 0:
                        time.sleep(.002)
                        in_force.append(handle.wake_counters())
                self.assertTrue(handle.stop(timeout=10).complete)
                in_force.append(handle.wake_counters())
                self.assertEqual({(c['policy'], c['target_batch'], c['target_changes']) for c in in_force},
                                 {(policy, target, 0)})
                self.assertEqual(self.sample_indexes(self.path), list(range(200)))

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
        # A writer that runs later than the budget has nothing to hold: the budget outlasts a busy machine.
        # The flush interval is much longer: its timer must not stand in for a wake-up that was missed.
        handle = self.make(wake_policy='batch', wake_batch_records=1000, wake_budget_s=.1, flush_interval_s=.5)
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
        # The writer may still be finishing the first batch and take a new record along (V8.5 A4-F14).
        # The test proves something only if the writer holds a record when the stop arrives.
        offered, held, deadline = 0, False, time.monotonic() + 5
        while not held and time.monotonic() < deadline:
            before = handle.wake_counters()['held_waits']
            self.assertTrue(self.offer(handle, offered))
            offered += 1
            while not held and handle.status().written <= offered and time.monotonic() < deadline:
                held = handle.wake_counters()['held_waits'] > before
                time.sleep(.0005)
        self.assertTrue(held)
        for _ in range(2):
            self.assertTrue(self.offer(handle, offered))
            offered += 1
        self.assertGreaterEqual(handle.status().pending, 3)
        started = time.monotonic()
        s = handle.stop(timeout=10)
        self.assertLess(time.monotonic() - started, 2.5)
        self.assertEqual((s.complete, s.written), (True, offered + 1))
        self.assertEqual(self.sample_indexes(self.path), list(range(offered)))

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
        self.assertTrue(self.offer(handle, 0))
        # Only a writer that sleeps on a held record needs the wake-up. One that is still on
        # its way there would see the pressure by itself.
        deadline = time.monotonic() + 2.5
        while not handle.wake_counters()['held_waits'] and time.monotonic() < deadline:
            time.sleep(.0005)
        self.assertGreater(handle.wake_counters()['held_waits'], 0)
        for index in range(1, 16):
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
    NATIVE = False

    def create(self, path, config):
        return CaptureHandle(path, session_id=SID, generation=3, config=config)


class NativeWakeTests(WakeContract, unittest.TestCase):
    NATIVE = True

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
