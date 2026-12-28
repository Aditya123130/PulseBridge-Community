"""Additional actual HTTP failure paths and finite cleanup semantics."""
import socket
import time
import http.client
import threading
from unittest.mock import patch
from test_studio_http import StudioHttpTests


class StudioHttpBoundaryTests(StudioHttpTests):
    def test_head_has_no_body_and_unknown_post_never_calls_broker(self):
        connection=http.client.HTTPConnection('127.0.0.1',self.server.server_port,timeout=2)
        connection.request('HEAD','/',headers={'Host':self.host})
        response=connection.getresponse()
        self.assertEqual(response.status,405);self.assertEqual(response.read(),b'')
        connection.close()
        head=self.wire(f'HEAD / HTTP/1.0\r\nHost: {self.host}\r\n\r\n'.encode())
        self.assertTrue(head.startswith(b'HTTP/1.0 405 ') and head.endswith(b'\r\n\r\n'),head)  # The client above hides a body.
        self.assertEqual(head.count(b'\r\n\r\n'),1)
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

    def wire(self,data,*,end=False):
        with socket.create_connection(('127.0.0.1',self.server.server_port),timeout=4) as client:
            client.sendall(data)
            if end:client.shutdown(socket.SHUT_WR)
            answer=b''
            while part:=client.recv(65536):answer+=part
        return answer

    def test_a_malformed_head_is_refused_and_never_guessed(self):
        host=f'Host: {self.host}\r\n'.encode();calls=len(self.broker.calls)
        for line in (b'GET / HTTP/1.0 \r\n',b' GET / HTTP/1.0\r\n',b'GET  / HTTP/1.0\r\n',b'GET /\r\n',b'GET / HTTP/1\r\n',
                     b'GET / http/1.0\r\n',b'GET /\x00 HTTP/1.0\r\n',b'GET /\xc3\xa9 HTTP/1.0\r\n',b'GET / HTTP/1.0\rX: y\r\n',
                     b'GET /\t HTTP/1.0\r\n',b'\r\n',b'GET / HTTP/1.10\r\n'):
            self.assertIn(b' 400 ',self.wire(line+host+b'\r\n').split(b'\r\n')[0],line)
        self.assertIn(b' 505 ',self.wire(b'GET / HTTP/2.0\r\n'+host+b'\r\n').split(b'\r\n')[0])
        for field in (b'No colon\r\n',b'Origin : x\r\n',b' folded: x\r\n',b'X: a\r\n b\r\n',b': x\r\n',b'X\x00Y: z\r\n',b'X: a\x00\r\n',
                      b'X: a\rOrigin: http://evil.example\r\n',b'X\xe9: y\r\n',b'X: \x7f\r\n',b'\r\r\n'):
            for order in (host+field,field+host):
                answer=self.wire(b'GET / HTTP/1.0\r\n'+order+b'\r\n')
                self.assertIn(b' 400 ',answer.split(b'\r\n')[0],field)
                self.assertIn(b'"malformed_request"',answer)
        self.assertIn(b' 400 ',self.wire(b'GET / HTTP/1.0\r\n'+host,end=True).split(b'\r\n')[0])  # No end of the head.
        self.assertEqual(len(self.broker.calls),calls)

    def test_a_correct_head_is_read_in_every_allowed_form(self):
        host=self.host.encode()
        for head in (b'GET / HTTP/1.0\r\nHost: '+host+b'\r\n\r\n',b'GET / HTTP/1.1\r\nhOST:'+host+b'\r\nX: \r\nY:\ta\tb \xe9\r\n\r\n',
                     b'GET / HTTP/1.0\nHost: \t '+host+b'\n\n'):
            self.assertTrue(self.wire(head).startswith(b'HTTP/1.0 200 OK\r\n'),head)
        for name in (b'host',b'HOST'):  # A second one in other letters is still a second one.
            self.assertIn(b'"duplicate_header"',self.wire(b'GET / HTTP/1.0\r\nHost: '+host+b'\r\n'+name+b': '+host+b'\r\n\r\n'))
        self.assertIn(b'"host_rejected"',self.wire(b'GET / HTTP/1.0\r\nHost: '+host+b' \r\n\r\n'))
        self.assertIn(b'"host_rejected"',self.wire(b'GET / HTTP/1.1\r\nX: y\r\n\r\n'))  # No host at all.
        self.assertIn(b'"unsupported_transfer_encoding"',
                      self.wire(b'GET / HTTP/1.1\r\nHost: '+host+b'\r\ntransfer-encoding: chunked\r\n\r\n'))

    def test_workers_are_reused_bounded_and_end_with_the_server(self):
        def workers():
            return [thread for thread in threading.enumerate() if thread.name.startswith('studio-request-')]
        before=workers()
        wire=f'GET / HTTP/1.0\r\nHost: {self.host}\r\n\r\n'.encode()
        for _ in range(40):
            self.assertIn(b' 200 ',self.wire(wire)[:20])
            deadline=time.monotonic()+5
            while self.server._waiting<len(self.server._workers) and time.monotonic()<deadline:time.sleep(.0005)
        first=workers();self.assertEqual(len(first)-len(before),1)  # One after another needs only one.
        self.broker.failure=RuntimeError('a failure ends no worker')
        for _ in range(20):self.assertIn(b' 503 ',self.wire(wire.replace(b'GET / ',b'GET /api/studio/v1/status ').replace(
            b'\r\n\r\n',b'\r\nAuthorization: Bearer operator-secret-0123456789abcdef0123456789\r\nX-Studio-Session: scoped-secret-0123456789abcdef0123456789\r\n\r\n'))[:20])
        held=[socket.create_connection(('127.0.0.1',self.server.server_port),timeout=4) for _ in range(8)]
        try:
            for client in held:client.sendall(b'GET /')
            deadline=time.monotonic()+2
            while self.server.telemetry()['active']<8 and time.monotonic()<deadline:time.sleep(.005)
            self.assertEqual((self.server.telemetry()['active'],len(workers())-len(before)),(8,8))
            with socket.create_connection(('127.0.0.1',self.server.server_port),timeout=4) as extra:
                try:self.assertEqual(extra.recv(1),b'')  # Refused at once and not queued.
                except ConnectionResetError:pass
            for client in held:client.sendall(wire[5:])
            for client in held:self.assertIn(b' 200 ',client.recv(65536)[:20])
        finally:
            for client in held:client.close()
        for _ in range(20):self.assertIn(b' 200 ',self.wire(wire)[:20])
        self.assertEqual(len(workers())-len(before),8)
        self.assertLessEqual(set(first),set(workers()))  # The same threads, after a failure and a full house too.
        self.server.shutdown();self.server.server_close()
        self.assertEqual(workers(),before)
        self.assertFalse(self.server.telemetry()['shutdown_incomplete'])

    def test_an_idle_server_wakes_rarely_and_still_stops_at_once(self):
        self.server.shutdown();self.thread.join(2)
        started=threading.Thread(target=self.server.serve_forever);started.start()  # With the interval of the product.
        time.sleep(.1);sweeps=self.broker.sweeps;time.sleep(1.2)
        self.assertLessEqual(self.broker.sweeps-sweeps,1)
        before=time.monotonic()
        self.assertIn(b' 200 ',self.wire(f'GET / HTTP/1.0\r\nHost: {self.host}\r\n\r\n'.encode())[:20])
        self.server.shutdown();started.join(1)
        self.assertFalse(started.is_alive());self.assertLess(time.monotonic()-before,1)
        self.server.shutdown()  # Again, with no loop that runs.

    def test_the_head_stays_bounded(self):
        start=f'GET / HTTP/1.0\r\nHost: {self.host}\r\n'.encode()
        self.assertIn(b' 200 ',self.wire(start+b'X: y\r\n'*31+b'\r\n')[:20])
        self.assertIn(b' 431 ',self.wire(start+b'X: y\r\n'*40+b'\r\n')[:20])
        self.assertIn(b' 431 ',self.wire(start+b'X: '+b'y'*4096)[:20])
        self.assertIn(b' 414 ',self.wire(b'GET /'+b'y'*4096)[:20])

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
