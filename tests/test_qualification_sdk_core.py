"""Public SDK error/lifecycle contract qualification; software boundary fixtures."""
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from pi import Client
from pi.adapters import SerialTransport, SimulatorTransport, write_all
from pi.engine import State
from pi.errors import InvalidStateError, SampleTimeout, ShutdownError
from pi.session import SampleBuffer


def row(index):
    return dict(index=index, nonce=1, request_id=index, sequence=index, boot_id="53494D33",
                symbol="DEMO", movement_pct=1.0, source="SYNTHETIC", latency_us=5.0,
                request_started_ns=100, received_ns=102, classified_ns=105)


class AdapterQualification(unittest.TestCase):
    def test_serial_success_duplicate_open_closed_calls_and_idempotent_close(self):
        closes = []
        handle = SimpleNamespace(close=lambda: closes.append(True))
        link = SerialTransport("/dev/example")
        with patch("pi.transport.choose_port", return_value="/dev/chosen"), patch("pi.transport.open_connection", return_value=handle):
            link.open(threading.Event())
            with self.assertRaises(OSError): link.open(threading.Event())
            link.close()
            link.close()
        self.assertEqual(closes, [True])
        with self.assertRaises(OSError): link.configure(115200)
        with self.assertRaises(OSError): link.reset_input()

    def test_cancelled_and_failed_open_are_safe_to_close(self):
        stop = threading.Event()
        stop.set()
        with patch("pi.transport.open_connection") as allocate:
            with self.assertRaises(InterruptedError): SerialTransport("auto").open(stop)
            allocate.assert_not_called()
        link = SerialTransport("/dev/example")
        original = PermissionError("busy")
        with patch("pi.transport.choose_port", side_effect=original):
            with self.assertRaises(PermissionError) as caught: link.open(threading.Event())
        self.assertIs(caught.exception, original)
        link.close()

    def test_read_data_timeout_eof_and_cancellation(self):
        link, stop = SerialTransport("test"), threading.Event()
        handle = SimpleNamespace(fileno=lambda: 9, read=lambda maximum: b"ab")
        link._connection = handle
        self.assertEqual(link.read(2, 0, stop), b"")
        with patch("pi.adapters.select.select", side_effect=[([], [], []), ([9], [], [])]):
            self.assertEqual(link.read(2, 1, stop), b"ab")
        handle.read = lambda maximum: b""
        with patch("pi.adapters.select.select", return_value=([9], [], [])):
            with self.assertRaisesRegex(OSError, "closed"): link.read(2, 1, stop)
        stop.set()
        with self.assertRaises(InterruptedError): link.read(2, 1, stop)

    def test_write_zero_progress_cancellation_and_partial_completion(self):
        stop, link = threading.Event(), SerialTransport("test")
        handle = SimpleNamespace(write=lambda data: None)
        link._connection = handle
        with self.assertRaisesRegex(OSError, "no progress"): link.write(b"x", .1, stop)
        self.assertEqual(handle.write_timeout, .1)
        handle.write = lambda data: len(data)
        self.assertEqual(link.write(b"ok", .1, stop), 2)
        stop.set()
        with self.assertRaises(InterruptedError): link.write(b"x", .1, stop)
        stop.clear()
        for count in (0, -1, True, None, 4):
            with self.subTest(count=count):
                with self.assertRaises(OSError):
                    write_all(SimpleNamespace(write=lambda *args: count), b"abc", 1, stop)
        chunks = []
        partial = SimpleNamespace(write=lambda data, timeout, stop: chunks.append(data) or 1)
        self.assertEqual(write_all(partial, b"abc", 1, stop), 3)
        self.assertEqual(chunks, [b"abc", b"bc", b"c"])
        with patch("pi.adapters.time.monotonic", side_effect=[0, 1]):
            with self.assertRaises(TimeoutError): write_all(partial, b"x", .1, stop)
        self.assertEqual(write_all(partial, b"", .1, stop), 0)

    def test_simulator_open_failure_rolls_back_and_duplicate_open_is_rejected(self):
        link = SimulatorTransport()
        link._fixture = object()
        with self.assertRaises(OSError): link.open(threading.Event())
        original, calls = RuntimeError("start"), []
        class Fixture:
            def __init__(self, *args): pass
            def start(self): raise original
            def close(self): calls.append("close")
        link = SimulatorTransport()
        with patch("pi.simulator.ProtocolSimulator", Fixture):
            with self.assertRaises(RuntimeError) as caught: link.open(threading.Event())
        self.assertIs(caught.exception, original)
        self.assertEqual(calls, ["close"])
        link.close()
        self.assertEqual(calls, ["close"])


