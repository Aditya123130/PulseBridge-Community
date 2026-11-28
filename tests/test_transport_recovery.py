"""Deterministic connection-state tests; serial endpoints are explicit mocks."""
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from pi.app import arguments
from pi.engine import State
from pi.transport import SerialWorker, health_loop


class TransportRecovery(unittest.TestCase):
    def test_three_timeouts_close_connection_before_reopen_and_stop(self):
        with tempfile.TemporaryDirectory() as directory:
            args = arguments(["--quiet", "--log", "off", "--rate", "0", "--warmup-rate", "0"])
            args.run_dir = Path(directory)
            state, stop = State(), threading.Event()
            worker = SerialWorker(state, args, stop)
            first, second = Mock(is_open=True), Mock(is_open=True)
            opened = []
            def connect(*args):
                if opened:
                    first.close.assert_called_once()
                    stop.set()
                    return second
                opened.append(first)
                return first
            with patch("pi.transport.choose_port", return_value="/dev/mock"), patch("pi.transport.open_connection", side_effect=connect) as opening, patch("pi.transport.ports", return_value=[]), patch.object(stop, "wait", side_effect=lambda timeout: stop.is_set()), patch.object(worker, "negotiate"), patch.object(worker, "exchange", return_value=None) as exchange:
                worker.start()
                worker.join(3)
            self.assertFalse(worker.is_alive())
            self.assertEqual(exchange.call_count, 3)
            self.assertEqual(opening.call_count, 2)
            first.close.assert_called_once()
            second.close.assert_called_once()
            self.assertEqual(state.errors["io_errors"], 1)
            self.assertEqual(state.connections, 1)
            self.assertIsNone(state.event_sink)
            records = [json.loads(line) for line in (Path(directory)/"events.jsonl").read_text().splitlines()]
            self.assertTrue(any("Three consecutive" in record["message"] for record in records))

    def test_repeated_open_failure_never_fabricates_rows(self):
        with tempfile.TemporaryDirectory() as directory:
            args = arguments(["--quiet", "--log", "off"])
            args.run_dir = Path(directory)
            state, stop = State(), threading.Event()
            worker = SerialWorker(state, args, stop)
            def fail(*args):
                stop.set()
                raise OSError("missing device")
            with patch("pi.transport.choose_port", side_effect=fail):
                worker.start()
                worker.join(2)
            self.assertFalse(worker.is_alive())
            self.assertEqual(state.total, 0)
            self.assertEqual(state.connections, 0)
            self.assertEqual(state.link, "HARDWARE DISCONNECTED")
            self.assertTrue(worker.event_file.closed)

    def test_health_sampling_and_missing_platform_tools_are_nonfatal(self):
        for output, expected in (("throttled=0x1", "UNDERVOLTAGE NOW"), ("throttled=0x0", "OK"), (None, "UNKNOWN")):
            with self.subTest(output=output):
                state, stop = State(), threading.Event()
                def sampled(timeout):
                    stop.set()
                    return True
                command = Mock(stdout=output)
                side_effect = OSError("tool unavailable") if output is None else None
                with patch("pi.transport.subprocess.run", return_value=command, side_effect=side_effect), patch("builtins.open", side_effect=OSError("no thermal sensor")), patch.object(stop, "wait", side_effect=sampled):
                    health_loop(state, stop)
                self.assertEqual(state.health["power"], expected)
                self.assertEqual(len(state.health_samples), 1)
