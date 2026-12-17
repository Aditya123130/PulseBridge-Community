"""Planned command completion must not be reported as a capture failure."""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import pi.capture as capture
from pi.capture import CaptureHandle
from pi.capture_format import CaptureReader
from pi.capture_models import CaptureConfig
from pi.cli import main


class SlowCloseFile:
    """A healthy file whose close outlasts one command polling interval."""
    def __init__(self, file, delay):
        self.file, self.delay = file, delay

    def write(self, data):
        return self.file.write(data)

    def flush(self):
        return self.file.flush()

    def fileno(self):
        return self.file.fileno()

    def close(self):
        time.sleep(self.delay)
        self.file.close()


class CaptureRecordCompletionTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / 'capture'

    def record(self, *args):
        output, error = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(error):
            code = main(['capture', 'record', '--backend', 'simulator',
                         '--output', str(self.path), *args])
        return code, json.loads(output.getvalue()), error.getvalue()

    def test_duration_only_capture_completes(self):
        code, report, error = self.record('--seconds', '.6')
        self.assertEqual(code, 0, (report, error))
        data = report['data']
        self.assertTrue(data['complete'])
        self.assertIsNone(data['primary_error'])
        self.assertEqual((data['rejected'], data['discarded'], data['pending']), (0, 0, 0))
        summary = CaptureReader(self.path).verify()
        self.assertTrue(summary.complete)
        self.assertEqual(summary.records, data['written'])
        self.assertGreater(data['written'], 1)

    def test_unmet_sample_target_is_still_incomplete(self):
        code, report, _ = self.record('--seconds', '.4', '--samples', '1000000')
        self.assertEqual(code, 4)
        self.assertEqual(report['error']['code'], 'acquisition_incomplete')

    def test_configured_file_limit_is_still_incomplete(self):
        code, report, _ = self.record('--seconds', '3', '--max-bytes', str(32768 + 65536))
        self.assertEqual(code, 4, report)
        self.assertEqual(report['error']['code'], 'capture_incomplete')

    def test_capture_limit_outlasts_acquisition_at_every_accepted_duration(self):
        from pi.research_cli import _capture_window
        for seconds in (.001, .5, 10, 86394, 86395, 86399.5, 86400):
            with self.subTest(seconds=seconds):
                window, limit = _capture_window(seconds)
                CaptureConfig(max_duration_s=limit)
                self.assertGreater(window, 0)
                self.assertLessEqual(window, seconds)
                self.assertGreaterEqual(limit - window, 5)
        self.assertEqual(_capture_window(10)[0], 10)

    def test_slow_successful_finish_is_complete(self):
        opened = capture._open_output
        with patch.object(capture, '_open_output', lambda path: SlowCloseFile(opened(path), .8)):
            # The slow file only reaches the Python engine; test_capture_engines covers native.
            code, report, error = self.record('--seconds', '5', '--samples', '2', '--engine', 'python')
        self.assertEqual(code, 0, report)
        self.assertTrue(report['data']['complete'])
        self.assertIsNone(report['data']['shutdown_error'])
        self.assertIn('cleanup_pending', error)
        self.assertTrue(CaptureReader(self.path).verify().complete)

    def test_public_stop_timeout_remains_sticky(self):
        opened = capture._open_output
        with patch.object(capture, '_open_output', lambda path: SlowCloseFile(opened(path), .3)):
            handle = CaptureHandle(self.path, session_id='12345678-1234-5678-1234-567812345678', generation=1)
            self.addCleanup(lambda: handle.stop(cancel=True))
            self.assertEqual(handle.stop(timeout=.01).shutdown_error, 'cleanup_timeout')
            self.assertFalse(handle.wait(timeout=5).complete)

    def test_failed_thread_start_leaves_destination_reusable(self):
        sid = '12345678-1234-5678-1234-567812345678'
        with patch.object(threading.Thread, 'start', side_effect=RuntimeError('not started')):
            with self.assertRaises(RuntimeError):
                CaptureHandle(self.path, session_id=sid, generation=1)
        self.assertFalse(self.path.exists())
        self.assertTrue(CaptureHandle(self.path, session_id=sid, generation=1).stop().complete)


if __name__ == '__main__':
    unittest.main()
