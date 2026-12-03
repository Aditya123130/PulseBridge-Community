"""Real SDK/PTY tests for bounded generation-aware observations."""
import threading
import unittest
from dataclasses import FrozenInstanceError
from unittest.mock import patch
from pi import Client, ClientConfig
from pi.adapters import SimulatorTransport
from pi.errors import InvalidStateError
from pi.transport import SerialWorker


class ObservationIntegrationTests(unittest.TestCase):
    def client(self, **kwargs):
        c = Client(ClientConfig(backend="simulator", boot_wait=0, rate=0, warmup_rate=0), **kwargs)
        self.addCleanup(c.close)
        return c

    def test_public_snapshot_is_additive_immutable_and_consistent(self):
        c = self.client(sample_capacity=2)
        before = c.observability()
        self.assertEqual((before.generation, before.lifecycle), (0, "closed"))
        with c:
            samples = [c.read_sample(2) for _ in range(8)]
            s = c.observability()
            self.assertEqual(s.generation, samples[-1].generation)
            self.assertNotEqual(before.session_id, s.session_id)
            self.assertEqual(s.source_kind, "software_fixture")
            self.assertGreater(s.counters["bytes_rx"], 0)
            self.assertGreater(s.counters["bytes_tx"], 0)
            self.assertGreaterEqual(s.counters["frames_valid"], len(samples))
            self.assertEqual(s.queue.occupancy, s.metrics.queued)
            m = s.metrics
            self.assertEqual(m.accepted, m.queued + m.delivered + m.dropped + m.discarded)
            with self.assertRaises(TypeError):
                s.counters["bytes_rx"] = -1
            with self.assertRaises(FrozenInstanceError):
                s.queue.capacity = 100
            retained = dict(s.counters)
            c.read_sample(2)
            self.assertEqual(dict(s.counters), retained)
            self.assertGreater(s.timings["request_classification"].count, 0)
            self.assertGreater(s.timings["queue_residence"].count, 0)
        stopped = c.observability()
        self.assertEqual(stopped.lifecycle, "closed")
        self.assertEqual(stopped.queue.occupancy, 0)
        self.assertEqual({k: getattr(stopped.metrics, k) for k in vars(c.metrics())}, vars(c.metrics()))

    def test_shutdown_events_and_consumer_exception_are_isolated(self):
        c = self.client()
        c.open()
        events = c.events(capacity=16)
        with self.assertRaisesRegex(RuntimeError, "consumer-only"):
            event = events.get(timeout=1)
            self.assertEqual(event.generation, c.status.generation)
            raise RuntimeError("consumer-only failure")
        self.assertGreater(c.read_sample(2).index, 0)
        c.close()
        kinds = []
        while True:
            try:
                kinds.append(events.get(timeout=.2).kind)
            except InvalidStateError:
                break
        self.assertLess(kinds.index("session_stopping"), kinds.index("session_stopped"))
        self.assertIsNone(c.failure)

    def test_slow_consumer_pressure_preserves_existing_drop_policy(self):
        c = self.client(sample_capacity=1)
        full = threading.Event()
        original = SerialWorker.output
        def output(worker, row):
            original(worker, row)
            if worker.sample_buffer.dropped:
                full.set()
        with patch.object(SerialWorker, "output", output), c:
            self.assertTrue(full.wait(3))
            q = c.observability().queue
            self.assertEqual((q.capacity, q.high_water, q.occupancy), (1, 1, 1))
            self.assertGreater(q.dropped, 0)
            self.assertEqual(c.read_sample(2).index, 1)

    def test_old_actual_worker_sink_cannot_mutate_replacement_observations(self):
        c = self.client()
        c.open()
        old, old_id = c._worker, c.observability().session_id
        c.close()
        entered, release = threading.Event(), threading.Event()
        def late():
            entered.set()
            if release.wait(5):
                old.enqueue_event("timeouts", "old private details")
        thread = threading.Thread(target=late)
        thread.start()
        try:
            self.assertTrue(entered.wait(2))
            c.open()
            release.set()
            thread.join(2)
            self.assertFalse(thread.is_alive())
            s = c.observability()
            self.assertNotEqual(s.session_id, old_id)
            self.assertEqual(s.generation, 2)
            self.assertEqual(s.counters["timeouts"], 0)
        finally:
            release.set()
            thread.join(2)

    def test_byte_count_includes_partial_write_before_failure(self):
        c = self.client()
        with c:
            worker = c._worker
        from pi.observability import ObservationStore
        worker.observations = ObservationStore("partial-write", 1)
        worker.stop = threading.Event()
        class Short(SimulatorTransport):
            def __init__(self):
                self.calls = 0
            def write(self, data, timeout, stop):
                self.calls += 1
                if self.calls == 1:
                    return 2
                raise OSError("failed after progress")
        with self.assertRaisesRegex(OSError, "failed after progress"):
            worker._write(Short(), b"abcdef")
        s = worker.observations.snapshot(lifecycle="open", source_kind="custom",
                                        metrics=c.metrics(), queue=c.observability().queue)
        self.assertEqual(s.counters["bytes_tx"], 2)

    def test_transport_exception_messages_are_not_public_event_payloads(self):
        c = self.client()
        with c:
            events = c.events(capacity=16)
            c._worker._observe_transport_failure()
            self.assertGreaterEqual(c.observability().counters["transport_failures"], 1)
            seen = []
            while events.status().pending:
                seen.append(events.get(timeout=0))
            self.assertIn("transport_failure", [e.kind for e in seen])
            self.assertNotIn("TOKEN", repr(seen))
            events.close()

    def test_real_parser_crc_failure_and_timeout_are_observed_separately(self):
        class CorruptOnce(SimulatorTransport):
            changed = False
            def read(self, maximum, timeout, stop):
                data = super().read(maximum, timeout, stop)
                if not self.changed and data.startswith(b"PB") and len(data) >= 34:
                    self.changed = True
                    data = data[:10] + bytes([data[10] ^ 1]) + data[11:]
                return data
        c = Client(ClientConfig(backend="simulator", profile="fast", boot_wait=0, timeout=.1),
                   transport_factory=CorruptOnce)
        self.addCleanup(c.close)
        with c:
            c.read_sample(3)
            s = c.observability()
            self.assertGreaterEqual(s.counters["integrity_failures"], 1)
            self.assertGreaterEqual(s.counters["timeouts"], 1)
            self.assertGreaterEqual(s.counters["frames_valid"], 1)
            self.assertEqual(s.counters["transport_failures"], 0)
            self.assertGreater(c.metrics().errors, 0)

    def test_actual_reconnect_has_attempt_success_and_disconnect_counts(self):
        links = []
        opened = threading.Event()
        self.addCleanup(opened.set)
        class Flaky(SimulatorTransport):
            def __init__(self):
                super().__init__()
                self.reads = 0
            def read(self, maximum, timeout, stop):
                self.reads += 1
                if len(links) == 1 and self.reads == 2:
                    if not opened.wait(5):
                        raise RuntimeError("startup handoff barrier expired")
                    raise OSError("first attachment lost")
                return super().read(maximum, timeout, stop)
        def factory():
            link = Flaky()
            links.append(link)
            return link
        c = self.client(transport_factory=factory)
        with c:
            opened.set()
            c.read_sample(8)
            s = c.observability()
            for name, expected in {"disconnections": 1, "reconnect_attempts": 1,
                                   "connection_attempts": 2, "connections": 2}.items():
                self.assertEqual(s.counters[name], expected)
            self.assertEqual(s.metrics.reconnects, 1)
        self.assertEqual(c.observability().counters["disconnections"], 1)

    def test_snapshot_reset_interleaving_returns_one_complete_generation(self):
        c = self.client()
        c.open()
        c.read_sample(2)
        old = c.observability()
        captured, release = threading.Event(), threading.Event()
        original = c._buffer.observation
        def blocked(state):
            captured.set()
            if not release.wait(10):
                raise RuntimeError("snapshot barrier expired")
            return original(state)
        c._buffer.observation = blocked
        snapshots, failures = [], []
        def observe():
            try:
                snapshots.append(c.observability())
            except BaseException as e:
                failures.append(e)
        reader = threading.Thread(target=observe)
        reader.start()
        try:
            self.assertTrue(captured.wait(2))
            c.close()
            c.open()
            release.set()
            reader.join(2)
            self.assertFalse(reader.is_alive())
            self.assertEqual(failures, [])
            self.assertEqual(snapshots[0].session_id, old.session_id)
            self.assertEqual(snapshots[0].generation, old.generation)
            self.assertNotEqual(c.observability().session_id, old.session_id)
        finally:
            release.set()
            reader.join(2)
