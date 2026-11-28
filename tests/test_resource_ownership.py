"""Promoted independent lifecycle and real-client regression checks."""
import sys, signal, socket, tempfile, threading, time, unittest
from pathlib import Path
from unittest.mock import patch
from pi import app
from pi.engine import State
from pi.transport import SerialWorker
from pi.simulator import ProtocolSimulator

class FollowupChecks(unittest.TestCase):
    def test_startup_broken_pipe_releases_real_server_worker_and_signals(self):
        servers, workers = [], []
        server_type, worker_type = app.ThreadingHTTPServer, app.SerialWorker
        def server_factory(*args):
            server = server_type(*args)
            servers.append(server)
            return server
        def worker_factory(*args):
            worker = worker_type(*args)
            workers.append(worker)
            return worker
        with socket.socket() as probe:
            probe.bind(('127.0.0.1',0))
            port = probe.getsockname()[1]
        signals = {sig:signal.getsignal(sig) for sig in (signal.SIGINT,signal.SIGTERM)}
        before = set(threading.enumerate())
        with tempfile.TemporaryDirectory() as temp:
            with patch.object(app,'ThreadingHTTPServer',side_effect=server_factory), patch.object(app,'SerialWorker',side_effect=worker_factory), patch.object(app,'health_loop'), patch('builtins.print',side_effect=BrokenPipeError('closed stdout')):
                with self.assertRaises(BrokenPipeError):
                    app.main(['--board-profile','1','--out',temp,'--http-port',str(port)])
            self.assertEqual(servers[0].socket.fileno(),-1)
            self.assertTrue(workers[0].event_file.closed)
            self.assertIsNone(workers[0].log_handler.stream)
            self.assertIsNone(workers[0].state.event_sink)
            self.assertTrue(all(t in before for t in threading.enumerate()))
            self.assertEqual(signals,{sig:signal.getsignal(sig) for sig in signals})

    def test_cleanup_preserves_replacement_event_sink(self):
        with tempfile.TemporaryDirectory() as temp:
            args=app.arguments(['--quiet']); args.run_dir=Path(temp)
            state=State(); worker=SerialWorker(state,args,threading.Event())
            replacement=lambda *args:None
            state.event_sink=replacement
            worker.close_outputs(); worker.close_outputs()
            self.assertIs(state.event_sink,replacement)
            self.assertTrue(worker.event_file.closed)
            self.assertNotIn(worker.log_handler,worker.logger.handlers)

    def test_simulator_partial_writes_and_retry_preserve_all_bytes(self):
        fixture=ProtocolSimulator(threading.Event())
        received=bytearray(); calls=[0]
        def write(fd, data):
            calls[0]+=1
            if calls[0]==2: raise BlockingIOError()
            count=min(3,len(data));received.extend(data[:count]);return count
        try:
            with patch('pi.simulator.select.select',return_value=([],[fixture.master],[])), patch('pi.simulator.os.write',side_effect=write):
                fixture.write_output(b'1234567890')
            self.assertEqual(received,b'1234567890')
        finally:fixture.close()

    def test_real_trickling_client_is_closed_by_absolute_header_deadline(self):
        server=app.ThreadingHTTPServer(('127.0.0.1',0),app.handler_for(State()))
        thread=threading.Thread(target=server.serve_forever,kwargs={'poll_interval':.01});thread.start()
        client=socket.create_connection(server.server_address,timeout=1)
        client.settimeout(.1)
        try:
            started=time.monotonic();closed=False
            while time.monotonic()-started<3:
                try:
                    client.sendall(b'x')
                    if client.recv(1)==b'':closed=True;break
                except socket.timeout:pass
                except (BrokenPipeError,ConnectionResetError):closed=True;break
                time.sleep(.15)
            self.assertTrue(closed)
            self.assertLess(time.monotonic()-started,2.6)
        finally:
            client.close();server.shutdown();server.server_close();thread.join(2)
        self.assertEqual(server.telemetry()['active'],0)


class ConcurrentSinkOwnership(unittest.TestCase):
    def test_old_cleanup_cannot_clear_concurrently_installed_sink(self):
        read, replacement_ready, release = threading.Event(), threading.Event(), threading.Event()

        class ObservedLock:
            def __init__(self):
                self.lock = threading.Lock()
            def __enter__(self):
                if threading.current_thread().name == "replacement":
                    replacement_ready.set()
                self.lock.acquire()
                return self
            def __exit__(self, *unused):
                self.lock.release()

        class GatedState(State):
            def __getattribute__(self, name):
                value = super().__getattribute__(name)
                if name == "event_sink" and threading.current_thread().name == "old-cleanup":
                    read.set()
                    if not release.wait(3):
                        raise TimeoutError("test sink read gate")
                return value
            def __setattr__(self, name, value):
                if name == "event_sink" and threading.current_thread().name == "replacement":
                    replacement_ready.set()
                super().__setattr__(name, value)

        with tempfile.TemporaryDirectory() as directory:
            state = GatedState()
            state.lock = ObservedLock()
            args = app.arguments(["--quiet"])
            args.run_dir = Path(directory) / "old"
            args.run_dir.mkdir()
            old = SerialWorker(state, args, threading.Event())
            args2 = app.arguments(["--quiet"])
            args2.run_dir = Path(directory) / "new"
            args2.run_dir.mkdir()
            created = []
            closer = threading.Thread(target=old.close_outputs, name="old-cleanup")
            replacement = threading.Thread(target=lambda: created.append(SerialWorker(state, args2, threading.Event())), name="replacement")
            try:
                closer.start()
                self.assertTrue(read.wait(1))
                replacement.start()
                self.assertTrue(replacement_ready.wait(1))
                release.set()
                closer.join(2)
                replacement.join(2)
                self.assertFalse(closer.is_alive())
                self.assertFalse(replacement.is_alive())
                self.assertEqual(len(created), 1)
                self.assertEqual(state.event_sink, created[0].enqueue_event)
            finally:
                release.set()
                closer.join(2)
                if replacement.ident is not None:
                    replacement.join(2)
                old.close_outputs()
                for worker in created:
                    worker.close_outputs()

if __name__ == "__main__":
    unittest.main()
