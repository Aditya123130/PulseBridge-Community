"""Adversarial localhost clients; real sockets, bounded waits, no hardware."""
import concurrent.futures
import json
from pathlib import Path
import socket
import sys
import threading
import time
import unittest
from unittest.mock import Mock, patch
from urllib.request import urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pi"))
from app import ThreadingHTTPServer, handler_for
from engine import State


class HttpLimits(unittest.TestCase):
    def setUp(self):
        self.before = set(threading.enumerate())
        self.state = State()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler_for(self.state))
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": .01})
        self.thread.start()
        self.clients = []

    def tearDown(self):
        for client in self.clients:
            client.close()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(2)
        self.assertFalse(self.thread.is_alive())

    def connect(self):
        client = socket.create_connection(self.server.server_address, timeout=2)
        client.settimeout(3)
        self.clients.append(client)
        return client

    def request(self, raw):
        client = self.connect()
        client.sendall(raw)
        result = b""
        while True:
            try:
                data = client.recv(65536)
            except ConnectionResetError:
                break
            if not data:
                return result
            result += data
        return result

    def test_concurrent_incomplete_connections_are_bounded(self):
        for _ in range(16):
            self.connect().sendall(b"GET /")
        # All accepts are offered before the barrier request; inspect active workers.
        # Socket reads are synchronized by EOF/timeout, not indefinite sleeps.
        deadline = time.monotonic() + .3
        while time.monotonic() < deadline:
            workers = [t for t in threading.enumerate()
                       if t not in self.before and "process_request_thread" in t.name]
            if len(workers) >= 8:
                break
            threading.Event().wait(.005)
        self.assertLessEqual(len(workers), 8)
        for client in self.clients:
            client.close()
        self.clients.clear()
        with self.server._condition:
            self.assertTrue(self.server._condition.wait_for(lambda: not self.server._active, 2))
        with urlopen("http://127.0.0.1:" + str(self.server.server_port) + "/api/state", timeout=3) as response:
            self.assertEqual(json.load(response)["total"], 0)

    def test_request_line_bound(self):
        reply = self.request(b"GET /" + b"x" * 5000 + b" HTTP/1.0\r\n\r\n")
        self.assertIn(b" 414 ", reply.split(b"\r\n")[0])

    def test_header_count_and_size_bounds(self):
        for headers in (b"X: a\r\n" * 40, b"X: " + b"x" * 5000 + b"\r\n",
                        (b"X: " + b"x" * 1000 + b"\r\n") * 20):
            with self.subTest(length=len(headers)):
                reply = self.request(b"GET / HTTP/1.0\r\n" + headers + b"\r\n")
                self.assertIn(b" 431 ", reply.split(b"\r\n")[0])

    def test_get_body_is_rejected_without_waiting_for_it(self):
        for header in (b"Content-Length: 999999\r\n", b"Transfer-Encoding: chunked\r\n"):
            reply = self.request(b"GET /api/state HTTP/1.0\r\n" + header + b"\r\n")
            self.assertIn(reply.split(b" ")[1], (b"400", b"413"))

    def test_snapshot_generation_is_shared_and_bounded(self):
        count = 0
        original = self.state.snapshot
        def counted():
            nonlocal count
            count += 1
            return original()
        with patch.object(self.state, "snapshot", side_effect=counted):
            self.server.RequestHandlerClass = handler_for(self.state)
            url = "http://127.0.0.1:" + str(self.server.server_port) + "/api/state"
            def get(_):
                with urlopen(url, timeout=3) as response:
                    return json.load(response)["total"]
            with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
                self.assertEqual(list(pool.map(get, range(12))), [0] * 12)
        self.assertGreater(count, 0)
        self.assertLessEqual(count, 4)

    def test_shutdown_interrupts_incomplete_clients(self):
        for _ in range(4):
            self.connect().sendall(b"GET /")
        started = time.monotonic()
        self.server.shutdown()
        self.server.server_close()
        self.assertLess(time.monotonic() - started, 3)
        self.assertEqual(self.server.telemetry()["active"], 0)

    def test_snapshot_failures_return_503_without_internal_details(self):
        with patch.object(self.state, "snapshot", side_effect=OSError("internal-path-not-for-client")):
            self.server.RequestHandlerClass = handler_for(self.state)
            reply = self.request(b"GET /api/state HTTP/1.0\r\n\r\n")
        self.assertIn(b" 503 ", reply.split(b"\r\n")[0])
        self.assertNotIn(b"internal-path-not-for-client", reply)

    def test_routes_and_unsupported_method_remain_safe(self):
        self.assertIn(b" 404 ", self.request(b"GET /../LICENSE HTTP/1.0\r\n\r\n").split(b"\r\n")[0])
        self.assertIn(b" 501 ", self.request(b"POST / HTTP/1.0\r\nContent-Length: 0\r\n\r\n").split(b"\r\n")[0])
        reply = self.request(b"GET /api/export HTTP/1.0\r\n\r\n")
        self.assertIn(b"Content-Disposition: attachment", reply)
        self.assertIn(b"Content-Security-Policy:", reply)


class DeadlineTests(unittest.TestCase):
    def test_cache_expiry_and_invalid_snapshots(self):
        from http_server import SnapshotCache
        clock = [0.]
        producer = Mock(return_value={"value": 1})
        cache = SnapshotCache(producer, clock=lambda: clock[0])
        self.assertEqual(json.loads(cache.get()), {"value": 1})
        clock[0] = .099
        self.assertEqual(json.loads(cache.get()), {"value": 1})
        producer.assert_called_once()
        clock[0] = .1
        producer.return_value = {"value": 2}
        self.assertEqual(json.loads(cache.get()), {"value": 2})
        self.assertEqual(producer.call_count, 2)
        for invalid in ({"value": float("nan")}, {"value": "x" * 262144}):
            with self.subTest(kind=type(invalid["value"]).__name__), self.assertRaises(ValueError):
                SnapshotCache(lambda: invalid).get()

    def test_response_deadline_cannot_be_extended_by_multiple_writes(self):
        from http_server import ResponseWriter
        connection = Mock()
        writer = ResponseWriter(connection)
        with patch("http_server.time.monotonic", side_effect=[0., 0., 3.]):
            self.assertEqual(writer.write(b"first"), 5)
            with self.assertRaises(TimeoutError):
                writer.write(b"late")
        connection.sendall.assert_called_once_with(b"first")
        self.assertLessEqual(connection.settimeout.call_args.args[0], 1.)

    def test_worker_limits_reject_invalid_configuration(self):
        for value in (False, 0, 65, 1.5):
            with self.subTest(value=value), self.assertRaises(ValueError):
                ThreadingHTTPServer(("127.0.0.1", 0), handler_for(State()), max_workers=value)

    def test_trickled_bytes_cannot_extend_absolute_deadline(self):
        from http_server import HeaderReader
        now = [0.]
        class SlowSocket:
            def settimeout(self, value):
                self.timeout = value
            def recv(self, count):
                now[0] += .3
                return b"x"
        reader = HeaderReader(SlowSocket(), deadline=1., clock=lambda: now[0])
        with self.assertRaises(TimeoutError):
            reader.readline(100)
        self.assertLessEqual(now[0], 1.3)


if __name__ == "__main__":
    unittest.main()
