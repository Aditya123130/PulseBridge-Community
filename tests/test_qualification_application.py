"""Application qualification through real sockets, PTYs and bounded failure injection."""
import contextlib
import io
import json
from pathlib import Path
import socket
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from pi import app, doctor, recording, http_server, software_benchmark
from pi.engine import State
from pi.protocol import encode
from pi.simulator import ProtocolSimulator


def free_port():
    with socket.socket() as connection:
        connection.bind(("127.0.0.1", 0))
        return connection.getsockname()[1]


class ApplicationQualificationTests(unittest.TestCase):
    def test_dashboard_routes_favicon_and_http09(self):
        handled = []
        base = app.handler_for(State())
        class Handler(base):
            def do_GET(self):
                handled.append(self.path)
                super().do_GET()
        server = http_server.DashboardServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .01})
        thread.start()
        try:
            for raw, code in ((b"GET /favicon.ico HTTP/1.0\r\n\r\n", 204),
                              (b"GET /style.css HTTP/1.0\r\n\r\n", 200),
                              (b"GET /index.html HTTP/1.0\r\n\r\n", 200),
                              (b"GET /\r\n", 400),
                              (b"GET / HTTP/invalid\r\n\r\n", 400)):
                with socket.create_connection(server.server_address, timeout=2) as client:
                    client.sendall(raw)
                    reply = b""
                    while data := client.recv(65536):
                        reply += data
                    if raw == b"GET /\r\n" and sys.version_info < (3, 13):
                        # Older BaseHTTPRequestHandler suppresses responses when
                        # its parsed request_version remains HTTP/0.9.
                        self.assertEqual(reply, b"")
                    elif raw == b"GET / HTTP/invalid\r\n\r\n" and sys.version_info < (3, 13):
                        self.assertIn(b"Error code: 400", reply)
                    else:
                        self.assertIn(f" {code} ".encode(), reply)
                    if code == 400:
                        self.assertNotIn(b"PulseBridge", reply)
                        self.assertNotIn(b"<script", reply)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(2)
        self.assertFalse(thread.is_alive())
        self.assertEqual(handled, ["/favicon.ico", "/style.css", "/index.html"])

    def test_argument_boundaries_and_empty_discovery(self):
        with patch.object(app, "ports", return_value=[]), patch.object(app, "SerialWorker") as worker:
            with contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(app.main(["--list-ports"]), 0)
            self.assertIn("No serial ports", output.getvalue())
            worker.assert_not_called()
        for name in ("rate", "warmup-rate", "threshold", "timeout", "boot-wait",
                     "http-port", "seconds", "target-us"):
            with self.subTest(name=name), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit):
                    app.arguments(["--" + name, "-1"])

    def test_missing_history_and_real_busy_port_fail(self):
        with tempfile.TemporaryDirectory() as temp:
            with contextlib.redirect_stderr(io.StringIO()) as output:
                self.assertEqual(app.main(["--board-profile", "1", "--history",
                                           str(Path(temp) / "missing"), "--out", temp]), 2)
            self.assertIn("Startup error", output.getvalue())
            with socket.socket() as occupied:
                occupied.bind(("127.0.0.1", 0))
                occupied.listen()
                with contextlib.redirect_stderr(io.StringIO()) as output:
                    self.assertEqual(app.main(["--board-profile", "1", "--out", temp,
                                               "--http-port", str(occupied.getsockname()[1])]), 2)
            self.assertIn("could not bind", output.getvalue())

    def test_worker_initialization_failure_releases_real_server(self):
        port = free_port()
        with tempfile.TemporaryDirectory() as temp, patch.object(app, "SerialWorker", side_effect=OSError("disk denied")):
            with contextlib.redirect_stderr(io.StringIO()) as error:
                self.assertEqual(app.main(["--board-profile", "1", "--out", temp, "--http-port", str(port)]), 2)
            self.assertIn("disk denied", error.getvalue())
        with socket.socket() as connection:
            connection.bind(("127.0.0.1", port))

    def test_real_sample_then_signal_preserves_success_and_reports_summary_failure(self):
        fixture = ProtocolSimulator(threading.Event())
        callbacks = {}
        actual_add, actual_write = State.add, Path.write_text
        def add(state, row, histories):
            actual_add(state, row, histories)
            callbacks[app.signal.SIGTERM]()
        def write(path, *args, **kwargs):
            if path.name == "summary.json":
                raise OSError("summary disk full")
            return actual_write(path, *args, **kwargs)
        try:
            port = fixture.start()
            with tempfile.TemporaryDirectory() as temp, patch.object(State, "add", add), patch.object(app.signal, "signal", side_effect=lambda signum, handler: callbacks.update({signum: handler})), patch.object(Path, "write_text", write):
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as error:
                    result = app.main(["--board-profile", "1", "--port", port, "--out", temp,
                                       "--http-port", str(free_port()), "--boot-wait", "0",
                                       "--quiet", "--log", "off"], software_fixture=True)
                self.assertEqual(result, 0)
                self.assertIn("Could not save summary", error.getvalue())
        finally:
            fixture.close()