class SessionQualification(unittest.TestCase):
    def test_constructor_invalid_config_and_buffer_boundaries(self):
        with self.assertRaises(TypeError): Client({})
        for capacity in (True, 0, -1, 65537, "2"):
            with self.subTest(capacity=capacity):
                with self.assertRaises(ValueError): Client(sample_capacity=capacity)
        self.assertEqual(SampleBuffer(65536).counts(), (0, 0))

    def test_closed_buffer_preserves_fifo_and_disposition(self):
        buffer = SampleBuffer(2)
        for i in range(1,4): buffer.push(row(i), "custom")
        self.assertEqual(buffer.counts(), (2, 1))
        buffer.close()
        buffer.push(row(4), "custom")
        self.assertEqual(buffer.discarded, 2)
        self.assertIsNone(buffer.get(.1))
        self.assertEqual(buffer.counts(), (0, 1))

    def test_empty_status_metrics_diagnostics_capabilities_and_iterator(self):
        client = Client()
        self.assertEqual(client.status.state, "closed")
        self.assertFalse(client.status.connected)
        self.assertIsNone(client.failure)
        self.assertEqual(tuple(client.metrics().__dict__.values()), (0, 0, 0, 0, 0, 0, 0, 0))
        self.assertFalse(client.diagnostics().ok)
        self.assertEqual(client.capabilities().details["protocol_version"], 3)
        self.assertEqual(client.capabilities().details["profiles"], ("compat","demo","fast","turbo"))
        self.assertEqual(list(client.samples()), [])
        client.close()

    def test_exact_metrics_reference_workload_and_iterator_end(self):
        client = Client()
        client._phase, client._state, client._buffer = "open", State(), SampleBuffer(2)
        state = client._state
        state.requests, state.connections = 8, 3
        state.errors["timeouts"], state.errors["format_errors"] = 2, 1
        for i in range(1,5):
            state.total += 1
            client._buffer.push(row(i), "custom")
        self.assertEqual(client.metrics().__dict__, dict(accepted=4, queued=2, dropped=2, requests=8, errors=3, reconnects=2, delivered=0, discarded=0))
        iterator = client.samples(.1)
        self.assertEqual(next(iterator).index, 1)
        self.assertEqual(client.metrics().queued, 1)
        self.assertEqual(next(iterator).index, 2)
        with self.assertRaises(SampleTimeout): client.read_sample(.001)
        client._buffer.close()
        with self.assertRaises(StopIteration): next(iterator)
        self.assertEqual(client.metrics().dropped, 2)
        client.close()

    def test_context_cleanup_failure_does_not_mask_body(self):
        client = Client()
        with patch.object(client, "close", side_effect=ShutdownError("cleanup")):
            self.assertFalse(client.__exit__(RuntimeError, RuntimeError("body"), None))
            with self.assertRaises(ShutdownError): client.__exit__(None, None, None)
        self.assertEqual(client.status.cleanup_errors, ("cleanup", "cleanup"))

    def test_incomplete_worker_blocks_restart_and_recovers(self):
        started, release = threading.Event(), threading.Event()
        def work():
            started.set()
            release.wait(2)
        worker = threading.Thread(target=work)
        worker.output_thread, worker.failure, worker.cleanup_errors = None, None, []
        worker.ready = threading.Event()
        worker.pending_cleanup, worker.outputs_closed = [], True
        worker.start()
        self.assertTrue(started.wait(1))
        client = Client()
        client._phase, client._worker = "open", worker
        try:
            with self.assertRaises(ShutdownError): client.close(timeout=.01)
            with self.assertRaises(InvalidStateError): client.open()
            self.assertEqual(client.status.state, "closing")
        finally:
            release.set()
            worker.join(1)
            client.close()
        self.assertEqual(client.status.state, "closed")

    def test_startup_wait_close_is_bounded(self):
        client = Client()
        client._phase = "opening"
        client._startup_done.clear()
        with self.assertRaises(ShutdownError): client.close(timeout=.001)
        client._startup_done.set()
        client.close()

    def test_unstarted_output_cleanup_failure_is_reported(self):
        def fail(): raise OSError("outputs failed")
        worker = SimpleNamespace(is_alive=lambda: False, ready=threading.Event(), output_thread=None, ident=None,
                                 close_outputs=fail, failure=None, cleanup_errors=[], pending_cleanup=[], outputs_closed=False)
        client = Client()
        client._phase, client._worker = "opening", worker
        with self.assertRaises(ShutdownError):
            client.close()
        self.assertIn("outputs failed", client.status.cleanup_errors)
        self.assertEqual(client.status.state, "closing")
        worker.outputs_closed = True
        client.close()

    def test_discovery_exact_results_and_enumeration_error(self):
        with patch("pi.transport.ports", return_value=[]):
            self.assertEqual(Client.devices(), ())
        found = [dict(device="/dev/a", description="A", hwid="1"),
                 dict(device="/dev/b", description="B", hwid="2")]
        with patch("pi.transport.ports", return_value=found):
            self.assertEqual([d.port for d in Client.devices()], ["/dev/a","/dev/b"])
        with patch("pi.transport.ports", side_effect=OSError("enumeration")):
            with self.assertRaises(OSError): Client.devices()

    def test_close_during_initialization_cancels_before_start(self):
        from pi.engine import State as RealState
        entered, release = threading.Event(), threading.Event()
        outcomes = []
        client = Client()
        def initialize(*args, **kwargs):
            entered.set()
            if not release.wait(2):
                raise RuntimeError("barrier timed out")
            return RealState(*args, **kwargs)
        def opening():
            try: client.open()
            except BaseException as error: outcomes.append(error)
        with patch("pi.engine.State", initialize):
            thread = threading.Thread(target=opening)
            thread.start()
            try:
                self.assertTrue(entered.wait(1))
                with self.assertRaises(ShutdownError): client.close(timeout=.001)
            finally:
                release.set()
                thread.join(2)
        self.assertFalse(thread.is_alive())
        self.assertEqual(len(outcomes), 1)
        from pi.errors import ConnectionError
        self.assertIsInstance(outcomes[0], ConnectionError)
        self.assertEqual(client.status.state, "closed")
        self.assertFalse(client.status.connected)

    def test_startup_error_is_primary_when_cleanup_also_raises(self):
        original = RuntimeError("initialize failed")
        client = Client()
        with patch("pi.transport.SerialWorker", side_effect=original), patch.object(client, "_close_generation", side_effect=ShutdownError("cleanup failed")):
            with self.assertRaises(RuntimeError) as caught: client.open()
        self.assertIs(caught.exception, original)
        self.assertIs(client.failure, original)
        self.assertIn("cleanup failed", client.status.cleanup_errors)
        client.close()

    def test_transport_failure_is_primary_when_external_cleanup_raises(self):
        from pi.errors import ConnectionError
        original = RuntimeError("factory failed")
        def factory(): raise original
        client = Client(transport_factory=factory)
        with patch.object(client, "_close_generation", side_effect=ShutdownError("cleanup failed")):
            with self.assertRaises(ConnectionError) as caught: client.open(timeout=.1)
        self.assertIs(caught.exception.__cause__, original)
        self.assertIn("cleanup failed", client.status.cleanup_errors)
        client.close()

    def test_concurrent_close_waiter_returns_after_owner_completes(self):
        entered, release, waiting = threading.Event(), threading.Event(), threading.Event()
        lock = threading.Lock()
        class Gate:
            def acquire(self, timeout):
                if threading.current_thread().name == "second-close":
                    waiting.set()
                return lock.acquire(timeout=timeout)
            def release(self): lock.release()
        class Directory:
            def cleanup(self):
                entered.set()
                if not release.wait(2): raise RuntimeError("barrier timeout")
        client = Client()
        client._phase, client._directory, client._close_gate = "open", Directory(), Gate()
        errors = []
        def closing():
            try: client.close()
            except BaseException as error: errors.append(error)
        first = threading.Thread(target=closing)
        second = threading.Thread(target=closing, name="second-close")
        first.start()
        try:
            self.assertTrue(entered.wait(1))
            second.start()
            self.assertTrue(waiting.wait(1))
        finally:
            release.set()
            first.join(2)
            if second.ident is not None: second.join(2)
        self.assertEqual(errors, [])
        self.assertFalse(first.is_alive())
        self.assertFalse(second.is_alive())
        self.assertEqual(client.status.state, "closed")

    def test_close_at_verified_readiness_never_returns_successful_open(self):
        from pi.transport import SerialWorker
        from pi import ClientConfig
        from pi.errors import ConnectionError
        original_init = SerialWorker.__init__
        client = Client(ClientConfig(backend="simulator", boot_wait=0))
        class ClosingReady:
            def __init__(self):
                self.event = threading.Event()
                self.triggered = False
            def set(self): self.event.set()
            def clear(self): self.event.clear()
            def is_set(self): return self.event.is_set()
            def wait(self, timeout):
                value = self.event.wait(timeout)
                if value and not self.triggered:
                    self.triggered = True
                    client.close()
                return value
        def initialize(worker, *args, **kwargs):
            original_init(worker, *args, **kwargs)
            worker.ready = ClosingReady()
        with patch.object(SerialWorker, "__init__", initialize):
            with self.assertRaises(ConnectionError): client.open()
        self.assertEqual(client.status.state, "closed")
        self.assertFalse(client.status.connected)


