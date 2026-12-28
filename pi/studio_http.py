"""Bounded, authenticated loopback HTTP boundary for PulseBridge Studio."""

from collections.abc import Mapping
import hmac
import json
import math
from pathlib import Path
import queue
import re
import socket
import threading
import time
from typing import Protocol

try:
    from .http_server import DashboardServer, HeaderReader, LimitedRequestHandler
    from .studio_models import StudioError, json_value
except ImportError:
    from http_server import DashboardServer, HeaderReader, LimitedRequestHandler
    from studio_models import StudioError, json_value

WORKERS = 8
SWEEP_PERIOD = 2.0
_REQUEST_LIMIT = 16384
_RESPONSE_LIMIT = 131072
_ACTIONS = frozenset(
    (
        "compare",
        "export_result",
        "inspect",
        "prepare",
        "start",
        "step",
        "pause",
        "resume",
        "read",
        "cancel",
        "close",
        "advance",
        "play",
        "logout",
        "connect",
        "connect_options",
        "disconnect",
        "record_start",
        "record_stop",
        "experiment_run",
        "experiment_result",
        "cancel_command",
    )
)
# RFC 9112: a method, one space, a target without spaces, one space, the version.
_REQUEST_LINE = re.compile(rb"([A-Za-z]{1,16}) ([\x21-\x7e]+) HTTP/1\.[0-9]\r?\n")
_VERSION = re.compile(rb" HTTP/([0-9]{1,4})\.[0-9]{1,4}\r?\n\Z")
# No folded line, no space before the colon and no control character but the tab.
_FIELD = re.compile(rb"([!#$%&'*+.^_`|~0-9A-Za-z-]+):[ \t]*([^\x00-\x08\x0a-\x1f\x7f]*?)\r?\n")
_STATIC = {
    "/": ("studio.html", "text/html"),
    "/studio": ("studio.html", "text/html"),
    "/studio.js": ("studio.js", "application/javascript"),
    "/studio.css": ("studio.css", "text/css"),
    **{
        f"/studio-{name}.js": (f"studio-{name}.js", "application/javascript")
        for name in ("common", "evidence", "plots", "runtime", "table")
    },
}
_CSP = "default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'"

_HEADERS = (
    f"Cache-Control: no-store\r\nContent-Security-Policy: {_CSP}\r\nX-Content-Type-Options: nosniff\r\n"
    "Referrer-Policy: no-referrer\r\nConnection: close\r\n"
)


class StudioBrokerInterface(Protocol):
    def open_session(self) -> Mapping[str, object]: ...
    def status(self, session_token: str, /, offset: int = 0) -> object: ...
    def runtime_view(
        self, session_token: str, /, after: int = 0, records: int | None = 0, timing: bool = True
    ) -> object: ...
    def act(
        self,
        session_token: str,
        request_id: str,
        action: str,
        arguments: dict[str, object],
        /,
    ) -> object: ...
    def sweep(self) -> None: ...
    def shutdown(self, timeout: float = 2) -> object: ...


def _object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key] = value
    return result


def _nonfinite(value: str) -> object:
    raise ValueError("Nonfinite JSON constant")


def _finite_float(value: str) -> float:
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("Nonfinite JSON number")
    return result


