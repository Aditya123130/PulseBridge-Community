"""Additional actual HTTP failure paths and finite cleanup semantics."""
import socket
import time
import http.client
from unittest.mock import patch
from test_studio_http import StudioHttpTests


class StudioHttpBoundaryTests(StudioHttpTests):
    def test_head_has_no_body_and_unknown_post_never_calls_broker(self):
        connection=http.client.HTTPConnection('127.0.0.1',self.server.server_port,timeout=2)
        connection.request('HEAD','/',headers={'Host':self.host})
        response=connection.getresponse()
        self.assertEqual(response.status,405);self.assertEqual(response.read(),b'')
        connection.close()
        self.assert_error(self.raw('POST','/unapproved',b'{}'),404)

    def test_slow_post_absolute_deadline_is_enforced(self):
        with socket.create_connection(('127.0.0.1',self.server.server_port),timeout=4) as client:
            wire=f'POST /api/studio/v1/session HTTP/1.0\r\nHost: {self.host}\r\nOrigin: {self.origin}\r\nAuthorization: Bearer operator-secret-0123456789abcdef0123456789\r\nContent-Type: application/json\r\nContent-Length: 2\r\n\r\n'.encode()
            client.sendall(wire);time.sleep(1.2)
            self.assertIn(b'408',client.recv(4096))

    def test_nonascii_authorization_and_unsupported_backend_reply_are_rejected(self):
        with socket.create_connection(('127.0.0.1',self.server.server_port),timeout=2) as client:
            client.sendall(f'GET /api/studio/v1/status HTTP/1.0\r\nHost: {self.host}\r\nAuthorization: Bearer \u00e9\r\n\r\n'.encode('latin-1'))
            self.assertIn(b'401',client.recv(4096))
        self.broker.value={'unsupported':object()}
        self.assert_error(self.raw(),503)

    # Reuse the real socket helpers without inheriting the other test population.
    def test_malformed_http_version_and_duplicate_content_type_are_safe(self):
        with socket.create_connection(('127.0.0.1',self.server.server_port),timeout=2) as client:
            client.sendall(b'GET / HTTP/0.9\r\n\r\n')
            # HTTP/0.9 intentionally has no response status/header framing.
            self.assertIn(b'"ok":false',client.recv(4096))
        self.assert_error(self.raw('POST','/api/studio/v1/session',b'{}',headers=[('Content-Type','application/json')]),400)

    def test_incomplete_post_is_rejected_when_peer_closes_write_side(self):
        with socket.create_connection(('127.0.0.1',self.server.server_port),timeout=2) as client:
            wire=f'POST /api/studio/v1/session HTTP/1.0\r\nHost: {self.host}\r\nOrigin: {self.origin}\r\nAuthorization: Bearer operator-secret-0123456789abcdef0123456789\r\nContent-Type: application/json\r\nContent-Length: 10\r\n\r\n{{'.encode()
            client.sendall(wire);client.shutdown(socket.SHUT_WR)
            self.assertIn(b'400',client.recv(4096))

    def test_error_metadata_is_validated_and_no_raw_oserror_returned(self):
        from test_studio_http import StudioError
        for status in (True,200,999,'503'):
            self.broker.failure=StudioError('BAD\n/code',status)
            self.assert_error(self.raw(),503)

    def test_missing_static_resource_returns_generic_unavailable(self):
        with patch('pathlib.Path.open',side_effect=OSError('/not-disclosed')):
            self.assert_error(self.raw(path='/studio.css'),503)

    def test_closed_server_does_not_invoke_periodic_maintenance(self):
        self.server.server_close();calls=self.broker.sweeps
        self.server.service_actions();self.assertEqual(self.broker.sweeps,calls)


# unittest discovers inherited methods, which would misleadingly duplicate counts.
for _name in tuple(name for name in dir(StudioHttpTests) if name.startswith('test_')):
    setattr(StudioHttpBoundaryTests,_name,None)
del StudioHttpTests