class ConfirmedDefectTests(unittest.TestCase):
    def test_failed_directory_cleanup_does_not_report_closed_or_allow_restart(self):
        class Directory:
            def cleanup(self): raise OSError("directory remains owned")
        client = Client()
        client._phase, client._directory = "open", Directory()
        with self.assertRaises(ShutdownError): client.close()
        self.assertEqual(client.status.state, "closing")
        self.assertIn("directory remains owned", client.status.cleanup_errors)
        with self.assertRaises(InvalidStateError): client.open()
        client._directory = None
        client.close()


    def test_failed_adapter_cleanup_remains_owned_and_blocks_restart(self):
        from pi.errors import ConnectionError
        original = RuntimeError("initialization failed after allocation")
        class Adapter:
            source_kind = "custom"
            def __init__(self): self.owned = False
            def open(self, stop):
                self.owned = True
                raise original
            def close(self):
                raise OSError("adapter resource remains owned")
            def configure(self, baud): pass
            def reset_input(self): pass
            def read(self, maximum, timeout, stop): return b""
            def write(self, data, timeout, stop): return len(data)
        adapter = Adapter()
        client = Client(transport_factory=lambda: adapter)
        with self.assertRaises(ConnectionError) as caught: client.open(timeout=.1)
        self.assertIs(caught.exception.__cause__, original)
        self.assertTrue(adapter.owned)
        self.assertEqual(client.status.state, "closing")
        with self.assertRaises(InvalidStateError): client.open()
        adapter.close = lambda: setattr(adapter, "owned", False)
        client.close()
        self.assertFalse(adapter.owned)
        self.assertEqual(client.status.state, "closed")
