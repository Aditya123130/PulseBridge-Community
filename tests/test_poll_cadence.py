"""Connection health follows the active polling cadence, without wall-clock sleeps."""
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from pi.app import arguments
from pi.engine import State
from pi.protocol import encode, parse_response
from pi.transport import SerialWorker


class PollCadenceTests(unittest.TestCase):
    def observe_cadence(self, warmup_rate, rate, warmed):
        clock = [10.0]
        observed = {}
        with tempfile.TemporaryDirectory() as directory, patch(
            "pi.transport.time.monotonic", side_effect=lambda: clock[0]
        ):
            args = arguments(["--quiet", "--log", "off", "--rate", str(rate),
                              "--warmup-rate", str(warmup_rate)])
            args.run_dir = Path(directory)
            state, stop = State(), threading.Event()
            state.connection_kind = "software_fixture"
            worker = SerialWorker(state, args, stop)
            connection = Mock(is_open=True)
            if warmed:
                for window in worker.analyzer.windows.values():
                    for _ in range(128):
                        window.append(0.0)
            row = parse_response(encode("D,3,00000001,1,00000001,1,1,0,25,1,0"))
            row.update(worker.analyzer.process(row["symbol"], row["movement_pct"]))
            row["latency_us"] = 10.0

            def wait(timeout):
                if state.total and not observed:
                    observed["wait"] = timeout
                    observed["stale_seconds"] = state.stale_seconds
                    clock[0] += 2.0
                    observed["status"] = state.snapshot()["status"]
                    stop.set()
                return stop.is_set()

            with patch("pi.transport.choose_port", return_value="/dev/mock"), patch(
                "pi.transport.open_connection", return_value=connection
            ), patch("pi.transport.ports", return_value=[]), patch.object(
                worker, "negotiate"
            ), patch.object(worker, "exchange", return_value=row), patch.object(
                stop, "wait", side_effect=wait
            ):
                worker.run()
            connection.close.assert_called_once()
            self.assertTrue(worker.outputs_closed)
            self.assertEqual(state.total, 1)
            self.assertTrue(observed, "The worker must reach its actual polling wait")
        return observed

    def test_slow_warmup_remains_connected_between_expected_polls(self):
        result = self.observe_cadence(0.1, 200, False)
        self.assertAlmostEqual(result["wait"], 10.0)
        self.assertEqual(result["stale_seconds"], 20.0)
        self.assertEqual(result["status"], "SIMULATED")

    def test_fast_warmup_does_not_inherit_slow_steady_state_grace(self):
        result = self.observe_cadence(200, 0.1, False)
        self.assertAlmostEqual(result["wait"], 0.005)
        self.assertEqual(result["stale_seconds"], 1.5)
        self.assertEqual(result["status"], "HARDWARE DISCONNECTED")

    def test_completed_warmup_restores_fast_steady_state_detection(self):
        result = self.observe_cadence(0.1, 200, True)
        self.assertAlmostEqual(result["wait"], 0.005)
        self.assertEqual(result["stale_seconds"], 1.5)
        self.assertEqual(result["status"], "HARDWARE DISCONNECTED")

    def test_slow_steady_state_retains_its_expected_poll_grace(self):
        result = self.observe_cadence(200, 0.1, True)
        self.assertAlmostEqual(result["wait"], 10.0)
        self.assertEqual(result["stale_seconds"], 20.0)
        self.assertEqual(result["status"], "SIMULATED")