class DoctorQualificationTests(unittest.TestCase):
    def test_real_pty_probe_and_valid_stats_after_invalid_frame(self):
        class StatsFixture(ProtocolSimulator):
            def text(self, line):
                if line.strip() == b"STATS":
                    return encode("S,3,INVALID") + encode("S,3,53494D33,0,0,0,0,0,1,0")
                return super().text(line)
        fixture = StatsFixture(threading.Event())
        try:
            port = fixture.start()
            with contextlib.redirect_stdout(io.StringIO()) as output:
                result = doctor.main(["--board-profile", "1", "--port", port, "--probe"])
            self.assertEqual(result, 0)
            self.assertIn("Device counters:", output.getvalue())
            self.assertIn("SYNTHETIC", output.getvalue())
        finally:
            fixture.close()

    def test_silent_poll_failure_and_no_probe_success(self):
        class SilentFixture(ProtocolSimulator):
            def reply(self, nonce, request):
                return b""
        fixture = SilentFixture(threading.Event())
        try:
            port = fixture.start()
            with contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(doctor.main(["--board-profile", "1", "--port", port]), 0)
                self.assertEqual(doctor.main(["--board-profile", "1", "--port", port, "--probe"]), 1)
            self.assertIn("No valid matching response", output.getvalue())
        finally:
            fixture.close()

    def test_permission_failure_does_not_probe(self):
        with patch.object(doctor, "choose_port", return_value="/dev/denied"), patch.object(doctor.os, "access", return_value=False), patch.object(doctor, "open_connection") as opener:
            with contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(doctor.main(["--board-profile", "1", "--probe"]), 1)
            self.assertIn("dialout", output.getvalue())
            opener.assert_not_called()


