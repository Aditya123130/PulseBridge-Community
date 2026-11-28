"""Deterministic lifecycle ownership and per-sample provenance regressions."""
import threading
import unittest

from pi import Client, ClientConfig
from pi.engine import State
from pi.errors import ConnectionError, InvalidStateError, ShutdownError
from pi.session import SampleBuffer


def sample_row():
    return dict(nonce=1, index=1, request_id=2, sequence=3, boot_id="53494D33",
                symbol="DEMO", movement_pct=1.0, source="SYNTHETIC",
                latency_us=5.0, request_started_ns=100,
                received_ns=102, classified_ns=105)


class LifecycleRaceTests(unittest.TestCase):
    def test_cleanup_ownership_blocks_reopen_and_concurrent_close(self):
        entered, release = threading.Event(), threading.Event()
        errors = []
        class Directory:
            def cleanup(self):
                entered.set()
                if not release.wait(5):
                    raise RuntimeError("cleanup barrier timed out")
        client = Client(ClientConfig(backend="simulator", boot_wait=0))
        client._phase = "open"
        client._directory = Directory()
        def stale_close():
            try:
                client.close()
            except BaseException as error:
                errors.append(error)
        closer = threading.Thread(target=stale_close)
        closer.start()
        try:
            self.assertTrue(entered.wait(1))
            with self.assertRaises(ShutdownError):
                client.close(timeout=.02)
            with self.assertRaises(InvalidStateError):
                client.open()
            self.assertEqual(client.status.state, "closing")
        finally:
            release.set()
            closer.join(2)
        self.assertFalse(closer.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(client.status.state, "closed")
        try:
            client.open()
            self.assertEqual(client.status.state, "open")
            self.assertTrue(client.status.connected)
            self.assertIsNotNone(client._directory)
            self.assertEqual(client.read_sample(2).source_kind, "software_fixture")
        finally:
            client.close()

    def test_queued_sample_keeps_provenance_across_connection_change(self):
        client = Client()
        client._phase = "open"
        client._state = State()
        client._buffer = SampleBuffer(4)
        client._state.connection_kind = "physical_usb"
        row = sample_row()
        client._buffer.push(row, "physical_usb")
        row["sequence"] = 99
        client._state.connection_kind = "software_fixture"
        client._buffer.push(sample_row(), "software_fixture")
        first, second = client.read_sample(.1), client.read_sample(.1)
        self.assertEqual(first.source_kind, "physical_usb")
        self.assertEqual(first.sequence, 3)
        self.assertEqual(second.source_kind, "software_fixture")
        self.assertEqual(first.source, second.source)

    def test_blocked_old_reader_does_not_consume_new_generation(self):
        entered, proceed = threading.Event(), threading.Event()
        outcomes = []
        old_buffer = SampleBuffer(4)
        original_get = old_buffer.get
        def wait_get(timeout):
            entered.set()
            self.assertTrue(proceed.wait(2))
            return original_get(timeout)
        old_buffer.get = wait_get
        client = Client()
        client._phase = "open"
        client._state = State()
        client._buffer = old_buffer
        def read_old():
            try:
                outcomes.append(client.read_sample(1))
            except BaseException as error:
                outcomes.append(error)
        reader = threading.Thread(target=read_old)
        reader.start()
        try:
            self.assertTrue(entered.wait(1))
            client.close()
            client._generation += 1
            client._phase = "open"
            client._state = State()
            client._buffer = SampleBuffer(4)
            client._buffer.push(sample_row(), "custom")
        finally:
            proceed.set()
            reader.join(2)
        self.assertFalse(reader.is_alive())
        self.assertEqual(len(outcomes), 1)
        self.assertIsInstance(outcomes[0], InvalidStateError)
        self.assertEqual(client.read_sample(.1).source_kind, "custom")
        client.close()

    def test_factory_and_close_can_reenter_status_and_cancel(self):
        observations = []
        client = None
        class CancellingAdapter:
            source_kind = "custom"
            def open(self, stop):
                observations.append(("open", client.status.state))
                if stop.is_set():
                    raise InterruptedError("cancelled")
            def close(self):
                observations.append(("close", client.status.state))
            def configure(self, baud): pass
            def reset_input(self): pass
            def read(self, maximum, timeout, stop): return b""
            def write(self, data, timeout, stop): return len(data)
        def factory():
            observations.append(("factory", client.status.state))
            try:
                client.close(timeout=.1)
            except ShutdownError:
                observations.append(("cancel", "owner thread"))
            return CancellingAdapter()
        client = Client(transport_factory=factory)
        with self.assertRaises(ConnectionError):
            client.open(timeout=1)
        self.assertIn(("factory", "opening"), observations)
        self.assertIn(("cancel", "owner thread"), observations)
        self.assertIn(("close", "closing"), observations)
        self.assertEqual(client.status.state, "closed")
        self.assertFalse(client.status.connected)
        client.close()


    def test_adapter_close_reentrant_cancellation_precedes_close_gate_wait(self):
        from pi.adapters import SimulatorTransport
        entered, release = threading.Event(), threading.Event()
        callbacks, failures = [], []
        client = None
        class ReentrantSimulator(SimulatorTransport):
            def close(self):
                entered.set()
                if not release.wait(2):
                    raise RuntimeError("callback barrier timed out")
                try:
                    client.close(timeout=.02)
                except ShutdownError as error:
                    callbacks.append(str(error))
                super().close()
        client = Client(ClientConfig(backend="simulator", boot_wait=0),
                        transport_factory=ReentrantSimulator)
        client.open()
        def external_close():
            try:
                client.close(timeout=.3)
            except BaseException as error:
                failures.append(error)
        closer = threading.Thread(target=external_close)
        closer.start()
        try:
            self.assertTrue(entered.wait(1))
            self.assertEqual(client.status.state, "closing")
        finally:
            release.set()
            closer.join(2)
            client.close()
        self.assertFalse(closer.is_alive())
        self.assertEqual(failures, [])
        self.assertEqual(len(callbacks), 1)
        self.assertIn("Owner thread requested cancellation", callbacks[0])
