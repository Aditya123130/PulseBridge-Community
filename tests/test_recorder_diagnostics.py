"""Deterministic write, shutdown-deadline and file-cleanup diagnostic precedence."""
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from pi.recording import TraceRecorder


class RecorderDiagnosticTests(unittest.TestCase):
    def recorder(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        recorder = TraceRecorder(Path(folder.name) / "trace.jsonl", capacity=4)
        self.addCleanup(recorder.close)
        return recorder

    def deadline(self, recorder):
        # The writer is already behind a verified Event barrier. No wall-clock
        # race is used: skip only the wait to execute the real close timeout path.
        with patch.object(recorder._thread, "join", return_value=None):
            recorder.close()
        self.assertTrue(recorder._thread.is_alive())

    def block_cleanup(self, recorder, *, write_failure=False, close_failure=False):
        entered, release = threading.Event(), threading.Event()
        stream = recorder._file
        self.addCleanup(stream.close)
        self.addCleanup(release.set)
        class File:
            def write(self, data):
                if write_failure:
                    raise OSError("disk full sentinel")
                return stream.write(data)
            def flush(self):
                return stream.flush()
            def close(self):
                entered.set()
                if not release.wait(10):
                    raise RuntimeError("cleanup barrier expired")
                stream.close()
                if close_failure:
                    raise OSError("cleanup failure sentinel")
        recorder._file = File()
        return entered, release, stream

    def finish(self, recorder, release, stream):
        release.set()
        recorder.close()
        recorder.close()
        self.assertFalse(recorder._thread.is_alive())
        self.assertTrue(stream.closed)
        self.assertFalse(recorder.telemetry()["writer_alive"])

    def test_disk_failure_without_timeout_preserves_primary(self):
        recorder = self.recorder()
        with patch.object(recorder, "_write", side_effect=OSError("disk full sentinel")):
            self.assertTrue(recorder.add({"index": 1}))
            recorder.close()
        telemetry = recorder.telemetry()
        self.assertEqual(telemetry["error"], "disk full sentinel")
        self.assertIsNone(telemetry["shutdown_error"])
        self.assertIsNone(telemetry["cleanup_error"])
        self.assertEqual((telemetry["written"], telemetry["dropped"], telemetry["pending"]), (0, 1, 0))

    def test_cleanup_timeout_with_zero_pending_is_not_a_drain_error(self):
        recorder = self.recorder()
        entered, release, stream = self.block_cleanup(recorder)
        self.assertTrue(recorder.add({"index": 1}))
        recorder._done.set()
        self.assertTrue(entered.wait(2))
        self.deadline(recorder)
        telemetry = recorder.telemetry()
        self.assertEqual((telemetry["written"], telemetry["pending"]), (1, 0))
        self.assertIn("cleanup", telemetry["shutdown_error"])
        self.assertNotIn("did not drain", telemetry["error"])
        self.assertEqual(telemetry["error"], telemetry["shutdown_error"])
        self.finish(recorder, release, stream)
        self.assertEqual(recorder.telemetry()["shutdown_error"], telemetry["shutdown_error"])

    def test_write_failure_survives_cleanup_timeout_and_repeated_close(self):
        recorder = self.recorder()
        entered, release, stream = self.block_cleanup(recorder, write_failure=True)
        self.assertTrue(recorder.add({"index": 1}))
        recorder._done.set()
        self.assertTrue(entered.wait(2))
        self.assertEqual(recorder.telemetry()["pending"], 0)
        self.deadline(recorder)
        first = recorder.telemetry()
        self.assertEqual(first["error"], "disk full sentinel")
        self.assertIn("cleanup", first["shutdown_error"])
        self.deadline(recorder)
        self.assertEqual(recorder.telemetry(), first)
        self.finish(recorder, release, stream)
        final = recorder.telemetry()
        self.assertEqual(final["error"], "disk full sentinel")
        self.assertEqual(final["shutdown_error"], first["shutdown_error"])
        self.assertEqual((final["written"], final["dropped"], final["pending"]), (0, 1, 0))

    def test_primary_timeout_and_secondary_cleanup_failure_remain_distinct(self):
        recorder = self.recorder()
        entered, release, stream = self.block_cleanup(recorder, write_failure=True, close_failure=True)
        self.assertTrue(recorder.add({"index": 1}))
        recorder._done.set()
        self.assertTrue(entered.wait(2))
        self.deadline(recorder)
        self.finish(recorder, release, stream)
        telemetry = recorder.telemetry()
        self.assertEqual(telemetry["error"], "disk full sentinel")
        self.assertEqual(telemetry["cleanup_error"], "cleanup failure sentinel")
        self.assertIn("cleanup", telemetry["shutdown_error"])

    def test_inflight_failure_after_timeout_becomes_primary_without_erasing_timeout(self):
        recorder = self.recorder()
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        def fail(data):
            entered.set()
            if not release.wait(10):
                raise RuntimeError("write barrier expired")
            raise OSError("late write failure sentinel")
        with patch.object(recorder, "_write", side_effect=fail):
            self.assertTrue(recorder.add({"index": 1}))
            self.assertTrue(entered.wait(2))
            self.assertTrue(recorder.add({"index": 2}))
            self.deadline(recorder)
            first = recorder.telemetry()
            self.assertEqual(first["pending"], 2)
            self.assertIn("did not drain", first["error"])
            release.set()
            recorder.close()
        telemetry = recorder.telemetry()
        self.assertEqual(telemetry["error"], "late write failure sentinel")
        self.assertEqual(telemetry["shutdown_error"], first["shutdown_error"])
        self.assertEqual((telemetry["written"], telemetry["dropped"], telemetry["pending"]), (0, 2, 0))
        self.assertFalse(telemetry["writer_alive"])

    def test_timeout_preserves_existing_abort_policy_and_exact_final_dispositions(self):
        recorder = self.recorder()
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        original = recorder._write
        def blocked(data):
            entered.set()
            if not release.wait(10):
                raise RuntimeError("write barrier expired")
            original(data)
        with patch.object(recorder, "_write", side_effect=blocked):
            self.assertTrue(recorder.add({"index": 1}))
            self.assertTrue(entered.wait(2))
            self.assertTrue(recorder.add({"index": 2}))
            self.deadline(recorder)
            release.set()
            recorder.close()
        telemetry = recorder.telemetry()
        self.assertEqual((telemetry["written"], telemetry["dropped"], telemetry["pending"]), (1, 1, 0))
        self.assertIn("did not drain", telemetry["error"])
        self.assertEqual(telemetry["error"], telemetry["shutdown_error"])
        self.assertFalse(telemetry["writer_alive"])
        self.assertFalse(recorder.add({"index": 3}))

    def test_clean_shutdown_does_not_invent_a_diagnostic(self):
        recorder = self.recorder()
        self.assertTrue(recorder.add({"index": 1}))
        recorder.close()
        recorder.close()
        telemetry = recorder.telemetry()
        self.assertEqual((telemetry["written"], telemetry["dropped"], telemetry["pending"]), (1, 0, 0))
        self.assertIsNone(telemetry["error"])
        self.assertIsNone(telemetry["shutdown_error"])
        self.assertIsNone(telemetry["cleanup_error"])
        self.assertFalse(telemetry["writer_alive"])

    def test_cleanup_failure_after_timeout_is_not_hidden_by_deadline(self):
        recorder = self.recorder()
        entered, release, stream = self.block_cleanup(recorder, close_failure=True)
        self.assertTrue(recorder.add({"index": 1}))
        recorder._done.set()
        self.assertTrue(entered.wait(2))
        self.deadline(recorder)
        self.finish(recorder, release, stream)
        telemetry = recorder.telemetry()
        self.assertEqual(telemetry["error"], "cleanup failure sentinel")
        self.assertEqual(telemetry["cleanup_error"], "cleanup failure sentinel")
        self.assertIn("cleanup", telemetry["shutdown_error"])
