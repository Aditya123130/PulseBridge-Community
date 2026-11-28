"""SDK lifecycle and bounded accepted-sample streaming."""
import threading
import unittest
from pi import Client, ClientConfig
from pi.errors import InvalidStateError, SampleTimeout, ConnectionError
from pi.session import SampleBuffer


class BufferTests(unittest.TestCase):
    def test_overflow_keeps_oldest_and_reports_drops(self):
        buffer = SampleBuffer(1)
        buffer.push({"sequence": 1})
        buffer.push({"sequence": 2})
        self.assertEqual(buffer.dropped, 1)
        self.assertEqual(buffer.get(.1)["sequence"], 1)
        with self.assertRaises(SampleTimeout):
            buffer.get(.01)

    def test_close_wakes_waiter(self):
        buffer = SampleBuffer(2)
        finished = threading.Event()
        def wait():
            self.assertIsNone(buffer.get(5))
            finished.set()
        thread = threading.Thread(target=wait)
        thread.start()
        buffer.close()
        thread.join(1)
        self.assertTrue(finished.is_set())


class SessionTests(unittest.TestCase):
    def test_simulated_context_sample_metrics_and_restart(self):
        client = Client(ClientConfig(backend="simulator", boot_wait=0))
        with client:
            sample = client.read_sample(2)
            self.assertEqual(sample.source_kind, "software_fixture")
            self.assertEqual(sample.source, "SYNTHETIC")
            self.assertEqual(client.status.state, "open")
            self.assertGreaterEqual(client.metrics().accepted, 1)
            with self.assertRaises(InvalidStateError):
                client.open()
            first_generation = client.status.generation
        self.assertEqual(client.status.state, "closed")
        client.close()
        with client:
            self.assertGreater(client.status.generation, first_generation)
            self.assertEqual(client.read_sample(2).index, 1)

    def test_invalid_calls_fail_without_starting_resources(self):
        client = Client(ClientConfig(backend="simulator"))
        with self.assertRaises(InvalidStateError):
            client.read_sample(.1)
        for timeout in (0, -1, float("nan"), True):
            with self.assertRaises(ValueError):
                client.open(timeout=timeout)
        self.assertEqual(client.status.generation, 0)

    def test_failed_transport_rolls_back_and_preserves_cause(self):
        original = RuntimeError("original fatal")
        class Broken:
            source_kind = "custom"
            def open(self, stop): raise original
            def close(self): pass
            def configure(self, baud): pass
            def reset_input(self): pass
            def read(self, maximum, timeout, stop): return b""
            def write(self, data, timeout, stop): return len(data)
        client = Client(transport_factory=Broken)
        with self.assertRaises(ConnectionError) as caught:
            client.open(timeout=1)
        self.assertIs(caught.exception.__cause__, original)
        self.assertIs(client.failure, original)
        self.assertFalse(client.status.connected)
        client.close()

    def test_context_body_exception_is_preserved(self):
        class BodyError(Exception): pass
        with self.assertRaises(BodyError):
            with Client(ClientConfig(backend="simulator", boot_wait=0)):
                raise BodyError("body")


class FailureOwnershipTests(unittest.TestCase):
    def test_fatal_error_survives_failed_transport_close(self):
        original = RuntimeError("original open failure")
        cleanup = RuntimeError("cleanup failure")
        fail_cleanup = True
        class Broken:
            source_kind = "custom"
            def open(self, stop): raise original
            def close(self):
                if fail_cleanup:
                    raise cleanup
            def configure(self, baud): pass
            def reset_input(self): pass
            def read(self, maximum, timeout, stop): return b""
            def write(self, data, timeout, stop): return len(data)
        client = Client(transport_factory=Broken)
        with self.assertRaises(ConnectionError) as caught:
            client.open(timeout=1)
        self.assertIs(caught.exception.__cause__, original)
        self.assertIs(client.failure, original)
        self.assertIn("cleanup failure", client.status.cleanup_errors)
        fail_cleanup = False
        client.close()
        self.assertEqual(client.status.state, "closed")

    def test_start_failure_closes_already_opened_outputs(self):
        from unittest.mock import patch
        from pi.transport import SerialWorker
        created = []
        original_init = SerialWorker.__init__
        def initialize(worker, *args, **kwargs):
            original_init(worker, *args, **kwargs)
            created.append(worker)
        with patch.object(SerialWorker, "__init__", initialize), patch.object(SerialWorker, "start", side_effect=RuntimeError("thread start")):
            client = Client()
            with self.assertRaisesRegex(RuntimeError, "thread start"):
                client.open()
        self.assertTrue(created[0].outputs_closed)

    
class CancellationAndOwnershipTests(unittest.TestCase):
    def test_silent_handshake_times_out_and_closes_transport(self):
        from pi.adapters import SimulatorTransport
        closed = threading.Event()
        class Silent(SimulatorTransport):
            source_kind = "custom"
            def read(self, maximum, timeout, stop):
                stop.wait(timeout)
                return b""
            def close(self):
                super().close()
                closed.set()
        client = Client(ClientConfig(boot_wait=0), transport_factory=Silent)
        with self.assertRaises(ConnectionError):
            client.open(timeout=.1)
        self.assertTrue(closed.is_set())
        self.assertEqual(client.status.state, "closed")
        self.assertEqual(client.metrics().accepted, 0)

    def test_slow_consumer_overflow_is_visible_through_public_metrics(self):
        with Client(ClientConfig(backend="simulator", rate=0, warmup_rate=0,
                                 boot_wait=0), sample_capacity=1) as client:
            buffer = client._buffer
            overflow = threading.Event()
            original_push = buffer.push
            def observe(row, source_kind):
                original_push(row, source_kind)
                if buffer.dropped:
                    overflow.set()
            buffer.push = observe
            self.assertTrue(overflow.wait(2))
            metrics = client.metrics()
            self.assertEqual(metrics.queued, 1)
            self.assertGreater(metrics.dropped, 0)
            self.assertGreater(metrics.accepted, metrics.queued)
            self.assertEqual(client.read_sample(1).index, 1)

    
class ReconnectionTests(unittest.TestCase):
    def test_transient_io_reconnects_with_fresh_adapter_and_closes_both(self):
        from pi.adapters import SimulatorTransport
        links = []
        class Flaky(SimulatorTransport):
            def __init__(self):
                super().__init__()
                self.reads = 0
                self.was_closed = False
            def read(self, maximum, timeout, stop):
                self.reads += 1
                if len(links) == 1 and self.reads > 1:
                    raise OSError("deterministic disconnect")
                return super().read(maximum, timeout, stop)
            def close(self):
                super().close()
                self.was_closed = True
        def factory():
            if links:
                self.assertTrue(links[-1].was_closed)
            link = Flaky()
            links.append(link)
            return link
        client = Client(ClientConfig(backend="simulator", boot_wait=0),
                        transport_factory=factory)
        try:
            client.open(timeout=8)
            sample = client.read_sample(timeout=8)
            self.assertEqual(sample.source_kind, "software_fixture")
            self.assertGreaterEqual(client.metrics().reconnects, 1)
            self.assertGreaterEqual(client.metrics().errors, 1)
            self.assertIsNone(client.failure)
        finally:
            client.close()
        self.assertGreaterEqual(len(links), 2)
        self.assertTrue(all(link.was_closed for link in links))
