"""The acquisition worker must accept transports without file descriptors."""
from pathlib import Path
import tempfile
import threading
import unittest
from pi.app import arguments
from pi.engine import State
from pi.transport import SerialWorker
from pi.adapters import Transport, write_all
from pi.protocol import checked_fields, encode


class ShortTransport:
    source_kind = "custom"
    def __init__(self):
        self.sent = bytearray()
        self.pending = bytearray()
        self.closed = False
    def open(self, stop): pass
    def configure(self, baud): pass
    def reset_input(self): self.pending.clear()
    def close(self): self.closed = True
    def write(self, data, timeout, stop):
        count = min(3, len(data))
        self.sent.extend(data[:count])
        if self.sent == b"\n":
            self.sent.clear()
            return count
        if self.sent.endswith(b"\n"):
            fields = checked_fields(bytes(self.sent))
            if fields[0] == "H":
                self.pending.extend(encode(f"A,3,{fields[2]},{fields[3]},{fields[4]},53494D33,1"))
            elif fields[0] == "P":
                self.pending.extend(encode(f"D,3,{fields[2]},{fields[3]},53494D33,1,42,0,250,1,0"))
            self.sent.clear()
        return count
    def read(self, maximum, timeout, stop):
        chunk = bytes(self.pending[:min(2,maximum)])
        del self.pending[:len(chunk)]
        return chunk


class AdapterTests(unittest.TestCase):
    def test_partial_io_negotiates_and_acquires_without_fileno(self):
        with tempfile.TemporaryDirectory() as directory:
            args = arguments(["--quiet", "--log", "off"])
            args.run_dir = Path(directory)
            stop = threading.Event()
            adapter = ShortTransport()
            worker = SerialWorker(State(), args, stop)
            try:
                worker.negotiate(adapter)
                sample = worker.exchange(adapter)
                self.assertEqual(sample["sequence"], 1)
                self.assertEqual(sample["boot_id"], "53494D33")
                self.assertEqual(sample["movement_pct"], .025)
            finally:
                worker.close_outputs()

    def test_idle_recovery_uses_transport_write_contract(self):
        import time
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as directory:
            args = arguments(["--quiet", "--log", "off"])
            args.run_dir = Path(directory)
            worker = SerialWorker(State(), args, threading.Event())
            link = ShortTransport()
            try:
                worker.negotiate(link)
                worker.last_exchange = time.monotonic() - 4
                with patch.object(worker.stop, "wait", return_value=False):
                    self.assertIsNotNone(worker.exchange(link))
            finally:
                worker.close_outputs()

    def test_zero_progress_is_an_error(self):
        class Stalled(ShortTransport):
            def write(self, data, timeout, stop): return 0
        with self.assertRaises(OSError):
            write_all(Stalled(), b"hello", .1, threading.Event())

    def test_cancellation_prevents_write(self):
        stop = threading.Event()
        stop.set()
        adapter = ShortTransport()
        with self.assertRaises(InterruptedError):
            write_all(adapter, b"hello", .1, stop)
        self.assertEqual(adapter.sent, b"")

    def test_transport_contract_requires_no_descriptor(self):
        self.assertIsInstance(ShortTransport(), Transport)

    
class SimulatorRollbackTests(unittest.TestCase):
    def test_start_failure_survives_secondary_fixture_cleanup_failure(self):
        from unittest.mock import patch
        from pi.adapters import SimulatorTransport
        original = RuntimeError("fixture startup failed")
        class BrokenFixture:
            def __init__(self, *args): pass
            def start(self): raise original
            def close(self): raise OSError("fixture cleanup failed")
        adapter = SimulatorTransport()
        with patch("pi.simulator.ProtocolSimulator", BrokenFixture):
            with self.assertRaises(RuntimeError) as caught:
                adapter.open(threading.Event())
        self.assertIs(caught.exception, original)
        self.assertTrue(adapter.cleanup_errors)