class RecordingQualificationTests(unittest.TestCase):
    def test_invalid_capacity_and_failed_thread_start_close_file(self):
        with tempfile.TemporaryDirectory() as temp:
            for value in (0, -1, True, 1.5):
                with self.subTest(value=value), self.assertRaises(ValueError):
                    recording.TraceRecorder(Path(temp) / "invalid", value)
            streams = []
            actual_open = Path.open
            def track(path, *args, **kwargs):
                stream = actual_open(path, *args, **kwargs)
                streams.append(stream)
                return stream
            with patch.object(Path, "open", track), patch.object(threading.Thread, "start", side_effect=RuntimeError("no thread")):
                with self.assertRaisesRegex(RuntimeError, "no thread"):
                    recording.TraceRecorder(Path(temp) / "trace")
            self.assertTrue(streams[0].closed)

    def test_disk_failure_counts_all_queued_records_and_close_failure(self):
        entered, release = threading.Event(), threading.Event()
        with tempfile.TemporaryDirectory() as temp:
            recorder = recording.TraceRecorder(Path(temp) / "trace")
            actual_file = recorder._file
            class FailedDisk:
                def write(self, text):
                    entered.set()
                    if not release.wait(2):
                        raise RuntimeError("test barrier expired")
                    raise OSError("disk full")
                def flush(self):
                    return None
                def close(self):
                    actual_file.close()
                    raise OSError("close failed")
            recorder._file = FailedDisk()
            try:
                recorder.add({"index": 1})
                self.assertTrue(entered.wait(1))
                recorder.add({"index": 2})
                release.set()
                recorder.close()
                telemetry = recorder.telemetry()
                self.assertEqual((telemetry["written"], telemetry["dropped"], telemetry["pending"]), (0, 2, 0))
                with self.subTest(failure="primary"):
                    self.assertEqual(telemetry["error"], "disk full")
                with self.subTest(failure="cleanup"):
                    self.assertEqual(telemetry.get("cleanup_error"), "close failed")
                self.assertTrue(actual_file.closed)
            finally:
                release.set()
                recorder.close()

    def test_incomplete_shutdown_is_observable_until_writer_recovers(self):
        entered, release = threading.Event(), threading.Event()
        with tempfile.TemporaryDirectory() as temp:
            recorder = recording.TraceRecorder(Path(temp) / "trace")
            write = recorder._write
            def blocked(data):
                entered.set()
                if not release.wait(2):
                    raise RuntimeError("test barrier expired")
                write(data)
            try:
                with patch.object(recorder, "_write", side_effect=blocked):
                    recorder.add({"index": 1})
                    self.assertTrue(entered.wait(1))
                    join = recorder._thread.join
                    with patch.object(recorder._thread, "join", side_effect=lambda timeout: join(.01)):
                        recorder.close()
                    self.assertIn("did not drain", recorder.telemetry()["error"])
                    release.set()
                    join(1)
                self.assertFalse(recorder._thread.is_alive())
                self.assertTrue(recorder._file.closed)
            finally:
                release.set()
                recorder.close()


