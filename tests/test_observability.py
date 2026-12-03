"""Behavioral contracts for the generation-owned observation store."""
import math
import threading
import unittest
from unittest.mock import patch

from pi import observability
from pi.errors import InvalidStateError
from pi.sdk_models import Metrics


class Clock:
    def __init__(self):
        self.now = 100

    def __call__(self):
        return self.now


class ObservationTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.store = observability.ObservationStore("session-a", 1, clock=self.clock)

    def snapshot(self, store=None):
        return (store or self.store).snapshot(
            lifecycle="open", source_kind="software_fixture",
            metrics=Metrics(4, 1, 1, 7, 0, 0, 2),
            queue=observability.QueueObservation(4, 1, 3, 4, 2, 1, 0),
        )

    def test_store_validates_bounded_identity_and_supports_idle_generation(self):
        for identity in ("", "x" * 129, "ü" * 65, ["a"]):
            with self.subTest(identity=identity), self.assertRaises(ValueError):
                observability.ObservationStore(identity, 1, clock=self.clock)
        for generation in (-1, True, 1 << 64, "1"):
            with self.subTest(generation=generation), self.assertRaises(ValueError):
                observability.ObservationStore("session-a", generation, clock=self.clock)
        idle = observability.ObservationStore("session-a", 0, clock=self.clock)
        self.assertEqual(self.snapshot(idle).generation, 0)

    def test_queue_values_reject_mutable_and_negative_counts(self):
        for high_water in ([], -1, True):
            with self.subTest(high_water=high_water), self.assertRaises(ValueError):
                observability.QueueObservation(4, 1, high_water, 2, 1, 0, 0)

    def test_counters_and_rates_are_retained_per_generation(self):
        first = self.snapshot()
        self.assertIsNone(first.rates["bytes_rx"].per_second)
        self.assertEqual(first.counters["bytes_rx"], 0)
        self.store.increment("bytes_rx", 12)
        self.clock.now += 2_000_000_000
        second = self.snapshot()
        self.assertEqual(second.rates["bytes_rx"].per_second, 6)
        self.assertEqual(second.rates["samples_accepted"].per_second, 2)
        self.assertEqual(second.rates["samples_delivered"].per_second, 1)
        self.assertEqual(second.queue.high_water, 3)
        self.assertEqual(first.counters["bytes_rx"], 0)
        self.assertEqual(first.rates["bytes_rx"].window_ns, 0)
        other = observability.ObservationStore("session-b", 2, clock=self.clock)
        replacement = self.snapshot(other)
        self.assertEqual((replacement.session_id, replacement.generation), ("session-b", 2))
        self.assertEqual(replacement.counters["bytes_rx"], 0)
        self.assertIn("process_cpu", replacement.availability)
        self.assertIn("unsupported_messages", replacement.availability)
        self.assertNotIn("unsupported_messages", replacement.counters)

    def test_snapshot_metrics_are_copied_to_slots(self):
        legacy = Metrics(4, 1, 1, 7, 0, 0, 2, 0)
        snapshot = self.store.snapshot(
            lifecycle="open", source_kind="software_fixture", metrics=legacy,
            queue=observability.QueueObservation(4, 1, 3, 4, 2, 1, 0),
        )
        for value in (snapshot, snapshot.metrics, snapshot.queue, snapshot.rates["bytes_rx"],
                      snapshot.timings["read"]):
            with self.assertRaises(TypeError):
                vars(value)
        vars(legacy)["accepted"] = 99
        self.assertEqual(snapshot.metrics.accepted, 4)
        self.assertEqual(snapshot.metrics.delivered, 2)

    def test_health_evidence_is_detached_and_validated(self):
        evidence = {"connected": True, "last_activity_age_ns": 30}
        kwargs = dict(lifecycle="open", source_kind="custom", metrics=Metrics(0, 0, 0, 0, 0, 0),
                      queue=observability.QueueObservation(1, 0, 0, 0, 0, 0, 0),
                      health="active")
        snapshot = self.store.snapshot(**kwargs, health_evidence=evidence)
        evidence["last_activity_age_ns"] = 40
        self.assertEqual(snapshot.health, "active")
        self.assertEqual(snapshot.health_evidence["last_activity_age_ns"], 30)
        with self.assertRaises(TypeError):
            snapshot.health_evidence["connected"] = False
        for bad in ({"connected": 1}, {"last_activity_age_ns": -1}, {"secret": "raw"}):
            with self.subTest(evidence=bad), self.assertRaises(ValueError):
                self.store.snapshot(**kwargs, health_evidence=bad)

    def test_rolling_rates_expire_buckets_and_preserve_lifetime(self):
        self.store.increment("frames_valid", 2)
        self.store.increment("samples_delivered", 1)
        self.clock.now += 200_000_000
        self.store.increment("frames_valid", 1)
        self.clock.now += 50_000_000
        snapshot = self.snapshot()
        self.assertEqual(snapshot.rates["samples_decoded"].count, 3)
        decoded = snapshot.rolling_rates["samples_decoded"]
        self.assertEqual((decoded.count, decoded.window_ns, decoded.per_second),
                         (3, 250_000_000, 12))
        self.assertEqual(snapshot.rolling_rates["samples_delivered"].count, 1)
        self.clock.now += 800_000_000
        aged = self.snapshot()
        decoded = aged.rolling_rates["samples_decoded"]
        self.assertEqual((decoded.count, decoded.window_ns), (1, 950_000_000))
        self.assertEqual(aged.rates["samples_decoded"].count, 3)
        self.clock.now += 1_000_000_000
        idle = self.snapshot().rolling_rates["samples_decoded"]
        self.assertEqual((idle.count, idle.window_ns, idle.per_second), (0, 950_000_000, 0))

    def test_idle_generation_rates_are_unavailable_even_with_elapsed_time(self):
        initial = observability.ObservationStore("idle", 0, clock=self.clock)
        self.clock.now += 200_000_000
        snapshot = self.snapshot(initial)
        for rates in (snapshot.rates, snapshot.rolling_rates):
            self.assertIsNone(rates["bytes_rx"].per_second)
            self.assertEqual(rates["bytes_rx"].window_ns, 0)
        self.assertEqual(snapshot.availability["rate.bytes_rx"], "session not started")

    def test_late_subscription_replays_bounded_history_then_receives_live_events(self):
        for _ in range(35):
            self.store.event("session_starting")
        subscriber = self.store.subscribe(33)
        self.assertEqual(subscriber.status().generated, 32)
        self.store.event("session_active")
        self.assertEqual([subscriber.get(0).event_seq for _ in range(33)], list(range(4, 37)))
        tiny = self.store.subscribe(1)
        self.assertEqual(tiny.get(0).event_seq, 5)
        status = tiny.status()
        self.assertEqual((status.generated, status.admitted, status.dropped), (32, 1, 31))
        with self.assertRaises(TypeError):
            vars(status)

    def test_overflow_latches_and_disables_dependent_rate(self):
        maximum = (1 << 64) - 1
        self.clock.now += 1
        self.store.increment("bytes_rx", maximum)
        exact = self.snapshot()
        self.assertNotIn("bytes_rx", exact.overflowed_counters)
        self.assertIsNotNone(exact.rates["bytes_rx"].per_second)
        self.store.increment("bytes_rx", 1)
        overflowed = self.snapshot()
        self.assertEqual(overflowed.counters["bytes_rx"], maximum)
        self.assertIn("bytes_rx", overflowed.overflowed_counters)
        self.assertIsNone(overflowed.rates["bytes_rx"].per_second)
        self.assertEqual(overflowed.rates["bytes_tx"].per_second, 0)

    def test_snapshot_collections_are_deeply_immutable(self):
        snapshot = self.snapshot()
        for mapping in (snapshot.counters, snapshot.rates, snapshot.timings, snapshot.availability):
            with self.assertRaises(TypeError):
                mapping["new"] = 1
        for value, attr in ((snapshot, "generation"), (snapshot.queue, "high_water"),
                            (snapshot.metrics, "accepted"), (snapshot.rates["bytes_rx"], "count"),
                            (snapshot.timings["read"], "p50_ns")):
            with self.assertRaises(AttributeError):
                setattr(value, attr, 9)

    def test_empty_timing_has_an_availability_reason(self):
        initial = self.snapshot()
        self.assertIsNone(initial.timings["read"].window_ns)
        self.assertIn("timing.read", initial.availability)
        self.store.timing("read", 0)
        populated = self.snapshot()
        self.assertEqual(populated.timings["read"].p50_ns, 0)
        self.assertNotIn("timing.read", populated.availability)
        self.assertIn("timing.queue_residence", populated.availability)

    def test_recent_timings_evict_oldest_and_keep_lifetime_statistics(self):
        empty = self.snapshot().timings["read"]
        self.assertEqual(empty.count, 0)
        self.assertIsNone(empty.p50_ns)
        for duration in range(1, 2002):
            self.clock.now += 10
            self.store.timing("read", duration)
        timing = self.snapshot().timings["read"]
        self.assertEqual((timing.count, timing.window_ns), (2000, 19_990))
        self.assertEqual((timing.min_ns, timing.max_ns, timing.sum_ns), (2, 2001, 2_003_000))
        self.assertEqual((timing.p50_ns, timing.p90_ns, timing.p95_ns, timing.p99_ns),
                         (1001, 1801, 1901, 1981))
        self.assertIsNone(timing.p999_ns)
        self.assertEqual((timing.lifetime_count, timing.lifetime_min_ns, timing.lifetime_max_ns,
                          timing.lifetime_sum_ns), (2001, 1, 2001, 2_003_001))

    def test_lifetime_timing_sum_saturates_independently_of_recent_sum(self):
        maximum = (1 << 64) - 1
        self.store.timing("read", maximum)
        self.store.timing("read", 1)
        timing = self.snapshot().timings["read"]
        self.assertEqual(timing.sum_ns, maximum + 1)
        self.assertEqual(timing.lifetime_sum_ns, maximum)
        self.assertEqual(timing.lifetime_count, 2)
        self.assertTrue(timing.lifetime_overflowed)

    def test_rejects_bad_counter_and_timing_inputs(self):
        for observe, name in ((self.store.increment, "bytes_rx"), (self.store.timing, "read")):
            for value in (-1, True, math.nan, math.inf, 1.5, "1"):
                with self.subTest(value=value), self.assertRaises(ValueError):
                    observe(name, value)
            with self.assertRaises(ValueError):
                observe("arbitrary", 1)
        self.assertEqual(self.snapshot().counters["bytes_rx"], 0)
        self.assertEqual(self.snapshot().timings["read"].count, 0)

    def test_store_close_freezes_rates_and_drains_pending_events(self):
        sub = self.store.subscribe()
        self.store.increment("frames_tx")
        self.store.event("session_stopped", reason="closed")
        self.clock.now += 1_000_000_000
        self.store.close()
        self.clock.now += 1_000_000_000
        self.store.close()
        self.store.increment("frames_tx")
        self.store.timing("read", 10)
        self.store.event("session_active")
        self.assertEqual(sub.get(0).kind, "session_stopped")
        with self.assertRaises(InvalidStateError):
            sub.get(0)
        with self.assertRaises(InvalidStateError):
            self.store.subscribe()
        final = self.snapshot()
        self.assertEqual(final.rates["frames_tx"].per_second, 1)
        self.assertEqual(final.timings["read"].count, 0)

    def test_subscribers_independently_account_drop_new_and_cancellation(self):
        slow = self.store.subscribe(capacity=1)
        fast = self.store.subscribe(capacity=2)
        self.store.event("session_starting", reason="opening")
        self.store.event("queue_overflow", component="session", severity="warning",
                         reason="overflow", details=(("count", 2),))
        status = slow.status()
        self.assertEqual((status.generated, status.admitted, status.dropped, status.pending),
                         (2, 1, 1, 1))
        first, second = fast.get(0), fast.get(0)
        self.assertEqual((first.schema_version, first.session_id, first.generation),
                         (1, "session-a", 1))
        self.assertEqual((first.event_seq, second.event_seq), (1, 2))
        self.assertEqual((first.logical_ns, second.logical_ns), (0, 0))
        self.assertEqual(second.details, (("count", 2),))
        with self.assertRaises(AttributeError):
            second.reason = "io_error"
        self.assertEqual(slow.get(0), first)
        self.store.event("session_active", reason="negotiated")
        slow.close()
        slow.close()
        status = slow.status()
        self.assertEqual((status.generated, status.admitted, status.delivered, status.dropped,
                          status.pending, status.discarded), (3, 2, 1, 1, 0, 1))

    def test_wait_timeout_and_validation_leave_subscription_available(self):
        with self.store.subscribe() as sub:
            for timeout in (-1, math.nan, math.inf, True, "0"):
                with self.subTest(timeout=timeout), self.assertRaises(ValueError):
                    sub.get(timeout)
            with self.assertRaises(observability.EventTimeout):
                sub.get(0)
            self.store.event("session_active")
            self.assertEqual(sub.get(0).event_seq, 1)
        with self.assertRaises(InvalidStateError):
            sub.get(0)

    def test_store_close_wakes_blocked_pulls(self):
        sub = self.store.subscribe()
        blocked = threading.Event()
        done = threading.Event()
        errors = []
        original_wait = self.store._condition.wait

        def notify_when_waiting(timeout):
            blocked.set()
            return original_wait(timeout)

        def pull():
            try:
                sub.get()
            except InvalidStateError as exc:
                errors.append(exc)
            finally:
                done.set()

        thread = threading.Thread(target=pull, daemon=True)
        with patch.object(self.store._condition, "wait", side_effect=notify_when_waiting):
            thread.start()
            self.assertTrue(blocked.wait(1))
            self.store.close()
            self.assertTrue(done.wait(1))
            thread.join(1)
        self.assertEqual(len(errors), 1)

    def test_capacity_limits_and_slot_reuse(self):
        for capacity in (0, -1, True, 4097, 1.5):
            with self.subTest(capacity=capacity), self.assertRaises(ValueError):
                self.store.subscribe(capacity)
        subs = [self.store.subscribe(4096) for _ in range(8)]
        with self.assertRaises(InvalidStateError):
            self.store.subscribe()
        subs.pop().close()
        self.assertEqual(self.store.subscribe().status().capacity, 256)
        self.store.close()

    def test_event_time_orders_across_observed_clock_regression(self):
        sub = self.store.subscribe()
        self.clock.now = 300
        self.store.event("session_starting")
        self.clock.now = 200
        self.store.event("session_active")
        first, second = sub.get(0), sub.get(0)
        self.assertEqual((first.logical_ns, second.logical_ns), (200, 200))
        self.assertEqual((first.event_seq, second.event_seq), (1, 2))

    def test_event_validation_excludes_unbounded_label_and_payload_values(self):
        sub = self.store.subscribe()
        for kwargs in (dict(kind="unknown"), dict(component="custom/path"),
                       dict(severity="severe"), dict(reason="arbitrary message"),
                       dict(details=(("path", "/secret"),)),
                       dict(details=(("count", True),)), dict(details=(("count", 0),)),
                       dict(details=(("count", 1 << 64),)),
                       dict(details=(("count", 1), ("count", 2)))):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                self.store.event(**(dict(kind="session_active") | kwargs))
        self.assertEqual(sub.status().generated, 0)
        self.store.event("session_active")
        self.assertEqual(sub.get(0).event_seq, 1)

    def test_racing_emit_close_reconciles_all_admitted_events(self):
        sub = self.store.subscribe(capacity=1)
        self.store.event("session_starting")
        both = threading.Barrier(3)

        def emit():
            both.wait(2)
            self.store.event("session_stopping")

        def close():
            both.wait(2)
            self.store.close()

        first = threading.Thread(target=emit)
        second = threading.Thread(target=close)
        first.start()
        second.start()
        both.wait(2)
        first.join(2)
        second.join(2)
        self.assertFalse(first.is_alive() or second.is_alive())
        self.assertEqual(sub.get(0).kind, "session_starting")
        with self.assertRaises(InvalidStateError):
            sub.get(0)
        status = sub.status()
        self.assertIn(status.generated, (1, 2))
        self.assertEqual(status.generated, status.admitted + status.dropped)
        self.assertEqual(status.admitted, status.delivered + status.pending + status.discarded)


if __name__ == "__main__":
    unittest.main()
