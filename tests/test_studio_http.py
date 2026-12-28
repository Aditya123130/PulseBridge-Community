"""Studio HTTP boundary tests over real loopback sockets; no hardware."""

import http.client
import json
from pathlib import Path
import socket
import sys
import threading
import time
from unittest.mock import patch
from typing import TYPE_CHECKING, cast
from collections.abc import Mapping
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pi"))
if TYPE_CHECKING:
    from pi.studio_http import make_server
    from pi.studio_models import StudioError
else:
    from studio_http import make_server
    from studio_models import StudioError


class Broker:
    """HTTP-only deterministic boundary: SDK semantics are tested separately."""

    def __init__(self):
        self.calls: list[tuple[object, ...]] = []
        self.failure: Exception | None = None
        self.value: Mapping[str, object] = {"browser": {"id": "known-browser"}}
        self.sweeps = 0
        self.closes = 0

    def open_session(self):
        self.calls.append(("open",))
        return {
            "session_token": "scoped-secret-0123456789abcdef0123456789",
            "browser_id": "known-browser",
            "lease_seconds": 120,
        }

    def status(self, token, offset=0):
        self.calls.append(("status", token, offset))
        if token != "scoped-secret-0123456789abcdef0123456789":
            raise StudioError("session_invalid", 401)
        if self.failure:
            raise self.failure
        return self.value

    def act(self, token, request_id, action, arguments):
        self.calls.append(("act", token, request_id, action, arguments))
        if token != "scoped-secret-0123456789abcdef0123456789":
            raise StudioError("session_invalid", 401)
        if self.failure:
            raise self.failure
        return {"applied": action, "arguments": arguments}

    def sweep(self):
        self.sweeps += 1

    def shutdown(self, timeout: float = 2):
        self.closes += 1
        return {"incomplete": False}