class StudioServer(DashboardServer):
    """Owns network workers and bounded broker cleanup, never the acquisition client."""

    def __init__(self, broker: StudioBrokerInterface, token: str, port: int = 0):
        if (
            not isinstance(token, str)
            or re.fullmatch(r"[A-Za-z0-9_-]{32,256}", token) is None
        ):
            raise ValueError("Studio requires a strong URL-safe operator token")
        if (
            isinstance(port, bool)
            or not isinstance(port, int)
            or not 0 <= port <= 65535
        ):
            raise ValueError("Studio port must be 0..65535")
        self.broker = broker
        self._operator_token = token
        self._broker_close_lock = threading.Lock()
        self._broker_closed = False
        self._cleanup_complete = False
        self._cleanup_busy = False
        self.cleanup_result: object = None
        self.maintenance_error: dict[str, str] | None = None
        self._work: queue.SimpleQueue = queue.SimpleQueue()
        self._workers: list[threading.Thread] = []
        self._waiting = 0  # Workers without a connection.
        super().__init__(("127.0.0.1", port), StudioHandler, max_workers=WORKERS)
        self.base_url = "http://127.0.0.1:" + str(self.server_port)

    def _dispatch(self, request, client_address) -> None:
        # An open page asks every second. A new thread for each request costs as much as its
        # answer, so a worker stays for the next one. There is at most one worker for each of
        # the eight places, and a connection gets here only when it has a place.
        with self._condition:
            if self._waiting:
                self._waiting -= 1
            elif len(self._workers) < WORKERS:
                worker = threading.Thread(
                    target=self._serve, name=f"studio-request-{len(self._workers)}", daemon=True
                )
                worker.start()
                self._workers.append(worker)
            # Else a worker has given back its place and comes for the next connection at once.
        self._work.put((request, client_address))

    def _serve(self) -> None:
        while (item := self._work.get()) is not None:
            self.process_request_thread(*item)
            del item  # A waiting worker holds nothing of the last request.
            with self._condition:
                self._waiting += 1

    def serve_forever(self, poll_interval: float = SWEEP_PERIOD) -> None:
        # A request wakes the server at once. The interval is only for the clean-up of pages
        # that went away, and each wake costs the idle server more than the clean-up does.
        super().serve_forever(poll_interval)

    def shutdown(self) -> None:
        """As the base class, but without waiting for the rest of the interval."""
        stopping = threading.Thread(target=super().shutdown, name="studio-shutdown", daemon=True)
        stopping.start()
        while stopping.is_alive():
            try:  # The server sees the request to stop before it accepts this connection.
                socket.create_connection(("127.0.0.1", self.server_port), timeout=0.1).close()
            except OSError:
                pass
            stopping.join(0.05)

    def service_actions(self) -> None:
        if self._broker_closed:
            return
        try:
            self.broker.sweep()
            self.maintenance_error = None
        except Exception:
            self.maintenance_error = {"code": "maintenance_failed"}

    def server_close(self) -> None:
        super().server_close()
        with self._condition:
            workers, self._workers = self._workers, []
        for _ in workers:
            self._work.put(None)
        deadline = time.monotonic() + 1
        for worker in workers:  # One that is stuck is a daemon and shows as shutdown_incomplete.
            worker.join(max(0, deadline - time.monotonic()))
        with self._broker_close_lock:
            if self._cleanup_complete or self._cleanup_busy:
                return
            self._broker_closed = True
            self._cleanup_busy = True
        try:
            self.cleanup_result = self.broker.shutdown(timeout=2)
        except Exception:
            self.cleanup_result = {
                "incomplete": True,
                "error": {"code": "cleanup_failed"},
            }
        finally:
            with self._broker_close_lock:
                self._cleanup_complete = (
                    isinstance(self.cleanup_result, dict)
                    and self.cleanup_result.get("incomplete") is False
                )
                self._cleanup_busy = False

    def handle_error(self, request, client_address) -> None:
        # Base socketserver prints raw exceptions; Studio intentionally has no request log.
        pass


class _Headers(dict[str, list[str]]):
    """The fields of one request under their names in small letters, with every value."""

    def all(self, name: str) -> list[str]:
        return self.get(name.lower(), [])

    def first(self, name: str) -> str | None:
        values = self.get(name.lower())
        return values[0] if values else None


