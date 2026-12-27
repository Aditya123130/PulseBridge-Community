"""Bounded localhost dashboard serving; no network lock enters acquisition."""
from collections.abc import Callable, Mapping
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import io
import socket
import threading
import time
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from _typeshed import ReadableBuffer


class RequestLimitError(ValueError):
    def __init__(self, code: int):
        super().__init__("HTTP request exceeds dashboard limits")
        self.code = code


class HeaderReader(io.BufferedIOBase):
    """One request, bounded header storage and an absolute wall-clock deadline."""
    def __init__(self, connection: socket.socket, deadline: float,
                 clock: Callable[[], float] = time.monotonic):
        self.connection = connection
        self.deadline = deadline
        self.clock = clock
        self.buffer = bytearray()
        self.used = self.lines = 0

    def readline(self, size: int | None = -1) -> bytes:
        bound = min(4096, size if size is not None and size >= 0 else 4096)
        while True:
            newline = self.buffer.find(b"\n")
            if newline >= 0:
                length = newline + 1
                if length > bound:
                    raise RequestLimitError(414 if self.lines == 0 else 431)
                line = bytes(self.buffer[:length])
                del self.buffer[:length]
                self.used += length
                self.lines += 1
                if self.used > 16384 or self.lines > 34:
                    raise RequestLimitError(431)
                return line
            if len(self.buffer) >= bound:
                raise RequestLimitError(414 if self.lines == 0 else 431)
            remaining = self.deadline - self.clock()
            if remaining <= 0:
                raise TimeoutError("HTTP header deadline expired")
            self.connection.settimeout(min(1., remaining))
            capacity = min(4096, 16385 - self.used - len(self.buffer))
            if capacity <= 0:
                raise RequestLimitError(431)
            chunk = self.connection.recv(capacity)
            if not chunk:
                result = bytes(self.buffer)
                self.buffer.clear()
                return result
            self.buffer.extend(chunk)

    def close(self) -> None:
        self.buffer.clear()
        super().close()


class ResponseWriter(io.BufferedIOBase):
    def __init__(self, connection: socket.socket):
        self.connection = connection
        self.deadline: float | None = None

    def write(self, data: "ReadableBuffer") -> int:
        if self.deadline is None:
            self.deadline = time.monotonic() + 2.
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("HTTP response deadline expired")
        self.connection.settimeout(min(1., remaining))
        self.connection.sendall(data)
        return memoryview(data).nbytes

    def flush(self) -> None:
        pass

    def close(self) -> None:
        super().close()


class LimitedRequestHandler(BaseHTTPRequestHandler):
    """HTTP/1.0 one-request connections; GET bodies are never read or trusted."""
    def setup(self) -> None:
        self.connection = self.request
        self.rfile = HeaderReader(self.connection, time.monotonic() + 2.)
        self.wfile = ResponseWriter(self.connection)

    def handle_one_request(self) -> None:
        self.requestline = ""
        self.request_version = "HTTP/1.0"
        self.command = ""
        try:
            super().handle_one_request()
        except RequestLimitError as exc:
            self.close_connection = True
            try:
                self.send_error(exc.code)
            except OSError:
                pass
        except (OSError, TimeoutError):
            self.close_connection = True

    def parse_request(self) -> bool:
        if not super().parse_request():
            return False
        if self.request_version == "HTTP/0.9":
            self.send_error(400, "HTTP/1.0 or later is required")
            return False
        if self.headers.get("Transfer-Encoding") is not None:
            self.send_error(400, "Transfer-Encoding is unsupported")
            return False
        lengths = self.headers.get_all("Content-Length", [])
        if lengths and (len(lengths) != 1 or lengths[0] != "0"):
            self.send_error(413, "Dashboard requests cannot have a body")
            return False
        self.close_connection = True
        return True


class SnapshotCache:
    """Single-flight serialization, at most ten generations/sec per server."""
    def __init__(self, producer: Callable[[], Mapping[str, object]],
                 clock: Callable[[], float] = time.monotonic):
        self._producer = producer
        self._clock = clock
        self._lock = threading.Lock()
        self._expires = 0.
        self._data = b""

    def get(self) -> bytes:
        with self._lock:
            if self._data and self._clock() < self._expires:
                return self._data
            data = json.dumps(self._producer(), allow_nan=False).encode("utf-8")
            if len(data) > 262144:
                raise ValueError("Dashboard snapshot exceeds 256 KiB")
            self._data = data
            self._expires = self._clock() + .1
            return data


class DashboardServer(ThreadingHTTPServer):
    """At most eight workers, bounded backlog, interruptible socket shutdown."""
    daemon_threads = True
    block_on_close = False
    request_queue_size = 8

    def __init__(self, server_address, handler, *, max_workers: int = 8):
        if isinstance(max_workers, bool) or not isinstance(max_workers, int) or not 1 <= max_workers <= 64:
            raise ValueError("max_workers must be 1..64")
        self._slots = threading.BoundedSemaphore(max_workers)
        self._condition = threading.Condition()
        self._active: set[socket.socket] = set()
        self._closing = False
        self._peak = self._rejected = 0
        self._shutdown_incomplete = False
        super().__init__(server_address, handler)

    def process_request(self, request: socket.socket | tuple[bytes, socket.socket], client_address) -> None:
        if not isinstance(request, socket.socket):
            raise TypeError("Dashboard requires a TCP socket")
        if not self._slots.acquire(blocking=False):
            with self._condition:
                self._rejected += 1
            self.shutdown_request(request)
            return
        with self._condition:
            if self._closing:
                self._slots.release()
                self.shutdown_request(request)
                return
            self._active.add(request)
            self._peak = max(self._peak, len(self._active))
        try:
            self._dispatch(request, client_address)
        except BaseException:
            self._release(request)
            self.shutdown_request(request)
            raise

    def _dispatch(self, request: socket.socket, client_address) -> None:
        """Hand an admitted connection to a thread that calls process_request_thread."""
        super().process_request(request, client_address)

    def process_request_thread(self, request: socket.socket | tuple[bytes, socket.socket], client_address) -> None:
        if not isinstance(request, socket.socket):
            raise TypeError("Dashboard requires a TCP socket")
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._release(request)

    def _release(self, request: socket.socket) -> None:
        with self._condition:
            if request in self._active:
                self._active.remove(request)
                self._slots.release()
            self._condition.notify_all()

    def telemetry(self) -> dict[str, int | bool]:
        with self._condition:
            return dict(active=len(self._active), peak=self._peak,
                        rejected=self._rejected, shutdown_incomplete=self._shutdown_incomplete)

    def server_close(self) -> None:
        with self._condition:
            self._closing = True
            connections = list(self._active)
        for connection in connections:
            try:
                connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        super().server_close()
        with self._condition:
            self._shutdown_incomplete = not self._condition.wait_for(lambda: not self._active, 2.)
