"""Community reliability regressions; no physical hardware required."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pi"))
from app import arguments
from engine import Analyzer, State
from protocol import encode, parse_response
from simulator import ProtocolSimulator
from transport import SerialWorker, open_connection


def row():
    value = parse_response(encode("D,3,00000001,1,00000001,1,1,0,25,1,0"))
    value.update(Analyzer().process(value["symbol"], value["movement_pct"]))
    value["latency_us"] = 10.
    return value


class ResourceTests(unittest.TestCase):
    def test_failed_serial_open_closes_partially_created_connection(self):
        connection = Mock()
        connection.open.side_effect = OSError("denied")
        with patch("transport.serial.Serial", return_value=connection):
            with self.assertRaises(OSError):
                open_connection("/dev/test", .1)
        connection.close.assert_called_once()

    def test_failed_worker_logger_creation_closes_event_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            args = arguments(["--quiet"])
            args.run_dir = Path(tmp)
            state = State()
            with patch("transport.EvidenceHandler", side_effect=OSError("disk failure")):
                with self.assertRaises(OSError):
                    SerialWorker(state, args, threading.Event())
            self.assertIsNone(state.event_sink)
            # Linux permits unlinking open files; inspect descriptors instead.
            for fd in Path("/proc/self/fd").iterdir():
                try:
                    target = os.readlink(fd)
                except OSError:
                    continue
                self.assertNotEqual(target, str(Path(tmp) / "events.jsonl"))

    def test_simulator_close_before_start_and_repeated_close(self):
        fixture = ProtocolSimulator(threading.Event())
        try:
            fixture.close()
            fixture.close()
        finally:
            for fd in (fixture.master, fixture.slave):
                try:
                    os.close(fd)
                except OSError:
                    pass

    def test_simulator_rejects_crc_valid_invalid_mode(self):
        fixture = ProtocolSimulator(threading.Event())
        try:
            self.assertEqual(fixture.text(encode("H,3,00000001,X,115200,42")), b"")
            self.assertFalse(fixture.active)
        finally:
            os.close(fixture.master)
            os.close(fixture.slave)


    def test_simulator_duplicate_refreshes_idle_without_new_sequence(self):
        fixture = ProtocolSimulator(threading.Event())
        try:
            with patch("simulator.time.monotonic", return_value=1):
                fixture.text(encode("H,3,00000001,A,115200,42"))
                first = fixture.reply(1, 1)
            with patch("simulator.time.monotonic", return_value=2.5):
                self.assertEqual(fixture.reply(1, 1), first)
                self.assertEqual(fixture.last, 2.5)
                self.assertEqual(fixture.seq, 1)
        finally:
            os.close(fixture.master)
            os.close(fixture.slave)

class StateTests(unittest.TestCase):
    def test_snapshot_does_not_expose_mutable_internal_rows(self):
        state = State()
        state.add(row(), {})
        snapshot = state.snapshot()
        snapshot["latest"][0]["symbol"] = "CHANGED"
        self.assertEqual(state.snapshot()["latest"][0]["symbol"], "RELIANCE")

    def test_quick_expires_old_rate_samples(self):
        state = State()
        with patch("engine.time.monotonic", return_value=state.started + 1):
            state.add(row(), {})
        with patch("engine.time.monotonic", return_value=state.started + 20):
            self.assertEqual(state.quick()["throughput"], 0)

    def test_statistical_populations_are_explicit(self):
        state = State()
        for _ in range(2005):
            state.add(row(), {})
        latency = state.snapshot()["latency"]
        self.assertEqual(latency["full_run_n"], 2005)
        self.assertEqual(latency["window_n"], 2000)
        self.assertEqual(latency["percentile_population"], "last_2000_accepted")


class CommunityToolsTests(unittest.TestCase):
    def test_public_tool_help_does_not_require_private_modules(self):
        for tool in ("software_benchmark", "queue_benchmark", "transport_run"):
            with self.subTest(tool=tool):
                result = subprocess.run([sys.executable, str(ROOT / "tools" / (tool + ".py")), "--help"],
                                        capture_output=True, text=True, timeout=10)
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_preflight_rejects_absent_private_modes(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = subprocess.run([sys.executable, str(ROOT / "tools/preflight.py"),
                                     "--mode", "kite", "--data-dir", tmp], capture_output=True, timeout=10)
            self.assertEqual(result.returncode, 2)


if __name__ == "__main__":
    unittest.main()


class ApplicationExitTests(unittest.TestCase):
    def test_disconnect_after_accepted_row_exits_nonzero(self):
        import app
        with tempfile.TemporaryDirectory() as tmp:
            args = arguments(["--board-profile", "1", "--seconds", ".001", "--out", tmp, "--quiet"])
            class FakeWorker:
                def __init__(self, state, *unused):
                    self.state, self.alive = state, True
                def start(self):
                    self.state.add(row(), {})
                    self.state.status("HARDWARE DISCONNECTED", "test unplug")
                def is_alive(self):
                    return self.alive
                def join(self, timeout):
                    self.alive = False
            server = Mock()
            with patch.object(app, "arguments", return_value=args), \
                 patch.object(app, "SerialWorker", FakeWorker), \
                 patch.object(app, "ThreadingHTTPServer", return_value=server), \
                 patch.object(app, "health_loop"), patch.object(app.signal, "signal"):
                self.assertEqual(app.main(), 1)
            summary = json.loads((args.run_dir / "summary.json").read_text())
            self.assertEqual(summary["final_acquisition_status"], "HARDWARE DISCONNECTED")


class ShutdownClassificationTests(unittest.TestCase):
    def test_intentional_drain_does_not_become_a_false_disconnect(self):
        import app
        with tempfile.TemporaryDirectory() as tmp:
            args = arguments(["--board-profile", "1", "--seconds", ".001", "--out", tmp, "--quiet"])
            class FakeWorker:
                def __init__(self, state, *unused):
                    self.state, self.alive = state, True
                def start(self):
                    self.state.add(row(), {})
                def is_alive(self):
                    return self.alive
                def join(self, timeout):
                    self.state.last_mono -= 10  # Model slow persistence after acquisition stops.
                    self.alive = False
            server = Mock()
            with patch.object(app, "arguments", return_value=args), \
                 patch.object(app, "SerialWorker", FakeWorker), \
                 patch.object(app, "ThreadingHTTPServer", return_value=server), \
                 patch.object(app, "health_loop"), patch.object(app.signal, "signal"):
                self.assertEqual(app.main(), 0)
            summary = json.loads((args.run_dir / "summary.json").read_text())
            self.assertEqual(summary["final_acquisition_status"], "CONNECTED")
