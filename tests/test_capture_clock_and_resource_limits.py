from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
import uuid

import pi.capture as capture
import pi.capture_format as fmt
from pi.capture_models import CaptureConfig,CaptureFormatError,ReaderLimits
from test_capture_lifecycle import BoundaryFile


class CaptureClockResourceTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/'capture'

    def stalled(self):
        opened=capture._open_output
        release,entered=threading.Event(),threading.Event()
        with patch.object(capture,'_open_output',lambda p:BoundaryFile(opened(p),block='write',release=release,entered=entered)):
            h=capture.CaptureHandle(self.path,session_id=str(uuid.uuid4()),generation=1)
        self.addCleanup(lambda:h.stop(timeout=2,cancel=True));self.addCleanup(release.set)
        self.assertTrue(entered.wait(2))
        return h,release

    def test_logical_clock_exhaustion_fails_before_invalid_record(self):
        h,release=self.stalled()
        with patch.object(capture.time,'monotonic_ns',return_value=h._origin+(1<<64)):
            self.assertFalse(h._offer(1,'lifecycle',{'state':'active'}))
        release.set();s=h.wait(timeout=2)
        self.assertEqual(s.primary_error,'counter_limit')
        self.assertEqual(s.offered,s.admitted+s.rejected)

    def test_duration_limit_during_offer_preserves_exact_dispositions(self):
        h,release=self.stalled()
        with patch.object(capture.time,'monotonic_ns',return_value=h._origin+3601*10**9):
            self.assertFalse(h._offer(1,'lifecycle',{'state':'active'}))
        release.set();s=h.wait(timeout=2)
        self.assertEqual(s.primary_error,'duration_limit')
        self.assertEqual(s.admitted,s.written+s.failed+s.discarded+s.pending)

    def test_canonical_uuid_is_required_before_open(self):
        with self.assertRaises(ValueError):
            capture.CaptureHandle(self.path,session_id='A0B1C2D3-0000-0000-0000-000000000000',generation=1)
        self.assertFalse(self.path.exists())

    def test_unbounded_explicit_wait_and_same_writer_wait_guard(self):
        h=capture.CaptureHandle(self.path,session_id=str(uuid.uuid4()),generation=1)
        self.addCleanup(lambda:h.stop(timeout=2,cancel=True))
        with patch.object(capture.threading,'current_thread',return_value=h._thread):
            with self.assertRaises(RuntimeError):h.wait(timeout=.01)
        h.stop(timeout=2)
        self.assertFalse(h.wait().writer_alive)

    def test_reader_wrapper_allocation_failure_closes_fd(self):
        self.path.write_text('{}\n')
        opened=fmt.os.open;fds=[]
        def opening(*args):
            fd=opened(*args);fds.append(fd);return fd
        with patch.object(fmt.os,'open',opening),patch.object(fmt.os,'fdopen',side_effect=MemoryError):
            with self.assertRaises(MemoryError):fmt.CaptureReader(self.path).verify()
        self.assertEqual(len(fds),1)
        with self.assertRaises(OSError):fmt.os.fstat(fds[0])

    def test_recovery_scan_budget_rejects_oversized_input(self):
        self.path.write_bytes(b'x'*100)
        with self.assertRaises(CaptureFormatError):
            fmt.recover_capture(self.path,limits=ReaderLimits(max_file_bytes=10))


if __name__=='__main__':unittest.main()