class StudioHttpTests(unittest.TestCase):
    def setUp(self):
        self.broker = Broker()
        self.server = make_server(
            self.broker, "operator-secret-0123456789abcdef0123456789"
        )
        self.thread = threading.Thread(
            target=self.server.serve_forever, kwargs={"poll_interval": 0.01}
        )
        self.thread.start()
        self.host = "127.0.0.1:" + str(self.server.server_port)
        self.origin = "http://" + self.host

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(3)
        self.assertFalse(self.thread.is_alive())

    def raw(
        self,
        method="GET",
        path="/api/studio/v1/status",
        body=b"",
        headers=None,
        defaults=True,
        host=None,
    ):
        fields = [("Host", self.host if host is None else host)]
        if defaults:
            fields += [
                ("Authorization", "Bearer operator-secret-0123456789abcdef0123456789"),
                ("X-Studio-Session", "scoped-secret-0123456789abcdef0123456789"),
            ]
            if method == "POST":
                fields += [
                    ("Origin", self.origin),
                    ("Content-Type", "application/json"),
                    ("Content-Length", str(len(body))),
                ]
        fields += headers or []
        wire = (
            method
            + " "
            + path
            + " HTTP/1.0\r\n"
            + "".join(k + ": " + v + "\r\n" for k, v in fields)
            + "\r\n"
        ).encode("ascii") + body
        with socket.create_connection(
            ("127.0.0.1", self.server.server_port), timeout=3
        ) as client:
            client.settimeout(3)
            client.sendall(wire)
            response = http.client.HTTPResponse(client)
            response.begin()
            return response.status, dict(response.getheaders()), response.read()

    def assert_error(self, result, status=None):
        code, headers, payload = result
        if status:
            self.assertEqual(code, status)
        self.assertGreaterEqual(code, 400)
        value = json.loads(payload)
        self.assertEqual(value["schema_version"], 1)
        self.assertIs(value["ok"], False)
        self.assertEqual(set(value["error"]), {"code"})
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertNotIn(b"operator-secret-0123456789abcdef0123456789", payload)
        self.assertNotIn(b"scoped-secret-0123456789abcdef0123456789", payload)
        return value

    def test_operator_token_and_port_validation(self):
        for token in ("", "weak", "x" * 257, "x" * 31, "x" * 31 + "!", "x" * 31 + "é"):
            with self.subTest(token_length=len(token)), self.assertRaises(ValueError):
                make_server(self.broker, token)
        for port in (False, -1, 65536, 1.5):
            with self.subTest(port=cast(int, port)), self.assertRaises(ValueError):
                make_server(
                    self.broker,
                    "operator-secret-0123456789abcdef0123456789",
                    port=cast(int, port),
                )

    def test_loopback_and_versioned_status_success(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")
        self.assertEqual(self.server.base_url, self.origin)
        code, headers, body = self.raw(path="/api/studio/v1/status?offset=8")
        self.assertEqual(code, 200)
        self.assertEqual(
            json.loads(body),
            {"schema_version": 1, "ok": True, "data": self.broker.value},
        )
        self.assertEqual(
            self.broker.calls,
            [("status", "scoped-secret-0123456789abcdef0123456789", 8)],
        )
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertIn("default-src 'self'", headers["Content-Security-Policy"])
        self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])
        self.assertNotIn("Access-Control-Allow-Origin", headers)

    def test_static_allowlist_without_auth_still_has_security_headers(self):
        for path, mime in (
            ("/", "text/html"),
            ("/studio", "text/html"),
            ("/studio.js", "application/javascript"),
            *((f"/studio-{name}.js", "application/javascript") for name in ("common", "evidence", "plots", "runtime", "table")),
            ("/studio.css", "text/css"),
        ):
            code, headers, body = self.raw(path=path, defaults=False)
            self.assertEqual(code, 200)
            self.assertTrue(headers["Content-Type"].startswith(mime))
            self.assertEqual(headers["Cache-Control"], "no-store")
            self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
            self.assertIn("script-src 'self'", headers["Content-Security-Policy"])
            self.assertIn("connect-src 'self'", headers["Content-Security-Policy"])
            self.assertNotIn("Access-Control-Allow-Origin", headers)
            self.assertLessEqual(len(body), 131072)
        self.assertEqual(self.broker.calls, [])

    def test_session_and_action_buffered_post_body(self):
        code, _, body = self.raw("POST", "/api/studio/v1/session", b"{}")
        self.assertEqual(code, 200)
        self.assertEqual(
            json.loads(body)["data"]["session_token"],
            "scoped-secret-0123456789abcdef0123456789",
        )
        action = {
            "request_id": "request-1",
            "action": "advance",
            "arguments": {"logical_ns": "18446744073709551615"},
        }
        code, _, body = self.raw(
            "POST", "/api/studio/v1/action", json.dumps(action).encode()
        )
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(body)["data"]["applied"], "advance")
        self.assertEqual(
            self.broker.calls[-1],
            (
                "act",
                "scoped-secret-0123456789abcdef0123456789",
                "request-1",
                "advance",
                action["arguments"],
            ),
        )

    def test_unauthorized_and_cross_origin_never_call_broker(self):
        for headers in (
            [],
            [("Authorization", "Bearer wrong")],
            [("Authorization", "Basic operator-secret-0123456789abcdef0123456789")],
        ):
            self.assert_error(
                self.raw(
                    defaults=False,
                    headers=headers
                    + [
                        ("X-Studio-Session", "scoped-secret-0123456789abcdef0123456789")
                    ],
                ),
                401,
            )
        for origin in (
            "http://localhost:1",
            "null",
            "https://" + self.host,
            self.origin + "/",
        ):
            self.assert_error(self.raw(headers=[("Origin", origin)]), 403)
        self.assertEqual(self.broker.calls, [])

    def test_post_requires_origin_and_scoped_action_session(self):
        common = [
            ("Authorization", "Bearer operator-secret-0123456789abcdef0123456789"),
            ("Content-Length", "2"),
            ("Content-Type", "application/json"),
        ]
        self.assert_error(
            self.raw("POST", "/api/studio/v1/session", b"{}", common, False), 403
        )
        common.append(("Origin", self.origin))
        self.assert_error(
            self.raw("POST", "/api/studio/v1/action", b"{}", common, False), 401
        )
        self.assertEqual(self.broker.calls, [])

    def test_exact_host_blocks_dns_rebinding_and_malformed_authority(self):
        for host in (
            "localhost:" + str(self.server.server_port),
            "evil.test",
            "127.0.0.1",
            self.host + ".evil",
            "user@" + self.host,
            "127.0.0.01:" + str(self.server.server_port),
        ):
            self.assert_error(self.raw(host=host), 403)
        self.assertEqual(self.broker.calls, [])

    def test_post_body_limit_exact_boundary_and_split_packets(self):
        self.assertEqual(
            self.raw("POST", "/api/studio/v1/session", b"{}" + b" " * 16382)[0], 200
        )
        self.assert_error(
            self.raw("POST", "/api/studio/v1/session", b"{}" + b" " * 16383), 413
        )
        with socket.create_connection(
            ("127.0.0.1", self.server.server_port), timeout=3
        ) as client:
            client.settimeout(3)
            headers = (
                "POST /api/studio/v1/session HTTP/1.0\r\nHost: "
                + self.host
                + "\r\nAuthorization: Bearer operator-secret-0123456789abcdef0123456789\r\nOrigin: "
                + self.origin
                + "\r\nContent-Type: application/json\r\nContent-Length: 2\r\n\r\n"
            )
            client.sendall(headers.encode())
            client.sendall(b"{")
            client.sendall(b"}")
            response = http.client.HTTPResponse(client)
            response.begin()
            self.assertEqual(response.status, 200)
            self.assertTrue(json.loads(response.read())["ok"])

    def test_duplicate_security_headers_rejected(self):
        for key, value in (
            ("Host", self.host),
            ("Authorization", "Bearer operator-secret-0123456789abcdef0123456789"),
            ("X-Studio-Session", "scoped-secret-0123456789abcdef0123456789"),
        ):
            with self.subTest(key=key):
                self.assert_error(self.raw(headers=[(key, value)]), 400)
        self.assert_error(
            self.raw(
                "POST", "/api/studio/v1/session", b"{}", [("Origin", self.origin)]
            ),
            400,
        )
        self.assertEqual(self.broker.calls, [])

    def test_transfer_encoding_and_noncanonical_lengths_rejected_without_body_wait(
        self,
    ):
        for fields in (
            [("Transfer-Encoding", "chunked")],
            [("Content-Length", "1"), ("Content-Length", "2")],
            [("Content-Length", "+2")],
            [("Content-Length", "02")],
            [("Content-Length", "16385")],
            [("Content-Length", "-1")],
        ):
            common = [
                ("Authorization", "Bearer operator-secret-0123456789abcdef0123456789"),
                ("Origin", self.origin),
                ("Content-Type", "application/json"),
            ]
            self.assert_error(
                self.raw(
                    "POST", "/api/studio/v1/session", b"{}", common + fields, False
                )
            )
        self.assert_error(self.raw(headers=[("Content-Length", "2")]))
        self.assertEqual(self.broker.calls, [])

    def test_strict_json_session_schema(self):
        for body in (
            b'{"x":1}',
            b"[]",
            b"null",
            b'{"x":NaN}',
            b'{"x":1e999}',
            b'{"x":1,"x":2}',
            b"{",
            b"\xff",
            b"{}{}",
        ):
            self.assert_error(self.raw("POST", "/api/studio/v1/session", body), 400)
        self.assertEqual(self.broker.calls, [])

    def test_action_shape_and_request_id_boundaries(self):
        base = {"request_id": "r", "action": "start", "arguments": {}}
        cases = [
            dict(base, unexpected=True),
            {k: v for k, v in base.items() if k != "arguments"},
            dict(base, request_id=""),
            dict(base, request_id="x" * 129),
            dict(base, request_id="\n"),
            dict(base, request_id="é"),
            dict(base, action="exec"),
            dict(base, arguments=[]),
        ]
        for value in cases:
            self.assert_error(
                self.raw("POST", "/api/studio/v1/action", json.dumps(value).encode()),
                400,
            )
        self.assertEqual(self.broker.calls, [])

    def test_status_query_is_canonical_and_bounded(self):
        for query in (
            "offset=-1",
            "offset=1025",
            "offset=01",
            "offset=1&offset=2",
            "token=operator-secret-0123456789abcdef0123456789",
            "offset=1&x=2",
            "offset=nan",
            "offset=",
        ):
            self.assert_error(self.raw(path="/api/studio/v1/status?" + query), 400)
        self.assertEqual(self.broker.calls, [])

    def test_unknown_routes_and_methods_cannot_expose_files_or_commands(self):
        for path in (
            "/../LICENSE",
            "/%2e%2e/LICENSE",
            "/api/studio/v1/exec",
            "/studio.js?token=x",
            "/studio/anything",
            "/studio-other.js",
            "/app.js",
            "http://evil.test/api/studio/v1/status",
        ):
            self.assert_error(self.raw(path=path))
        self.assert_error(self.raw("DELETE"), 405)
        self.assertEqual(self.broker.calls, [])

    def test_scoped_rejection_public_errors_and_internal_failure(self):
        self.assert_error(
            self.raw(
                defaults=False,
                headers=[
                    (
                        "Authorization",
                        "Bearer operator-secret-0123456789abcdef0123456789",
                    ),
                    ("X-Studio-Session", "wrong"),
                ],
            ),
            401,
        )
        self.broker.failure = StudioError("busy", 409)
        self.assertEqual(self.assert_error(self.raw(), 409)["error"]["code"], "busy")
        self.broker.failure = OSError(
            "/secret/path operator-secret-0123456789abcdef0123456789 scoped-secret-0123456789abcdef0123456789"
        )
        _, _, body = self.raw()
        self.assertNotIn(b"/secret/path", body)
        self.assert_error(self.raw(), 503)

    def test_response_envelope_bound_and_nonfinite_values(self):
        for value in (
            {"oversized": "x" * 131072},
            {"bad": float("nan")},
            {"leak": "operator-secret-0123456789abcdef0123456789"},
            {"leak": "scoped-secret-0123456789abcdef0123456789"},
        ):
            self.broker.value = value
            result = self.raw()
            self.assert_error(result, 503)
            self.assertLessEqual(len(result[2]), 131072)

    def test_duplicate_json_keys_and_nonfinite_constants_in_valid_action_shape(self):
        cases = (
            b'{"request_id":"r","request_id":"s","action":"advance","arguments":{"logical_ns":"1"}}',
            b'{"request_id":"r","action":"advance","arguments":{"logical_ns":"0","logical_ns":"1"}}',
            b'{"request_id":"r","action":"advance","arguments":{"logical_ns":NaN}}',
            b'{"request_id":"r","action":"advance","arguments":{"logical_ns":Infinity}}',
        )
        for body in cases:
            self.assert_error(self.raw("POST", "/api/studio/v1/action", body), 400)
        self.assertEqual(self.broker.calls, [])

    def test_json_numeric_overflow_rejected_before_broker(self):
        body = b'{"request_id":"r","action":"start","arguments":{"value":1e999}}'
        self.assert_error(self.raw("POST", "/api/studio/v1/action", body), 400)
        self.assertEqual(self.broker.calls, [])

    def test_backend_action_oserror_is_unavailable_not_request_timeout(self):
        self.broker.failure = OSError(
            "private-path operator-secret-0123456789abcdef0123456789"
        )
        payload = json.dumps(
            {"request_id": "failure-1", "action": "start", "arguments": {}}
        ).encode()
        self.assert_error(self.raw("POST", "/api/studio/v1/action", payload), 503)

    def test_error_codes_cannot_reflect_operator_or_session_tokens(self):
        self.server._operator_token = "a" * 32
        headers = [
            ("Authorization", "Bearer " + "a" * 32),
            ("X-Studio-Session", "scoped-secret-0123456789abcdef0123456789"),
        ]
        self.broker.failure = StudioError("a" * 32, 409)
        result = self.raw(defaults=False, headers=headers)
        self.assert_error(result, 409)
        self.assertNotIn(b"a" * 32, result[2])

    def test_bounded_workers_recover_after_incomplete_clients(self):
        clients = []
        try:
            for _ in range(8):
                client = socket.create_connection(
                    ("127.0.0.1", self.server.server_port), timeout=2
                )
                clients.append(client)
                client.sendall(b"GET /")
            deadline = time.monotonic() + 1
            while (
                self.server.telemetry()["active"] != 8 and time.monotonic() < deadline
            ):
                threading.Event().wait(0.005)
            self.assertEqual(self.server.telemetry()["active"], 8)
            with socket.create_connection(
                ("127.0.0.1", self.server.server_port), timeout=2
            ) as extra:
                extra.settimeout(2)
                extra.sendall(b"GET / HTTP/1.0\r\n\r\n")
                try:
                    self.assertEqual(extra.recv(1), b"")
                except ConnectionResetError:
                    pass
            self.assertLessEqual(self.server.telemetry()["peak"], 8)
            self.assertGreaterEqual(self.server.telemetry()["rejected"], 1)
        finally:
            for client in clients:
                client.close()
        with self.server._condition:
            self.assertTrue(
                self.server._condition.wait_for(lambda: not self.server._active, 3)
            )
        self.assertEqual(self.raw()[0], 200)

    def test_shutdown_interrupts_partial_post_and_reports_cleanup_failure(self):
        with socket.create_connection(
            ("127.0.0.1", self.server.server_port), timeout=2
        ) as client:
            client.sendall(
                (
                    "POST /api/studio/v1/session HTTP/1.0\r\nHost: "
                    + self.host
                    + "\r\nOrigin: "
                    + self.origin
                    + "\r\nAuthorization: Bearer operator-secret-0123456789abcdef0123456789\r\nContent-Length: 100\r\nContent-Type: application/json\r\n\r\n{"
                ).encode()
            )
            with patch.object(
                self.broker, "shutdown", side_effect=OSError("/private/path")
            ):
                self.server.server_close()
            self.assertEqual(
                self.server.cleanup_result,
                {"incomplete": True, "error": {"code": "cleanup_failed"}},
            )
            self.assertEqual(self.server.telemetry()["active"], 0)

    def test_failed_sweep_is_structured_and_next_success_recovers(self):
        with patch.object(self.broker, "sweep", side_effect=OSError("/secret/path")):
            self.server.service_actions()
            self.assertEqual(
                getattr(self.server, "maintenance_error", None),
                {"code": "maintenance_failed"},
            )
        self.server.service_actions()
        self.assertIsNone(self.server.maintenance_error)

    def test_service_actions_sweeps_and_server_close_owns_cleanup(self):
        self.server.service_actions()
        self.assertGreater(self.broker.sweeps, 0)
        self.server.server_close()
        self.server.server_close()
        self.assertEqual(self.broker.closes, 1)

    def test_incomplete_server_close_can_retry_retained_cleanup(self):
        with patch.object(
            self.broker,
            "shutdown",
            side_effect=[{"incomplete": True}, {"incomplete": False}],
        ) as close:
            self.server.server_close()
            self.assertTrue(self.server.cleanup_result["incomplete"])
            self.server.server_close()
            self.assertFalse(self.server.cleanup_result["incomplete"])
            self.assertEqual(close.call_count, 2)


if __name__ == "__main__":
    unittest.main()