class BenchmarkQualificationTests(unittest.TestCase):
    def test_profile_file_real_measurements_and_invalid_bounds(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            with contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(software_benchmark.main(["--out", str(path / "result.json"),
                                "--profile-output", str(path / "profile"), "--samples", "100", "--repeats", "1"]), 0)
            report = json.loads(output.getvalue())
            self.assertFalse(report["physical_hardware_tested"])
            self.assertGreater((path / "profile").stat().st_size, 0)
            self.assertEqual(report["measurements"]["binary_parser"]["samples_per_repeat"], 100)
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                software_benchmark.main(["--out", str(path / "bad"), "--samples", "99"])

    def test_corrupt_parser_benchmark_fails_without_result_file(self):
        with tempfile.TemporaryDirectory() as temp:
            with patch.object(software_benchmark.BinaryFrames, "feed", return_value=([], {})):
                with self.assertRaisesRegex(ValueError, "Parser benchmark"):
                    software_benchmark.run(Path(temp) / "result", samples=1, repeats=1)
            self.assertFalse((Path(temp) / "result").exists())


class FailureBoundaryQualificationTests(unittest.TestCase):
    def test_worker_exit_is_failure_and_prestart_abort_cleans_listening_socket(self):
        actual_worker = app.SerialWorker
        def stopped_worker(*args):
            worker = actual_worker(*args)
            def run():
                worker.state.error("io_errors", "injected receiver failure")
                worker.state.status("HARDWARE DISCONNECTED", "injected receiver failure")
                worker.close_outputs()
            worker.run = run
            return worker
        with tempfile.TemporaryDirectory() as temp:
            with patch.object(app, "SerialWorker", side_effect=stopped_worker), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as error:
                result = app.main(["--board-profile", "1", "--out", temp, "--http-port", str(free_port())])
            self.assertEqual(result, 1)
            self.assertIn("Receiver exited", error.getvalue())
            summary = json.loads(next(Path(temp).glob("*/summary.json")).read_text())
            self.assertEqual(summary["exit_code"], 1)
            self.assertEqual(summary["total"], 0)
        port = free_port()
        actual_signal = app.signal.signal
        first = [True]
        def failed_signal(signum, handler):
            if first[0]:
                first[0] = False
                raise RuntimeError("signal setup failed")
            return actual_signal(signum, handler)
        with tempfile.TemporaryDirectory() as temp, patch.object(app.signal, "signal", side_effect=failed_signal), contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(RuntimeError, "signal setup failed"):
                app.main(["--board-profile", "1", "--out", temp, "--http-port", str(port)])
        with socket.socket() as connection:
            connection.bind(("127.0.0.1", port))

    def test_required_profile_rejected_before_runtime_start(self):
        with patch.object(app, "SerialWorker") as constructor:
            with self.assertRaisesRegex(SystemExit, "board-profile"):
                app.main([])
            constructor.assert_not_called()

    def test_source_script_entrypoints_and_missing_serial_dependency(self):
        import builtins
        import runpy
        import sys
        root = Path(__file__).resolve().parents[1]
        with patch.object(sys, "path", [str(root / "pi")] + sys.path), contextlib.redirect_stdout(io.StringIO()):
            with patch.object(sys, "argv", [str(root / "pi/app.py"), "--list-ports"]):
                with self.assertRaises(SystemExit) as result:
                    runpy.run_path(str(root / "pi/app.py"), run_name="__main__")
                self.assertEqual(result.exception.code, 0)
            with patch.object(sys, "argv", [str(root / "pi/doctor.py"), "--board-profile", "1", "--port", "/dev/null"]):
                with self.assertRaises(SystemExit) as result:
                    runpy.run_path(str(root / "pi/doctor.py"), run_name="__main__")
                self.assertEqual(result.exception.code, 0)
            actual_import = builtins.__import__
            def no_serial(name, *args, **kwargs):
                if name == "serial":
                    raise ImportError("pyserial unavailable")
                return actual_import(name, *args, **kwargs)
            with patch.object(builtins, "__import__", side_effect=no_serial):
                with self.assertRaisesRegex(SystemExit, "Missing pySerial"):
                    runpy.run_path(str(root / "pi/app.py"), run_name="__main__")

    def test_dashboard_rejects_invalid_admission_and_closing_connections(self):
        server = http_server.DashboardServer(("127.0.0.1", 0), app.handler_for(State()))
        try:
            with self.assertRaises(TypeError):
                server.process_request((b"invalid", None), ("127.0.0.1", 0))
            with self.assertRaises(TypeError):
                server.process_request_thread((b"invalid", None), ("127.0.0.1", 0))
            server.server_close()
            left, right = socket.socketpair()
            try:
                server.process_request(left, ("127.0.0.1", 0))
                self.assertEqual(right.recv(1), b"")
                self.assertEqual(server.telemetry()["active"], 0)
            finally:
                left.close()
                right.close()
        finally:
            server.server_close()

    def test_failed_dashboard_thread_start_releases_socket_and_worker_slot(self):
        server = http_server.DashboardServer(("127.0.0.1", 0), app.handler_for(State()), max_workers=1)
        left, right = socket.socketpair()
        try:
            with patch.object(threading.Thread, "start", side_effect=RuntimeError("thread unavailable")):
                with self.assertRaisesRegex(RuntimeError, "thread unavailable"):
                    server.process_request(left, ("127.0.0.1", 0))
            self.assertEqual(server.telemetry()["active"], 0)
            self.assertTrue(server._slots.acquire(blocking=False))
            server._slots.release()
            server._release(left)
            self.assertEqual(right.recv(1), b"")
        finally:
            left.close()
            right.close()
            server.server_close()

    def test_dashboard_error_response_can_fail_without_leaking_handler(self):
        class DisconnectedErrorHandler(http_server.LimitedRequestHandler):
            def send_error(self, *args, **kwargs):
                raise BrokenPipeError("peer disappeared")
        for request in (b"GET /" + b"x" * 5000 + b" HTTP/1.0\r\n\r\n",
                        b"GARBAGE\r\n"):
            left, right = socket.socketpair()
            try:
                right.sendall(request)
                right.shutdown(socket.SHUT_WR)
                DisconnectedErrorHandler(left, ("127.0.0.1", 0), None)
            finally:
                left.close()
                right.close()

    def test_server_close_tolerates_already_closed_active_socket(self):
        server = http_server.DashboardServer(("127.0.0.1", 0), app.handler_for(State()))
        left, right = socket.socketpair()
        with server._condition:
            server._active.add(left)
        left.close()
        actual = server._condition.wait_for
        def released(predicate, timeout):
            server._active.clear()
            return actual(predicate, timeout)
        try:
            with patch.object(server._condition, "wait_for", side_effect=released):
                server.server_close()
            self.assertFalse(server.telemetry()["shutdown_incomplete"])
        finally:
            right.close()
            server.server_close()


class RecordingCloseOnlyQualificationTests(unittest.TestCase):
    def test_close_only_failure_remains_visible_without_primary_write_failure(self):
        with tempfile.TemporaryDirectory() as temp:
            recorder = recording.TraceRecorder(Path(temp) / "trace")
            original_file = recorder._file
            class CloseFailedFile:
                def write(self, data):
                    return original_file.write(data)
                def flush(self):
                    return original_file.flush()
                def close(self):
                    original_file.close()
                    raise OSError("close only failure")
            recorder._file = CloseFailedFile()
            self.assertTrue(recorder.add({"index": 1}))
            recorder.close()
            telemetry = recorder.telemetry()
            self.assertEqual(telemetry["written"], 1)
            self.assertEqual(telemetry["error"], "close only failure")
            self.assertEqual(telemetry.get("cleanup_error"), "close only failure")
            self.assertTrue(original_file.closed)


class RemainingApplicationQualificationTests(unittest.TestCase):
    def test_snapshot_timeout_drops_connection_and_releases_request_worker(self):
        state = State()
        with patch.object(state, "snapshot", side_effect=TimeoutError("snapshot deadline")):
            server = http_server.DashboardServer(("127.0.0.1", 0), app.handler_for(state))
            thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .01})
            thread.start()
            try:
                with socket.create_connection(server.server_address, timeout=2) as client:
                    client.sendall(b"GET /api/state HTTP/1.0\r\n\r\n")
                    self.assertEqual(client.recv(65536), b"")
                with server._condition:
                    self.assertTrue(server._condition.wait_for(lambda: not server._active, 1))
            finally:
                server.shutdown()
                server.server_close()
                thread.join(2)
        self.assertFalse(thread.is_alive())

    def test_doctor_invalid_stats_timeout_is_success_after_valid_sample(self):
        class NoStatsFixture(ProtocolSimulator):
            def text(self, line):
                if line.strip() == b"STATS":
                    return encode("S,3,INVALID")
                return super().text(line)
        fixture = NoStatsFixture(threading.Event())
        try:
            port = fixture.start()
            with contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(doctor.main(["--board-profile", "1", "--port", port, "--probe"]), 0)
            self.assertIn("PASS physical serial response", output.getvalue())
            self.assertNotIn("Device counters:", output.getvalue())
        finally:
            fixture.close()

    def test_doctor_binary_profile_probe_skips_ascii_statistics(self):
        fixture = ProtocolSimulator(threading.Event())
        try:
            port = fixture.start()
            with contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(doctor.main(["--board-profile", "1", "--port", port, "--profile", "fast", "--baud", "460800", "--probe"]), 0)
            self.assertIn("Selected firmware profile:", output.getvalue())
            self.assertNotIn("Device counters:", output.getvalue())
        finally:
            fixture.close()

    def test_nonprofiled_benchmark_writes_valid_result(self):
        with tempfile.TemporaryDirectory() as temp, contextlib.redirect_stdout(io.StringIO()) as output:
            result = Path(temp) / "benchmark.json"
            self.assertEqual(software_benchmark.main(["--out", str(result), "--samples", "100", "--repeats", "1"]), 0)
            self.assertEqual(json.loads(output.getvalue()), json.loads(result.read_text()))
