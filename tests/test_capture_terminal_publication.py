"""Public terminal status remains coherent across writer/caller interleavings."""
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import patch
import uuid

from pi import capture
from pi.capture_format import CaptureReader


class CaptureTerminalPublicationTests(unittest.TestCase):
    def make_capture(self, directory):
        return capture.CaptureHandle(
            Path(directory) / 'capture.jsonl', session_id=str(uuid.uuid4()), generation=1
        )

    def test_timeout_after_finalization_before_exit(self):
        finalized = threading.Event()
        release = threading.Event()
        consume = capture.CaptureHandle._consume

        def paused_exit(handle):
            consume(handle)
            finalized.set()
            release.wait(10)

        with TemporaryDirectory() as directory, patch.object(
            capture.CaptureHandle, '_consume', paused_exit
        ):
            handle = self.make_capture(directory)
            normal_stop = threading.Thread(target=handle.stop)
            normal_stop.start()
            try:
                self.assertTrue(finalized.wait(5))
                observations = []
                observers = [threading.Thread(target=lambda: observations.append(handle.wait(timeout=0)))
                             for _ in range(3)]
                for observer in observers:
                    observer.start()
                for observer in observers:
                    observer.join(5)
                self.assertEqual(len(observations), 3)
                for result in observations:
                    self.assertTrue(result.writer_alive)
                    self.assertEqual((result.state, result.complete, result.shutdown_error),
                                     ('stopping', False, 'cleanup_timeout'))
            finally:
                release.set()
                normal_stop.join(5)
                terminal = handle.wait(timeout=5)
            self.assertEqual((terminal.state, terminal.complete, terminal.writer_alive,
                              terminal.shutdown_error), ('incomplete', False, False, 'cleanup_timeout'))
            self.assertEqual(handle.stop(cancel=True), terminal)
            self.assertTrue(CaptureReader(handle.path).verify().complete)

    def test_cancellation_after_footer_before_cleanup(self):
        entered = threading.Event()
        release = threading.Event()
        open_output = capture._open_output

        class PausedClose:
            def __init__(self, path):
                self.file = open_output(path)

            def __getattr__(self, name):
                return getattr(self.file, name)

            def close(self):
                entered.set()
                release.wait(10)
                self.file.close()

        with TemporaryDirectory() as directory, patch.object(capture, '_open_output', PausedClose):
            handle = self.make_capture(directory)
            normal_stop = threading.Thread(target=handle.stop)
            normal_stop.start()
            try:
                self.assertTrue(entered.wait(5))
                # Observe publication while the cancelling caller is entering
                # its real blocking join, before allowing the writer to exit.
                joining = threading.Event()
                join = handle._thread.join

                def observe_join(timeout=None):
                    joining.set()
                    return join(timeout)

                with patch.object(handle._thread, 'join', observe_join):
                    cancel = threading.Thread(target=lambda: handle.stop(cancel=True))
                    cancel.start()
                    try:
                        self.assertTrue(joining.wait(5))
                        self.assertTrue(handle.status().writer_alive)
                    finally:
                        release.set()
                        cancel.join(5)
            finally:
                release.set()
                normal_stop.join(5)
                terminal = handle.wait(timeout=5)
            self.assertEqual((terminal.state, terminal.complete, terminal.writer_alive,
                              terminal.shutdown_error), ('cancelled', False, False, None))
            self.assertTrue(CaptureReader(handle.path).verify().complete)

    def test_join_after_exit_does_not_publish_timeout(self):
        with TemporaryDirectory() as directory:
            handle = self.make_capture(directory)
            terminal = handle.stop()
            self.assertEqual((terminal.state, terminal.complete, terminal.shutdown_error),
                             ('complete', True, None))
            self.assertEqual(handle.wait(timeout=0), terminal)