class StudioHandler(LimitedRequestHandler):
    server: StudioServer
    raw_requestline: bytes
    fields = _Headers()  # Until a request line was read.

    def log_message(self, format: str, *args: object) -> None:
        pass

    def version_string(self) -> str:
        return "PulseBridgeStudio"

    def _send(
        self, status: int, payload: bytes, content_type: str = "application/json"
    ) -> None:
        # One write, so that a small answer is one packet and one system call.
        head = (
            f"HTTP/1.0 {status} {self.responses.get(status, ('Error',))[0]}\r\n"
            f"Server: {self.version_string()}\r\nDate: {self.date_time_string()}\r\n"
            f"Content-Type: {content_type}; charset=utf-8\r\nContent-Length: {len(payload)}\r\n{_HEADERS}\r\n"
        ).encode("ascii")
        self.wfile.write(head if self.command == "HEAD" else head + payload)

    def _error(self, status: int, code: str) -> None:
        scoped = self.fields.first("X-Studio-Session") or ""
        if (
            not isinstance(code, str)
            or re.fullmatch(r"[a-z][a-z0-9_]{0,63}", code) is None
            or self.server._operator_token in code
            or (scoped and scoped in code)
        ):
            code = "request_failed"
        if (
            isinstance(status, bool)
            or not isinstance(status, int)
            or not 400 <= status <= 599
        ):
            status = 503
        payload = json.dumps(
            {"schema_version": 1, "ok": False, "error": {"code": code}},
            separators=(",", ":"),
        ).encode()
        self._send(status, payload)

    def send_error(
        self, code: int, message: str | None = None, explain: str | None = None
    ) -> None:
        self.close_connection = True
        self._error(code, "malformed_request")

    def parse_request(self) -> bool:
        # Not the general parser of the standard library: that one is for e-mail, guesses what a
        # malformed header means and takes longer than the answer. This one refuses it.
        # The reader still bounds the lines, the bytes and the time.
        self.close_connection = True
        self.fields = headers = _Headers()
        line = _REQUEST_LINE.fullmatch(self.raw_requestline)
        if line is None:
            version = _VERSION.search(self.raw_requestline)
            self._error(505 if version and int(version[1]) >= 2 else 400, "malformed_request")
            return False
        self.command, self.path = line[1].decode("ascii"), line[2].decode("ascii")
        while (raw := self.rfile.readline()) not in (b"\r\n", b"\n"):
            part = _FIELD.fullmatch(raw)
            if part is None:  # Also a connection that ended before the empty line.
                self._error(400, "malformed_request")
                return False
            headers.setdefault(part[1].decode("ascii").lower(), []).append(part[2].decode("latin-1"))
        for field in (
            "Host",
            "Origin",
            "Authorization",
            "X-Studio-Session",
            "Content-Length",
            "Content-Type",
        ):
            if len(headers.all(field)) > 1:
                self._error(400, "duplicate_header")
                return False
        if headers.all("Transfer-Encoding"):
            self._error(400, "unsupported_transfer_encoding")
            return False
        if headers.first("Host") != "127.0.0.1:" + str(self.server.server_port):
            self._error(403, "host_rejected")
            return False
        origin = headers.first("Origin")
        if origin is not None and origin != self.server.base_url:
            self._error(403, "origin_rejected")
            return False
        if self.command == "POST" and origin is None:
            self._error(403, "origin_required")
            return False
        length = headers.first("Content-Length")
        if length is not None and re.fullmatch(r"0|[1-9][0-9]{0,5}", length) is None:
            self._error(400, "invalid_content_length")
            return False
        self._body_length = int(length or "0")
        if self._body_length > _REQUEST_LIMIT:
            self._error(413, "request_too_large")
            return False
        if self.command != "POST" and self._body_length:
            self._error(400, "unexpected_body")
            return False
        if self.command == "POST" and length is None:
            self._error(411, "content_length_required")
            return False
        return True

    def _authorized(self, scoped: bool) -> str | None:
        supplied = (self.fields.first("Authorization") or "").encode("utf-8")
        expected = ("Bearer " + self.server._operator_token).encode("ascii")
        if not hmac.compare_digest(supplied, expected):
            self._error(401, "authorization_required")
            return None
        session = self.fields.first("X-Studio-Session") or ""
        if scoped and (not session or len(session) > 256):
            self._error(401, "session_required")
            return None
        return session

    def _body(self) -> dict[str, object]:
        content_type = (self.fields.first("Content-Type") or "").lower().replace(" ", "")
        if content_type not in ("application/json", "application/json;charset=utf-8"):
            raise StudioError("json_required", 415)
        reader = self.rfile
        if not isinstance(reader, HeaderReader):
            raise StudioError("request_failed", 503)
        data = bytearray(reader.buffer[: self._body_length])
        del reader.buffer[: len(data)]
        while len(data) < self._body_length:
            remaining = reader.deadline - time.monotonic()
            if remaining <= 0:
                raise StudioError("request_timeout", 408)
            self.connection.settimeout(min(1.0, remaining))
            try:
                chunk = self.connection.recv(min(4096, self._body_length - len(data)))
            except (TimeoutError, OSError):
                raise StudioError("request_timeout", 408) from None
            if not chunk:
                raise StudioError("incomplete_body", 400)
            data.extend(chunk)
        try:
            value = json.loads(
                data.decode("utf-8"),
                object_pairs_hook=_object,
                parse_constant=_nonfinite,
                parse_float=_finite_float,
            )
        except (ValueError, UnicodeError, RecursionError):
            raise StudioError("invalid_json", 400) from None
        if not isinstance(value, dict):
            raise StudioError("invalid_schema", 400)
        return value

    def _success(
        self, value: object, session: str = "", *, opening: bool = False
    ) -> None:
        payload = json.dumps(
            {"schema_version": 1, "ok": True, "data": json_value(value)},
            allow_nan=False,
            separators=(",", ":"),
            ensure_ascii=True,
        ).encode("utf-8")
        if len(payload) > _RESPONSE_LIMIT:
            raise StudioError("response_too_large", 503)
        # Encode needles with JSON escaping, so Unicode escaping cannot bypass reflection checks.
        secrets = [self.server._operator_token]
        if session and not opening:
            secrets.append(session)
        if any(
            json.dumps(secret, ensure_ascii=True)[1:-1].encode() in payload
            for secret in secrets
        ):
            raise StudioError("response_rejected", 503)
        self._send(200, payload)

    def do_GET(self) -> None:
        try:
            if self.path in _STATIC:
                filename, mime = _STATIC[self.path]
                with (Path(__file__).parent / "static" / filename).open("rb") as source:
                    payload = source.read(_RESPONSE_LIMIT + 1)
                if len(payload) > _RESPONSE_LIMIT:
                    raise StudioError("response_too_large", 503)
                self._send(200, payload, mime)
                return
            path, separator, query = self.path.partition("?")
            if path not in ("/api/studio/v1/status", "/api/studio/v1/runtime"):
                raise StudioError("not_found", 404)
            session = self._authorized(True)
            if session is None:
                return
            if path.endswith("/runtime"):
                match = re.fullmatch(
                    r"after=(0|[1-9][0-9]{0,14})(?:&records=(0|[1-9][0-9]{0,14}))?(?:&timing=([01]))?", query
                )
                if separator and match is None:
                    raise StudioError("invalid_query", 400)
                after, records, timing = 0, 0, True
                if match:  # Without a place in the records, the page wants none of them.
                    after, records = int(match[1]), None if match[2] is None else int(match[2])
                    timing = match[3] != "0"  # A page that shows no time distributions says so.
                view = self.server.broker.runtime_view(session, after=after, records=records, timing=timing)
                self._success(view, session)
                return
            offset = 0
            if separator:
                match = re.fullmatch(r"offset=(0|[1-9][0-9]{0,3})", query)
                if match is None or int(match[1]) > 1024:
                    raise StudioError("invalid_query", 400)
                offset = int(match[1])
            self._success(self.server.broker.status(session, offset=offset), session)
        except StudioError as exc:
            self._error(exc.status, exc.code)
        except Exception:
            self._error(503, "service_unavailable")

    def do_POST(self) -> None:
        try:
            if self.path not in ("/api/studio/v1/session", "/api/studio/v1/action"):
                raise StudioError("not_found", 404)
            opening = self.path.endswith("/session")
            session = self._authorized(not opening)
            if session is None:
                return
            body = self._body()
            if opening:
                if body:
                    raise StudioError("invalid_schema", 400)
                self._success(self.server.broker.open_session(), opening=True)
                return
            if set(body) != {"request_id", "action", "arguments"}:
                raise StudioError("invalid_schema", 400)
            request_id, action, arguments = (
                body["request_id"],
                body["action"],
                body["arguments"],
            )
            if (
                not isinstance(request_id, str)
                or not 1 <= len(request_id) <= 128
                or any(not 32 <= ord(char) <= 126 for char in request_id)
                or not isinstance(action, str)
                or action not in _ACTIONS
                or not isinstance(arguments, dict)
            ):
                raise StudioError("invalid_schema", 400)
            self._success(
                self.server.broker.act(session, request_id, action, arguments), session
            )
        except StudioError as exc:
            self._error(exc.status, exc.code)
        except Exception:
            self._error(503, "service_unavailable")

    def _unsupported(self) -> None:
        self._error(405, "method_not_allowed")

    do_DELETE = do_PUT = do_PATCH = do_OPTIONS = do_HEAD = do_TRACE = do_CONNECT = (
        _unsupported
    )


def make_server(
    broker: StudioBrokerInterface, token: str, port: int = 0
) -> StudioServer:
    return StudioServer(broker, token, port)
