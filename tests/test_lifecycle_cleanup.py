"""Deterministic ownership regressions for delayed output and PTY backpressure."""
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from pi.app import arguments
from pi.engine import State
from pi.protocol import binary_request, encode
from pi.simulator import ProtocolSimulator
from pi.transport import SerialWorker


class LifecycleCleanupTests(unittest.TestCase):
    def test_recovered_output_writer_releases_its_resources(self):
        entered, release = threading.Event(), threading.Event()
        with tempfile.TemporaryDirectory() as directory:
            args = arguments(["--quiet", "--log", "off"])
            args.run_dir = Path(directory)
            state, stop = State(), threading.Event()
            worker = SerialWorker(state, args, stop)
            original = worker.event_file

            class GatedFile:
                def write(self, text):
                    entered.set()
                    if not release.wait(10):
                        raise OSError("test release timed out")
                    return original.write(text)

                def flush(self):
                    return original.flush()

                def close(self):
                    return original.close()

            worker.event_file = GatedFile()
            worker.enqueue_event("test", "delayed output")
            stop.set()
            try:
                worker.start()
                self.assertTrue(entered.wait(1))
                worker.join(5)
                self.assertFalse(worker.is_alive())
                self.assertTrue(worker.output_thread.is_alive())
                release.set()
                worker.output_thread.join(2)
                self.assertFalse(worker.output_thread.is_alive())
                self.assertTrue(original.closed)
                self.assertIsNone(worker.log_handler.stream)
                self.assertNotIn(worker.log_handler, worker.logger.handlers)
                self.assertIsNone(state.event_sink)
            finally:
                release.set()
                worker.output_thread.join(2)
                original.close()
                worker.log_handler.close()
                worker.logger.removeHandler(worker.log_handler)
                state.event_sink = None

    def test_simulator_cancels_while_peer_does_not_read(self):
        fixture = ProtocolSimulator(threading.Event())
        writing = threading.Event()
        actual_write = fixture.write_output

        def observed_write(data):
            writing.set()
            return actual_write(data)

        try:
            fixture.text(encode("H,3,00000001,B,460800,42"))
            # Saturate only the device-to-host direction before starting.
            os.set_blocking(fixture.master, False)
            while True:
                try:
                    os.write(fixture.master, b"x" * 4096)
                except BlockingIOError:
                    break
            os.set_blocking(fixture.master, False)
            os.write(fixture.slave, binary_request(1, 1) * 600)
            with patch.object(fixture, "write_output", side_effect=observed_write):
                fixture.start()
                self.assertTrue(writing.wait(2))
                fixture.close()
            self.assertFalse(fixture.thread.is_alive())
            self.assertTrue(fixture.closed)
            for fd in (fixture.master, fixture.slave):
                with self.assertRaises(OSError):
                    os.fstat(fd)
        finally:
            fixture.stop.set()
            # The unfixed implementation requires draining the peer for cleanup.
            if not fixture.closed:
                os.set_blocking(fixture.slave, False)
                for _ in range(300):
                    if not fixture.thread.is_alive():
                        break
                    try:
                        os.read(fixture.slave, 65536)
                    except BlockingIOError:
                        pass
                    fixture.thread.join(.01)
                fixture.close()

class StartupCleanupTests(unittest.TestCase):
    def test_worker_start_failure_closes_prepared_outputs_and_server(self):
        from pi import app
        workers = []

        def make_worker(*args):
            worker = SerialWorker(*args)
            worker.start = lambda: (_ for _ in ()).throw(RuntimeError("thread start failed"))
            workers.append(worker)
            return worker

        with tempfile.TemporaryDirectory() as directory:
            server = unittest.mock.Mock()
            try:
                with patch.object(app, "SerialWorker", side_effect=make_worker), patch.object(app, "ThreadingHTTPServer", return_value=server), patch.object(app, "health_loop"), patch.object(app.signal, "signal"), patch("builtins.print"):
                    with self.assertRaisesRegex(RuntimeError, "thread start failed"):
                        app.main(["--board-profile", "1", "--out", directory])
                self.assertTrue(workers[0].event_file.closed)
                self.assertIsNone(workers[0].log_handler.stream)
                server.server_close.assert_called_once()
            finally:
                for worker in workers:
                    worker.close_outputs()
